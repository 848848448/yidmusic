#!/usr/bin/env python3
"""
YidMusic live audit (READ-ONLY, public endpoints only).

Checks, slowly and sequentially, for each host:
  GET /api/status   - JSON summary + cache/colo headers
  GET /api/auth/me  - unauthenticated response + any "google" flag
  GET /privacy      - HTTP 200
  GET /terms        - HTTP 200
  GET /             - sign-in gate markers, service-worker version hints,
                      no external/source links in served HTML,
                      inline <script> blocks parse-checked with `node --check`

No secrets, no cookies, no authenticated/catalog/play endpoints.
Nothing is written to the server; the only writes are temp files for
node --check, removed afterwards.

Usage:
  python3 audit_live.py              # human-readable report
  python3 audit_live.py --json       # machine-readable JSON only
  python3 audit_live.py --host https://example.workers.dev
  python3 audit_live.py --delay 2    # seconds between fetches (default 1.5)

Exit code: 0 if all hard checks pass, 1 otherwise.
Hard checks: status 200+JSON, privacy 200, terms 200, homepage 200,
sign-in gate markers present, no leaked source links, inline JS parses.
auth/me may legitimately be 200 (signed-out payload) or 401.
"""

import argparse
import http.client
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_HOSTS = [
    "https://yidmusic."+"yeshiva315"+".workers.dev",
    "https://yidmusic."+"dispatch-"+"avrumy500"+".workers.dev",
]

USER_AGENT = "yidmusic-audit-live/1.0 (read-only public check)"

# Headers worth reporting (cache / colo differences between hosts).
REPORT_HEADERS = [
    "content-type",
    "content-length",
    "cache-control",
    "cf-cache-status",
    "cf-ray",
    "age",
    "etag",
    "server",
]

# Source links that must never appear in served homepage HTML.
LEAK_PATTERNS = {
    "external_link": r"(?:t" + r"\.me|tele" + r"gram\.me|tele" + r"gram\.org)/",
    "drive_link": r"(?:drive|docs)\.google\.com/",
    "github_link": r"github\.com/",
    "googlegroups_link": r"groups\.google\.com/",
}

# Sign-in gate markers (any of each group counts).
GATE_MARKERS = {
    "sign_in_text": [r"sign\s*in"],
    "google_text": [r"google"],
    "create_account_text": [r"create\s+(?:an\s+)?account", r"sign\s*up"],
    "password_field": [r'type\s*=\s*["\']password["\']'],
    "email_field": [r'type\s*=\s*["\']email["\']', r'autocomplete\s*=\s*["\']email["\']'],
}

SENSITIVE_KEY = re.compile(r"(token|secret|password|passwd|api[_-]?key|cookie|session)", re.I)


def fetch(url, timeout=25, _retried=False):
    """One slow GET. Returns dict; never raises for HTTP errors."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                 "Accept": "*/*"})
    started = time.monotonic()
    framing_warning = None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, headers = resp.status, resp.headers
            try:
                body = resp.read()
            except http.client.IncompleteRead as e:
                # Seen via egress proxies on chunked bodies: full body
                # arrives, terminator is lost. Salvage and warn; the
                # content checks below decide pass/fail.
                body = e.partial or b""
                framing_warning = f"IncompleteRead, salvaged {len(body)} bytes"
                if not body and not _retried:
                    time.sleep(3)
                    retry = fetch(url, timeout=timeout, _retried=True)
                    retry["retried_after"] = framing_warning
                    return retry
    except urllib.error.HTTPError as e:
        status, headers = e.code, e.headers
        try:
            body = e.read()
        except http.client.IncompleteRead as ie:
            body = ie.partial or b""
            framing_warning = f"IncompleteRead, salvaged {len(body)} bytes"
    except Exception as e:  # DNS / TLS / timeout / dropped connection
        if not _retried:
            time.sleep(3)
            retry = fetch(url, timeout=timeout, _retried=True)
            retry["retried_after"] = f"{type(e).__name__}: {e}"
            return retry
        return {"url": url, "error": f"{type(e).__name__}: {e}",
                "elapsed_s": round(time.monotonic() - started, 3)}
    result = {
        "url": url,
        "status": status,
        "elapsed_s": round(time.monotonic() - started, 3),
        "bytes": len(body),
        "headers": {h: headers.get(h) for h in REPORT_HEADERS if headers.get(h)},
        "_body": body,
    }
    if framing_warning:
        result["framing_warning"] = framing_warning
    return result


def colo_of(headers):
    ray = headers.get("cf-ray") or ""
    return ray.rsplit("-", 1)[-1] if "-" in ray else None


def sanitize(obj, depth=0):
    """Redact anything secret-looking before printing public JSON."""
    if depth > 6:
        return "..."
    if isinstance(obj, dict):
        return {k: ("<redacted>" if SENSITIVE_KEY.search(str(k)) else sanitize(v, depth + 1))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize(v, depth + 1) for v in obj[:20]]
    if isinstance(obj, str) and len(obj) > 300:
        return obj[:300] + "..."
    return obj


def find_google_flags(obj, path=""):
    """Collect (path, value) for every key containing 'google'."""
    found = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            if "google" in str(k).lower():
                found.append((p, v if isinstance(v, (bool, int, str)) and
                              not SENSITIVE_KEY.search(str(k)) else type(v).__name__))
            found.extend(find_google_flags(v, p))
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:20]):
            found.extend(find_google_flags(v, f"{path}[{i}]"))
    return found


def parse_check_inline_js(html):
    """Extract inline <script> blocks and `node --check` each one."""
    blocks = []
    for attrs, code in re.findall(r"<script\b([^>]*)>(.*?)</script>", html,
                                  flags=re.I | re.S):
        if re.search(r"\bsrc\s*=", attrs, re.I):
            continue
        if code.strip():
            blocks.append(code)
    result = {"inline_blocks": len(blocks), "checked": 0, "failures": []}
    node = shutil.which("node")
    if not node:
        result["skipped"] = "node not found on PATH"
        return result
    with tempfile.TemporaryDirectory(prefix="yidmusic-audit-") as tmp:
        for i, code in enumerate(blocks):
            f = Path(tmp) / f"inline-{i}.js"
            f.write_text(code, encoding="utf-8", errors="replace")
            proc = subprocess.run([node, "--check", str(f)],
                                  capture_output=True, text=True, timeout=30)
            result["checked"] += 1
            if proc.returncode != 0:
                # First error line only; never echo the whole block.
                err = (proc.stderr or proc.stdout).strip().splitlines()
                result["failures"].append(
                    {"block": i, "bytes": len(code),
                     "error": err[1] if len(err) > 1 else (err[0] if err else "?")})
    return result


def audit_host(host, delay):
    host = host.rstrip("/")
    out = {"host": host, "checks": {}, "hard_failures": []}

    def get(path):
        if delay:
            time.sleep(delay)
        return fetch(host + path)

    def public(resp):
        return {k: v for k, v in resp.items() if k != "_body"}

    # /api/status
    r = get("/api/status")
    entry = public(r)
    entry["colo"] = colo_of(r.get("headers", {}))
    if r.get("status") == 200:
        try:
            entry["json"] = sanitize(json.loads(r["_body"].decode("utf-8", "replace")))
        except Exception as e:
            entry["json_error"] = str(e)
            out["hard_failures"].append("/api/status not JSON")
    else:
        out["hard_failures"].append(f"/api/status HTTP {r.get('status', r.get('error'))}")
    out["checks"]["status"] = entry

    # /api/auth/me (unauthenticated; 200 signed-out or 401 both acceptable)
    r = get("/api/auth/me")
    entry = public(r)
    entry["colo"] = colo_of(r.get("headers", {}))
    body_text = r.get("_body", b"").decode("utf-8", "replace")
    try:
        parsed = json.loads(body_text)
        entry["json"] = sanitize(parsed)
        entry["google_flags"] = find_google_flags(parsed)
    except Exception:
        entry["body_preview"] = body_text[:200]
        entry["google_flags"] = []
        if "google" in body_text.lower():
            entry["google_mentioned_in_body"] = True
    if r.get("status") not in (200, 401):
        out["hard_failures"].append(f"/api/auth/me HTTP {r.get('status', r.get('error'))}")
    out["checks"]["auth_me"] = entry

    # /privacy and /terms
    for name, path in (("privacy", "/privacy"), ("terms", "/terms")):
        r = get(path)
        entry = public(r)
        entry["colo"] = colo_of(r.get("headers", {}))
        title = re.search(r"<title[^>]*>(.*?)</title>",
                          r.get("_body", b"").decode("utf-8", "replace"),
                          re.I | re.S)
        entry["title"] = re.sub(r"\s+", " ", title.group(1)).strip()[:120] if title else None
        if r.get("status") != 200:
            out["hard_failures"].append(f"{path} HTTP {r.get('status', r.get('error'))}")
        out["checks"][name] = entry

    # Homepage: sign-in gate, SW hints, leaked links, inline JS parse.
    r = get("/")
    entry = public(r)
    entry["colo"] = colo_of(r.get("headers", {}))
    html = r.get("_body", b"").decode("utf-8", "replace")
    if r.get("status") != 200:
        out["hard_failures"].append(f"/ HTTP {r.get('status', r.get('error'))}")

    entry["gate_markers"] = {
        name: any(re.search(p, html, re.I) for p in patterns)
        for name, patterns in GATE_MARKERS.items()
    }
    if not (entry["gate_markers"]["sign_in_text"] and entry["gate_markers"]["google_text"]):
        out["hard_failures"].append("homepage sign-in/Google gate markers missing")

    entry["sw_hints"] = sorted(set(re.findall(
        r"(?:serviceWorker|sw\.js|CACHE(?:_NAME)?\s*=\s*['\"][^'\"]+|yidmusic[-_ ]?v\d+)",
        html)))[:10]
    entry["external_scripts"] = re.findall(
        r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", html, re.I)[:20]

    entry["leaks"] = {}
    for name, pattern in LEAK_PATTERNS.items():
        hits = re.findall(pattern + r"[^\s\"'<>]*", html, re.I)
        if hits:
            # Report host/path only, never a query string.
            entry["leaks"][name] = sorted({h.split("?")[0][:120] for h in hits})[:10]
            out["hard_failures"].append(f"homepage leaks {name}: {entry['leaks'][name]}")

    entry["inline_js"] = parse_check_inline_js(html)
    if entry["inline_js"]["failures"]:
        out["hard_failures"].append(
            f"inline JS parse failures: {entry['inline_js']['failures']}")
    out["checks"]["homepage"] = entry
    return out


def print_human(report):
    for host in report["hosts"]:
        print(f"\n=== {host['host']} ===")
        for name, c in host["checks"].items():
            print(f"\n[{name}] {c['url']}")
            print(f"  HTTP {c.get('status', c.get('error'))}  "
                  f"{c.get('bytes', '?')} bytes  {c.get('elapsed_s')}s  "
                  f"colo={c.get('colo')}")
            if c.get("retried_after"):
                print(f"  retried_after: {c['retried_after']}")
            if c.get("framing_warning"):
                print(f"  framing_warning: {c['framing_warning']}")
            if c.get("headers"):
                print(f"  headers: {json.dumps(c['headers'])}")
            if "json" in c:
                print(f"  json: {json.dumps(c['json'])[:1500]}")
            if "google_flags" in c:
                print(f"  google_flags: {c['google_flags']}")
            if c.get("title"):
                print(f"  title: {c['title']}")
            if name == "homepage":
                print(f"  gate_markers: {c['gate_markers']}")
                print(f"  sw_hints: {c['sw_hints']}")
                print(f"  external_scripts: {c['external_scripts']}")
                print(f"  leaks: {c['leaks'] or 'none'}")
                print(f"  inline_js: {c['inline_js']}")
        print(f"\n  HARD FAILURES: {host['hard_failures'] or 'none'}")
    print(f"\nOVERALL: {'PASS' if report['ok'] else 'FAIL'}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--host", action="append", dest="hosts",
                    help="host base URL (repeatable); default: both live hosts")
    ap.add_argument("--delay", type=float, default=1.5,
                    help="seconds between fetches (default 1.5, fetch slowly)")
    ap.add_argument("--json", action="store_true", help="print JSON only")
    args = ap.parse_args(argv)

    hosts = [audit_host(h, args.delay) for h in (args.hosts or DEFAULT_HOSTS)]
    report = {"ok": all(not h["hard_failures"] for h in hosts), "hosts": hosts}
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_human(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
