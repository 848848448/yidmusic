#!/usr/bin/env python3
"""YidMusic Android emulator QA driver.

Drives the real app on an emulator (or any adb device) using only adb +
uiautomator hierarchy dumps: installs the debug APK, launches it, signs in
through the real email/password fields, walks the bottom bar
(Home / Samples / Explore / Library), chips, search, settings and a song,
capturing a screenshot + hierarchy dump at every step. Fails (exit 1) on a
hard failure or a FATAL EXCEPTION / AndroidRuntime crash for the app
package in logcat.

Subcommands:
  create-account   Create a throwaway QA account via POST /api/auth/signup
                   (random email/password), verify it via /api/auth/signin,
                   mask both values and write them to $GITHUB_ENV (or
                   --env-file). The password is never printed.
  run              Install + drive the app. Reads QA_EMAIL / QA_PASSWORD
                   from the environment (set by create-account in CI).

Everything the driver sees lands under --out (default qa-output/):
  screenshots/NN-<label>.png   hierarchy/NN-<label>.xml (+ .txt summary)
  logcat.txt  logcat-crash.txt  report.json  report.md

Only the Python standard library is used, so the workflow needs no pip
install step.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import string
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_PACKAGE = "com.yidmusic.app"
DEFAULT_BASE_URL = "https://yidmusic.yeshiva315.workers.dev"

BOTTOM_BAR = ["Home", "Samples", "Explore", "Library"]
# Chip labels are a guess until the real UI is seen in a hierarchy dump;
# matching is case-insensitive and only clickable nodes near the top count.
CHIP_CANDIDATES = [
    "All", "For you", "Music", "Songs", "Albums", "Artists", "Singers",
    "Weddings", "Videos", "New", "New releases", "Podcasts", "Relax",
    "Energize", "Workout", "Focus", "Commute", "Party", "Romance",
    "Feel good", "Sad", "Chill",
]
CRASH_DIALOG_TEXTS = ["keeps stopping", "isn't responding", "isnt responding",
                      "has stopped", "close app"]
# Tried in order when no catalog-derived query is available / works.
SEARCH_FALLBACK_QUERIES = ["Avraham", "Fried", "Shwekey", "Mordechai",
                           "Levine", "Weber"]


# --------------------------------------------------------------------------
# Pure helpers (unit-tested in test_android_qa.py)
# --------------------------------------------------------------------------

_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def parse_bounds(raw: str):
    """'[x1,y1][x2,y2]' -> (x1, y1, x2, y2) or None."""
    m = _BOUNDS_RE.search(raw or "")
    if not m:
        return None
    return tuple(int(v) for v in m.groups())


@dataclass
class Node:
    text: str = ""
    desc: str = ""            # content-desc
    resource_id: str = ""
    cls: str = ""
    package: str = ""
    clickable: bool = False
    enabled: bool = True
    focused: bool = False
    selected: bool = False
    checked: bool = False
    password: bool = False
    scrollable: bool = False
    bounds: tuple | None = None

    @property
    def label(self) -> str:
        return (self.text or self.desc or "").strip()

    @property
    def center(self):
        if not self.bounds:
            return None
        x1, y1, x2, y2 = self.bounds
        return ((x1 + x2) // 2, (y1 + y2) // 2)

    @property
    def width(self) -> int:
        return self.bounds[2] - self.bounds[0] if self.bounds else 0

    @property
    def height(self) -> int:
        return self.bounds[3] - self.bounds[1] if self.bounds else 0

    @property
    def area(self) -> int:
        return self.width * self.height

    def matches(self, needle: str, exact: bool = False) -> bool:
        n = needle.strip().lower()
        for value in (self.text, self.desc):
            v = (value or "").strip().lower()
            if not v:
                continue
            if exact and v == n:
                return True
            if not exact and n in v:
                return True
        return False


def parse_hierarchy(xml_text: str) -> list[Node]:
    """Parse a uiautomator dump into Nodes. Tolerates leading junk lines
    (some devices print a status line before the XML)."""
    start = xml_text.find("<?xml")
    if start < 0:
        start = xml_text.find("<hierarchy")
    if start < 0:
        return []
    try:
        root = ET.fromstring(xml_text[start:])
    except ET.ParseError:
        return []
    nodes = []
    for el in root.iter("node"):
        a = el.attrib
        nodes.append(Node(
            text=a.get("text", ""),
            desc=a.get("content-desc", ""),
            resource_id=a.get("resource-id", ""),
            cls=a.get("class", ""),
            package=a.get("package", ""),
            clickable=a.get("clickable") == "true",
            enabled=a.get("enabled", "true") == "true",
            focused=a.get("focused") == "true",
            selected=a.get("selected") == "true",
            checked=a.get("checked") == "true",
            password=a.get("password") == "true",
            scrollable=a.get("scrollable") == "true",
            bounds=parse_bounds(a.get("bounds", "")),
        ))
    return nodes


def find_nodes(nodes, needle, exact=False, clickable_only=False):
    out = [n for n in nodes if n.bounds and n.matches(needle, exact=exact)]
    if clickable_only:
        out = [n for n in out if n.clickable]
    return out


def best_match(nodes, needle, exact=False, prefer_bottom=False,
               prefer_top=False, clickable_only=False):
    """Pick the most plausible node for a label.

    Exact matches beat substring matches; clickable beats not; then
    prefer_bottom (bottom bar / submit button) or prefer_top (chips),
    otherwise the smallest area (the label itself, not a big container).
    """
    cands = find_nodes(nodes, needle, exact=False,
                       clickable_only=clickable_only)
    if not cands:
        return None
    exacts = [n for n in cands if n.matches(needle, exact=True)]
    if exact:
        cands = exacts
        if not cands:
            return None
    elif exacts:
        cands = exacts

    def key(n: Node):
        y = n.center[1] if n.center else 0
        return (
            0 if n.clickable else 1,
            0 if n.enabled else 1,
            -y if prefer_bottom else (y if prefer_top else 0),
            n.area,
        )

    return sorted(cands, key=key)[0]


def edit_texts(nodes) -> list[Node]:
    """Text fields top-to-bottom. Compose fields report class EditText;
    some report a plain View with a hint -- accept resource-id hints too."""
    fields = []
    for n in nodes:
        if not n.bounds or not n.enabled:
            continue
        cls = n.cls.lower()
        rid = n.resource_id.lower()
        if "edittext" in cls or "textfield" in cls or n.password:
            fields.append(n)
        elif any(k in rid for k in ("email", "password", "passwd", "name")) \
                and n.clickable:
            fields.append(n)
    # De-duplicate identical bounds, keep top-to-bottom order.
    seen, out = set(), []
    for n in sorted(fields, key=lambda f: (f.bounds[1], f.bounds[0])):
        if n.bounds in seen:
            continue
        seen.add(n.bounds)
        out.append(n)
    return out


def pick_field(nodes, kind: str):
    """kind = 'email' | 'password' | 'name'. Label/resource-id first,
    then position (name?, email, password) as a fallback."""
    fields = edit_texts(nodes)
    if not fields:
        return None
    keys = {
        "email": ("email", "e-mail", "username", "user name"),
        "password": ("password", "passwd", "passcode"),
        "name": ("name", "full name", "your name"),
    }[kind]
    for f in fields:
        hay = f"{f.text} {f.desc} {f.resource_id}".lower()
        if kind == "password" and f.password:
            return f
        if any(k in hay for k in keys):
            # A name field must not win the email slot and vice versa.
            if kind == "email" and "name" in hay and "email" not in hay \
                    and "username" not in hay:
                continue
            return f
    if kind == "password":
        return fields[-1] if len(fields) >= 2 else None
    if kind == "email":
        # With 3 fields (name/email/password) email is the middle one.
        return fields[1] if len(fields) >= 3 else fields[0]
    return fields[0] if len(fields) >= 3 else None


def node_on_screen(node, screen_w: int = 0, screen_h: int = 0,
                   max_y_frac: float = 0.85) -> bool:
    """True when the node's centre is inside the screen and above
    max_y_frac of the height -- i.e. a tap there can actually land on it
    (not clipped by an edge, the mini player or the bottom bar)."""
    if node is None or node.center is None:
        return False
    x, y = node.center
    if x < 0 or y < 0:
        return False
    if screen_w and x > screen_w:
        return False
    if screen_h and y >= screen_h * max_y_frac:
        return False
    return True


def visible_match(nodes, needle, screen_w: int = 0, screen_h: int = 0,
                  exact: bool = True, clickable_only: bool = True,
                  prefer_top: bool = False, max_y_frac: float = 0.85):
    """best_match restricted to nodes whose centre is on screen."""
    pool = [n for n in nodes
            if node_on_screen(n, screen_w, screen_h, max_y_frac)]
    return best_match(pool, needle, exact=exact, prefer_top=prefer_top,
                      clickable_only=clickable_only)


def chip_candidates(nodes, screen_h: int, limit: int = 3,
                    screen_w: int = 0) -> list[Node]:
    """Clickable chip-like labels in the upper part of the screen.

    Only on-screen centres count (a chip scrolled half off the side of
    the horizontal row must not be tapped), and unselected chips come
    first: tapping the already-selected chip is a no-op in the app, so
    it proves nothing.
    """
    out, seen = [], set()
    for label in CHIP_CANDIDATES:
        n = visible_match(nodes, label, screen_w, screen_h, exact=True,
                          clickable_only=True, prefer_top=True)
        if n is None or n.center is None:
            continue
        if screen_h and n.center[1] > screen_h * 0.45:
            continue  # too low to be a chip row; likely a song/section
        if n.label.lower() in seen:
            continue
        seen.add(n.label.lower())
        out.append(n)
    out.sort(key=lambda n: (1 if (n.selected or n.checked) else 0,
                            n.center[1], n.center[0]))
    return out[:limit]


def chip_verified(nodes, label: str, screen_h: int = 0) -> bool:
    """A chip tap took effect: the chip now exposes selected state, or a
    page header with the chip's label appeared near the top (chips that
    navigate, e.g. Albums/Weddings/Artists, leave the chip row behind)."""
    for n in find_nodes(nodes, label, exact=True):
        if n.center is None:
            continue
        if screen_h and n.center[1] > screen_h * 0.45:
            continue
        if n.selected or n.checked:
            return True
        if not n.clickable and (not screen_h
                                or n.center[1] < screen_h * 0.20):
            return True  # non-clickable title/header, not the chip itself
    return False


def is_inside_app(nodes) -> bool:
    """Bottom bar present (Home + Library): we are past the sign-in gate."""
    return bool(best_match(nodes, "Home", exact=True, prefer_bottom=True)
                and best_match(nodes, "Library", exact=True,
                               prefer_bottom=True))


def is_signin_gate(nodes) -> bool:
    if is_inside_app(nodes):
        return False
    markers = ["Sign in", "Create account", "Continue with Google",
               "Email", "Password"]
    return any(best_match(nodes, m) for m in markers) and \
        bool(edit_texts(nodes))


def gate_or_inside(nodes):
    """'inside' | 'gate' | None (splash / loading / something else)."""
    if is_inside_app(nodes):
        return "inside"
    if is_signin_gate(nodes):
        return "gate"
    return None


def notification_dialog_button(nodes):
    """The button to dismiss the POST_NOTIFICATIONS permission dialog,
    or None. Requires permission-dialog context so a stray 'Allow'
    elsewhere is never tapped; prefers Allow (notifications on)."""
    allow = dont = None
    context = False
    for n in nodes:
        low = n.label.lower()
        if "notification" in low or "allow yidmusic" in low \
                or "permissioncontroller" in (n.package or ""):
            context = True
        if n.clickable and n.center:
            if low == "allow":
                allow = n
            elif low in ("don't allow", "don’t allow", "dont allow"):
                dont = n
    if dont is not None:
        context = True  # that button only exists on the permission dialog
    if not context:
        return None
    return allow or dont


def update_dialog_later(nodes):
    """The 'Later' button of the update-available dialog, or None.
    Requires the dialog's own text so other 'Later' labels are safe."""
    context = any("update available" in n.label.lower()
                  or n.label.strip().lower() == "update now"
                  for n in nodes)
    if not context:
        return None
    return best_match(nodes, "Later", exact=True, clickable_only=True)


_MASK_CHARS = set("•●·*◦")


def password_field_length(node) -> int:
    """How many characters a password field currently holds, from its
    masked text. The hint ('Password', also the contentDescription)
    counts as empty, never as typed characters."""
    if node is None:
        return 0
    text = (node.text or "").strip()
    if not text:
        return 0
    if text.lower() == "password" or text == (node.desc or "").strip():
        return 0
    if all(ch in _MASK_CHARS for ch in text):
        return len(text)
    return len(text)  # visible-password mode: real characters


def has_player_overlay(nodes) -> bool:
    return any(n.desc.startswith("Player: ") for n in nodes)


def looks_like_launcher(nodes, package: str) -> bool:
    """Hierarchy is a launcher/home screen, not our app."""
    if any(n.package == package for n in nodes):
        return False
    return any("launcher" in (n.package or "").lower() for n in nodes)


def search_query_from_catalog(payload) -> str:
    """Pick a real artist token from a /api/songs?slim=1 payload (list of
    song dicts, or a dict wrapping one). Most frequent artist wins so
    the search is guaranteed hits; the token is its first plain word."""
    songs = payload
    if isinstance(payload, dict):
        for key in ("songs", "items", "results"):
            if isinstance(payload.get(key), list):
                songs = payload[key]
                break
        else:
            songs = []
    if not isinstance(songs, list):
        return ""
    counts: dict[str, int] = {}
    for s in songs:
        if not isinstance(s, dict):
            continue
        names = s.get("artists") if isinstance(s.get("artists"), list) \
            else [s.get("artist")]
        for name in names or []:
            name = str(name or "").strip()
            if name and name.lower() not in ("yidmusic", "unknown artist",
                                             "null", "undefined"):
                counts[name] = counts.get(name, 0) + 1
    for artist, _ in sorted(counts.items(), key=lambda kv: -kv[1]):
        for token in re.split(r"[^A-Za-z]+", artist):
            if len(token) >= 3:
                return token
    return ""


def search_results(nodes, query: str, screen_w: int = 0,
                   screen_h: int = 0):
    """(song rows, hit labels) for a search query. The query typed in
    the field itself and the 'No results for ...' empty state both
    contain the query text and must not count as hits."""
    rows = song_candidates(nodes, screen_w, screen_h)
    q = (query or "").lower()
    hits = []
    for n in nodes:
        label = n.label
        if not label or q not in label.lower():
            continue
        if "edittext" in n.cls.lower() or n.password:
            continue
        if label.lower().startswith("no results"):
            continue
        if label.strip().lower() == q:
            continue  # the field/echo of the query, not a result
        hits.append(label)
    return rows, hits


def song_candidates(nodes, screen_w: int, screen_h: int) -> list[Node]:
    """Clickable song/video rows. The app labels every row/card with a
    contentDescription "Song: <title> by <artist>" (or "Video: ..."), so
    prefer those; fall back to wide clickable rows in mid-screen."""
    labelled = [n for n in nodes if n.clickable and n.bounds and n.center
                and (n.desc.startswith("Song: ") or n.desc.startswith("Video: "))
                and (not screen_h or n.center[1] <= screen_h * 0.90)]
    if labelled:
        # Full-width rows before shelf cards, then topmost first.
        return sorted(labelled,
                      key=lambda n: (0 if (not screen_w or n.width >= screen_w * 0.55) else 1,
                                     n.center[1]))
    skip = {x.lower() for x in BOTTOM_BAR + CHIP_CANDIDATES +
            ["Search", "Settings", "Sign in", "Sign up", "Create account",
             "Continue with Google", "Play", "Pause", "Home", "Close app", "Wait",
             "Email", "Password", "Name"]}
    out = []
    for n in nodes:
        if not n.clickable or not n.bounds or not n.center:
            continue
        if "edittext" in n.cls.lower() or n.password:
            continue
        label = n.label
        if len(label) < 3 or label.lower() in skip:
            continue
        if screen_w and n.width < screen_w * 0.55:
            continue
        if not (40 <= n.height <= 260):
            continue
        if screen_h and not (screen_h * 0.12 <= n.center[1]
                             <= screen_h * 0.86):
            continue
        out.append(n)
    return sorted(out, key=lambda n: n.center[1])


def sample_candidates(nodes, screen_h: int) -> list[Node]:
    """Samples cards, labelled "Sample video: <title> by <artist>"."""
    out = [n for n in nodes if n.clickable and n.bounds and n.center
           and n.desc.startswith("Sample video: ")]
    return sorted(out, key=lambda n: n.center[1])


_TIME_RE = re.compile(r"^(\d+):([0-5]\d)$")


def parse_time(text: str):
    """'1:23' -> 83 seconds, else None."""
    m = _TIME_RE.match((text or "").strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def playback_position(nodes):
    """Seconds from the node labelled 'Playback position', else None."""
    for n in nodes:
        if n.desc == "Playback position":
            return parse_time(n.text)
    return None


def player_title(nodes) -> str:
    """Title from the 'Player: <title> by <artist>' overlay label."""
    for n in nodes:
        if n.desc.startswith("Player: "):
            return n.desc[len("Player: "):]
    for n in nodes:
        if n.desc.startswith("Now playing: "):
            return n.desc[len("Now playing: "):].replace(" (playing)", "").replace(" (paused)", "")
    return ""


def is_playing_ui(nodes) -> bool:
    """A Pause control (exact label) means playback is running."""
    return best_match(nodes, "Pause", exact=True, clickable_only=True) is not None


def escape_input_text(text: str) -> str:
    """Escape a string for `adb shell input text ...`.

    adb joins its arguments and the device shell re-parses them, so
    shell-special characters need backslashes; `input text` itself wants
    %s for a space and %% for a percent sign.
    """
    out = []
    for ch in text:
        if ch == " ":
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        elif ch in "\\\"'`$&|;()<>*?~#^{}[]!":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def scan_logcat_for_crash(logcat: str, package: str) -> list[str]:
    """Return crash excerpts that belong to `package`.

    A crash counts when a FATAL EXCEPTION block names the package in the
    following lines (Process: <pkg> / stack frames), or an AndroidRuntime
    line carries both the package and a fatal/exception marker. Other
    apps' crashes in the same logcat must not fail this job.
    """
    lines = logcat.splitlines()
    hits = []
    for i, line in enumerate(lines):
        if "FATAL EXCEPTION" in line:
            block = lines[i:i + 25]
            if any(package in b for b in block):
                hits.append("\n".join(block[:15]))
        elif ("ANR in " + package) in line or ("Input dispatching timed out" in line and package in line):
            hits.append(line)
        elif "AndroidRuntime" in line and package in line and (
                "FATAL" in line or "Exception" in line or "Error" in line):
            # Avoid double-reporting the FATAL EXCEPTION header line.
            if "FATAL EXCEPTION" not in line:
                hits.append(line)
    # De-duplicate while keeping order.
    seen, out = set(), []
    for h in hits:
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


def redact(text: str, secrets_to_hide) -> str:
    for s in secrets_to_hide:
        if s:
            text = text.replace(s, "***")
    return text


def random_password(length: int = 20) -> str:
    # Alphanumeric only: safe for `adb shell input text` on every keyboard.
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def random_qa_email(run_tag: str = "") -> str:
    tag = re.sub(r"[^a-z0-9]+", "-", (run_tag or "").lower()).strip("-")
    suffix = "".join(secrets.choice(string.ascii_lowercase + string.digits)
                     for _ in range(8))
    local = f"qa-{tag}-{suffix}" if tag else f"qa-{suffix}"
    return f"{local}@example.com"


# --------------------------------------------------------------------------
# create-account
# --------------------------------------------------------------------------

def _post_json(url: str, payload: dict, timeout: int = 30):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"content-type": "application/json",
                 "user-agent": "yidmusic-android-qa"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            return resp.status, body
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def _server_error(body: str) -> str:
    try:
        return str(json.loads(body).get("error") or body)[:300]
    except Exception:
        return body[:300]


def create_account(base_url: str, run_tag: str, env_file: str | None) -> int:
    base = base_url.rstrip("/")
    last_err = ""
    for attempt in range(1, 4):
        email = random_qa_email(run_tag)
        password = random_password()
        # Mask before anything could echo them (GitHub Actions log masking).
        print(f"::add-mask::{password}")
        print(f"::add-mask::{email}")
        status, body = _post_json(
            f"{base}/api/auth/signup",
            {"name": "QA Bot", "email": email, "password": password})
        if status == 200:
            # Prove the credentials work before the emulator relies on them.
            s2, b2 = _post_json(f"{base}/api/auth/signin",
                                {"email": email, "password": password})
            if s2 != 200:
                print(f"::error::Signup succeeded but signin verification "
                      f"failed (HTTP {s2}): {_server_error(b2)}")
                return 1
            target = env_file or os.environ.get("GITHUB_ENV")
            if not target:
                print("::error::No $GITHUB_ENV and no --env-file given; "
                      "refusing to print the QA password. Account was "
                      "created but its credentials were discarded.")
                return 1
            with open(target, "a", encoding="utf-8") as fh:
                fh.write(f"QA_EMAIL={email}\nQA_PASSWORD={password}\n")
            print(f"QA account created and signin-verified "
                  f"(attempt {attempt}); credentials written to the "
                  f"runner env only.")
            return 0
        last_err = f"HTTP {status}: {_server_error(body)}"
        print(f"Signup attempt {attempt} failed: {last_err}")
        if status in (400, 403, 429):
            # Closed signup / reserved / rate-limited: a fresh random
            # address will not help, except a 400 'already exists'
            # collision, which one retry covers.
            if "already" not in last_err.lower() or attempt >= 2:
                break
        time.sleep(3 * attempt)
    print(f"::error::Could not create a QA account via {base}/api/auth/signup "
          f"({last_err}). If signup is closed or the runner IP is "
          f"rate-limited, sign-in QA cannot run with a fresh account.")
    return 1


# --------------------------------------------------------------------------
# adb driver
# --------------------------------------------------------------------------

@dataclass
class Step:
    name: str
    status: str  # pass | fail | warn | skip
    detail: str = ""
    screenshot: str = ""
    hierarchy: str = ""
    seconds: float = 0.0


@dataclass
class Report:
    package: str
    base_url: str
    started: str = ""
    steps: list = field(default_factory=list)
    crashes: list = field(default_factory=list)

    @property
    def hard_failures(self):
        return [s for s in self.steps if s.status == "fail"]


class Driver:
    def __init__(self, out: Path, package: str, base_url: str,
                 email: str, password: str, search_query: str):
        self.out = out
        self.package = package
        self.base_url = base_url
        self.email = email
        self.password = password
        self.search_query = search_query
        self.shots = out / "screenshots"
        self.hiers = out / "hierarchy"
        self.shots.mkdir(parents=True, exist_ok=True)
        self.hiers.mkdir(parents=True, exist_ok=True)
        self.counter = 0
        self.screen_w = 0
        self.screen_h = 0
        self.last_fill_detail = ""
        self.report = Report(package=package, base_url=base_url,
                             started=time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                   time.gmtime()))

    # -- low-level adb ------------------------------------------------------
    def adb(self, *args, timeout=60, check=False):
        cmd = ["adb", *args]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            print(f"adb timed out: {' '.join(cmd)}")
            return 124, b"", b"timeout"
        if check and r.returncode != 0:
            print(f"adb failed ({r.returncode}): {' '.join(cmd)}\n"
                  f"{r.stderr.decode('utf-8', 'replace')[:500]}")
        return r.returncode, r.stdout, r.stderr

    def shell(self, *args, timeout=60):
        rc, out, _ = self.adb("shell", *args, timeout=timeout)
        return rc, out.decode("utf-8", "replace")

    def record(self, name, status, detail="", shot="", hier="", t0=None):
        if status == "warn":  # zero warnings allowed: a warning is a failure
            status = "fail"
            detail = (detail + " [was a warning]").strip()
        step = Step(name=name, status=status,
                    detail=redact(detail, [self.password, self.email]),
                    screenshot=shot, hierarchy=hier,
                    seconds=round(time.time() - t0, 1) if t0 else 0.0)
        self.report.steps.append(step)
        if status == "fail":
            # Public annotation: failing steps readable without log access.
            print(f"::error title=QA FAIL {name}::" +
                  detail.replace("%", "%25").replace("\n", " "))
        print(f"[{status.upper()}] {name}"
              + (f" -- {step.detail}" if step.detail else ""))
        return step

    # -- capture ------------------------------------------------------------
    def screenshot(self, label: str) -> str:
        self.counter += 1
        name = f"{self.counter:02d}-{label}.png"
        path = self.shots / name
        for _ in range(3):
            rc, out, _ = self.adb("exec-out", "screencap", "-p", timeout=30)
            if rc == 0 and out[:8] == b"\x89PNG\r\n\x1a\n" and len(out) > 1000:
                path.write_bytes(out)
                return f"screenshots/{name}"
            time.sleep(1)
        print(f"screenshot failed: {label}")
        return ""

    def dump(self, label: str | None = None):
        """Return (nodes, hierarchy_relpath). Retries: uiautomator is flaky
        while windows animate or the keyboard opens."""
        xml_text = ""
        for _ in range(3):
            self.shell("uiautomator", "dump", "/sdcard/qa_window_dump.xml",
                       timeout=30)
            rc, out, _ = self.adb("exec-out", "cat",
                                  "/sdcard/qa_window_dump.xml", timeout=30)
            xml_text = out.decode("utf-8", "replace")
            if "<hierarchy" in xml_text:
                break
            time.sleep(1)
        nodes = parse_hierarchy(xml_text)
        rel = ""
        if label:
            # Reuse the screenshot counter slot when called right after it;
            # otherwise number the dump on its own.
            name = f"{self.counter:02d}-{label}.xml"
            (self.hiers / name).write_text(
                redact(xml_text, [self.password, self.email]),
                encoding="utf-8", errors="replace")
            summary = "\n".join(
                f"{'[click] ' if n.clickable else ''}"
                f"text={n.text!r} desc={n.desc!r} id={n.resource_id!r} "
                f"class={n.cls} bounds={n.bounds}"
                for n in nodes if n.label or n.resource_id)
            (self.hiers / f"{self.counter:02d}-{label}.txt").write_text(
                redact(summary, [self.password, self.email]),
                encoding="utf-8", errors="replace")
            rel = f"hierarchy/{name}"
        return nodes, rel

    def capture(self, label: str):
        """Screenshot + hierarchy under one number. Returns (nodes, shot, hier).
        Labels are sanitised: artifact upload rejects ':' etc. in filenames."""
        label = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "step"
        shot = self.screenshot(label)
        nodes, hier = self.dump(label)
        return nodes, shot, hier

    # -- interaction ----------------------------------------------------------
    def tap(self, x: int, y: int, settle: float = 1.2):
        self.shell("input", "tap", str(x), str(y), timeout=15)
        time.sleep(settle)

    def tap_node(self, node: Node, settle: float = 1.2) -> bool:
        if not node or not node.center:
            return False
        self.tap(*node.center, settle=settle)
        return True

    def back(self, settle: float = 1.0):
        self.shell("input", "keyevent", "4", timeout=15)  # KEYCODE_BACK
        time.sleep(settle)

    def swipe_up(self, settle: float = 1.0):
        w = self.screen_w or 1080
        h = self.screen_h or 2400
        self.shell("input", "swipe", str(w // 2), str(int(h * 0.75)),
                   str(w // 2), str(int(h * 0.35)), "350", timeout=15)
        time.sleep(settle)

    def keyboard_shown(self) -> bool:
        _, out = self.shell("dumpsys", "input_method", timeout=20)
        return "mInputShown=true" in out

    def hide_keyboard(self):
        if not self.keyboard_shown():
            return
        self.back(settle=0.6)
        # Back with no keyboard actually up exits the app (or the process
        # died under us): if we landed on the launcher, relaunch once so
        # the rest of the run is not spent tapping the home screen.
        nodes, _ = self.dump()
        if self.app_pid() and not looks_like_launcher(nodes, self.package):
            return
        print("hide_keyboard: app gone/launcher after Back; relaunching once")
        self._start_app()
        self.wait_gate_or_inside(timeout=30)

    def type_text(self, text: str):
        self.shell("input", "text", escape_input_text(text), timeout=30)
        time.sleep(0.6)

    def clear_field(self):
        # Ctrl+A then Delete (keycombination needs API 24+; ignore failures),
        # plus a run of Deletes for keyboards that ignore the chord.
        self.shell("input", "keycombination", "113", "29", timeout=15)
        self.shell("input", "keyevent", "67", timeout=15)
        for _ in range(3):
            self.shell("input", "keyevent",
                       " ".join(["67"] * 20), timeout=15)

    def wait_for(self, predicate, timeout=30, interval=1.5, label=""):
        """Poll hierarchy dumps until predicate(nodes) is truthy.
        Returns (nodes, value) -- value None on timeout."""
        deadline = time.time() + timeout
        nodes = []
        while time.time() < deadline:
            nodes, _ = self.dump()
            value = predicate(nodes)
            if value:
                return nodes, value
            if self.crash_dialog(nodes):
                return nodes, None
            time.sleep(interval)
        print(f"wait_for timed out ({timeout}s): {label}")
        return nodes, None

    def crash_dialog(self, nodes) -> str:
        for n in nodes:
            low = n.label.lower()
            if any(t in low for t in CRASH_DIALOG_TEXTS):
                return n.label
        return ""

    def recover_anr(self, nodes) -> bool:
        # ANR dialog: tap Wait (never Close app), give main thread time.
        if not any("isn't responding" in n.label.lower() for n in nodes):
            return False
        wait = best_match(nodes, "Wait", exact=True, clickable_only=True)
        if wait:
            self.tap_node(wait, settle=5.0)
            return True
        return False

    def app_pid(self) -> str:
        _, out = self.shell("pidof", self.package, timeout=15)
        return out.strip()

    def foreground_package(self) -> str:
        _, out = self.shell("dumpsys", "window", "windows", timeout=30)
        for line in out.splitlines():
            if "mCurrentFocus" in line or "mFocusedApp" in line:
                m = re.search(r"([a-zA-Z][\w.]*)/", line)
                if m:
                    return m.group(1)
        return ""

    # -- flow -----------------------------------------------------------------
    def wait_boot(self) -> bool:
        t0 = time.time()
        self.adb("wait-for-device", timeout=120)
        deadline = time.time() + 180
        while time.time() < deadline:
            _, out = self.shell("getprop", "sys.boot_completed", timeout=15)
            if out.strip() == "1":
                break
            time.sleep(3)
        _, size = self.shell("wm", "size", timeout=15)
        m = re.search(r"(\d+)x(\d+)", size)
        if m:
            self.screen_w, self.screen_h = int(m.group(1)), int(m.group(2))
        self.shell("input", "keyevent", "82", timeout=15)  # unlock swipe key
        self.record("emulator booted", "pass",
                    f"screen {self.screen_w}x{self.screen_h}", t0=t0)
        return True

    def install(self, apk: str) -> bool:
        t0 = time.time()
        if not Path(apk).is_file():
            self.record("install APK", "fail", f"APK not found: {apk}", t0=t0)
            return False
        rc, out, err = self.adb("install", "-r", "-t", apk, timeout=300)
        text = (out + err).decode("utf-8", "replace")
        if rc != 0 or "Success" not in text:
            self.record("install APK", "fail", text.strip()[-500:], t0=t0)
            return False
        # Fresh state every run: the sign-in gate must be what we meet first.
        self.shell("pm", "clear", self.package, timeout=30)
        self.shell("pm", "grant", self.package,
                   "android.permission.POST_NOTIFICATIONS", timeout=15)
        self.shell("logcat", "-c", timeout=15)
        self.record("install APK", "pass", f"{apk} (data cleared)", t0=t0)
        return True

    def _start_app(self):
        _, resolved = self.shell(
            "cmd", "package", "resolve-activity", "--brief",
            "-a", "android.intent.action.MAIN",
            "-c", "android.intent.category.LAUNCHER", self.package,
            timeout=30)
        component = ""
        for line in resolved.splitlines():
            line = line.strip()
            if "/" in line and line.startswith(self.package):
                component = line
        if component:
            self.shell("am", "start", "-n", component, timeout=30)
        else:
            self.shell("monkey", "-p", self.package, "-c",
                       "android.intent.category.LAUNCHER", "1", timeout=30)

    def dismiss_notification_dialog(self, nodes=None) -> bool:
        """Tap Allow/Don't allow on the notification permission dialog
        if it is showing. Returns True when a dialog was dismissed."""
        if nodes is None:
            nodes, _ = self.dump()
        btn = notification_dialog_button(nodes)
        if btn is None:
            return False
        print(f"dismissing notification permission dialog via {btn.label!r}")
        self.tap_node(btn, settle=1.0)
        return True

    def dismiss_update_dialog(self, nodes=None) -> bool:
        """Tap 'Later' on the update-available dialog if it is showing."""
        if nodes is None:
            nodes, _ = self.dump()
        btn = update_dialog_later(nodes)
        if btn is None:
            return False
        print("dismissing update dialog via 'Later'")
        self.tap_node(btn, settle=1.0)
        return True

    def dismiss_dialogs(self, nodes) -> bool:
        return self.dismiss_notification_dialog(nodes) or \
            self.dismiss_update_dialog(nodes)

    def wait_gate_or_inside(self, timeout=45):
        """Poll until the sign-in gate OR the bottom bar (Home+Library)
        is on screen, dismissing the notification permission dialog on
        the way. A live pid alone proves nothing -- the splash, a
        permission dialog and a hung first frame all have one.
        Returns (nodes, 'gate'|'inside'|None)."""
        deadline = time.time() + timeout
        nodes = []
        while time.time() < deadline:
            nodes, _ = self.dump()
            if self.crash_dialog(nodes):
                return nodes, None
            if self.dismiss_notification_dialog(nodes):
                continue
            state = gate_or_inside(nodes)
            if state:
                return nodes, state
            time.sleep(1.5)
        print(f"wait_gate_or_inside timed out ({timeout}s)")
        return nodes, None

    def launch(self, label="launch") -> bool:
        t0 = time.time()
        self._start_app()
        nodes, state = self.wait_gate_or_inside(timeout=45)
        nodes, shot, hier = self.capture(label)
        # A permission dialog can land between the wait and the capture.
        if self.dismiss_notification_dialog(nodes):
            nodes, state = self.wait_gate_or_inside(timeout=20)
            nodes, shot, hier = self.capture(label)
            state = state or gate_or_inside(nodes)
        dialog = self.crash_dialog(nodes)
        if dialog:
            self.record("launch app", "fail",
                        f"crash/ANR dialog: {dialog}", shot, hier, t0)
            return False
        if not self.app_pid():
            self.record("launch app", "fail",
                        "process not running after launch", shot, hier, t0)
            return False
        if not state:
            self.record("launch app", "fail",
                        "neither sign-in gate nor bottom bar (Home+Library) "
                        "appeared within 45s of launch (pid alone is not "
                        "proof); see screenshot/hierarchy",
                        shot, hier, t0)
            return False
        self.record("launch app", "pass",
                    f"pid {self.app_pid()}, reached "
                    f"{'sign-in gate' if state == 'gate' else 'bottom bar'}",
                    shot, hier, t0)
        return True

    def on_signin_gate(self, nodes) -> bool:
        return is_signin_gate(nodes)

    def fill_field(self, nodes, kind: str, value: str) -> bool:
        """Tap, clear, type, then verify what actually landed. Email is
        checked by content; password by masked length >= len(value)
        (a short mask means keystrokes were dropped -- submitting then
        only produces a misleading 'wrong password'). One retry, then
        fail fast with the observed length in last_fill_detail."""
        self.last_fill_detail = ""
        for attempt in (1, 2):
            field_node = pick_field(nodes, kind)
            if not field_node:
                self.last_fill_detail = f"{kind} field not found in hierarchy"
                return False
            self.tap_node(field_node, settle=0.8)
            self.clear_field()
            self.type_text(value)
            nodes, _ = self.dump()
            again = pick_field(nodes, kind)
            if kind == "password":
                got = password_field_length(again)
                if got >= len(value):
                    return True
                self.last_fill_detail = (
                    f"password field holds {got} masked character(s), "
                    f"expected {len(value)}")
            elif again and value.lower() in (again.text or "").lower():
                return True
            else:
                self.last_fill_detail = (
                    f"{kind} field text {((again.text if again else '') or '')!r} "
                    f"does not contain the typed value")
            if attempt == 1:
                print(f"fill_field {kind}: {self.last_fill_detail}; "
                      f"retrying once")
        return False

    def sign_in(self) -> bool:
        t0 = time.time()
        # The gate can take a while (splash + /api/auth/me, permission
        # dialog first): wait up to 45s for gate-or-inside before
        # judging. Only a bottom bar without sign-in is a gate failure;
        # neither appearing is a launch/loading failure, not proof the
        # gate is missing -- and the run cannot continue past it.
        nodes, state = self.wait_gate_or_inside(timeout=45)
        if state == "inside":
            nodes, shot, hier = self.capture("already-signed-in")
            self.record("sign-in gate", "fail",
                        "no sign-in gate seen after data clear; app opened "
                        "straight inside (entry without sign-in)",
                        shot, hier, t0)
            return True
        if state != "gate":
            nodes, shot, hier = self.capture("signin-neither")
            self.record("sign-in gate", "fail",
                        "neither sign-in gate nor bottom bar appeared "
                        "within 45s; cannot sign in (see "
                        "screenshot/hierarchy)", shot, hier, t0)
            return False
        nodes, shot, hier = self.capture("signin-gate")
        google = best_match(nodes, "Continue with Google") or \
            best_match(nodes, "Google")
        self.record("sign-in gate shown", "pass" if google else "fail",
                    "Google button present (not tapped: no Google account "
                    "on the emulator)" if google else
                    "no Google button found in hierarchy",
                    shot, hier, t0)
        if not self.email or not self.password:
            self.record("sign in with QA account", "fail",
                        "QA_EMAIL/QA_PASSWORD not set (create-account "
                        "step failed); cannot get past the gate")
            return False

        # If the form is in sign-up mode (a name field is showing), switch
        # to sign-in: our account already exists from the API signup.
        if pick_field(nodes, "name") is not None and \
                len(edit_texts(nodes)) >= 3:
            toggle = best_match(nodes, "Sign in", exact=True,
                                prefer_top=True, clickable_only=True)
            if toggle:
                self.tap_node(toggle, settle=1.0)
                nodes, _ = self.dump()

        if not self.fill_field(nodes, "email", self.email):
            nodes, shot, hier = self.capture("signin-email-failed")
            self.record("sign in with QA account", "fail",
                        self.last_fill_detail or
                        "email field not found or did not accept text",
                        shot, hier, t0)
            return False
        nodes, _ = self.dump()
        if not self.fill_field(nodes, "password", self.password):
            nodes, shot, hier = self.capture("signin-password-failed")
            self.record("sign in with QA account", "fail",
                        (self.last_fill_detail + " after one retry; "
                         "not submitting a short password")
                        if self.last_fill_detail else
                        "password field not found", shot, hier, t0)
            return False
        nodes, shot, hier = self.capture("signin-filled")
        self.hide_keyboard()
        nodes, _ = self.dump()

        submit = None
        for label in ("Sign in", "Log in", "Login", "Continue"):
            cand = best_match(nodes, label, exact=True, prefer_bottom=True,
                              clickable_only=True)
            if cand and "google" not in cand.label.lower():
                submit = cand
                break
        if submit is None:
            # Last resort: the lowest wide clickable that is not Google.
            cands = [n for n in nodes if n.clickable and n.center
                     and "google" not in n.label.lower()
                     and n.width > (self.screen_w or 1080) * 0.5]
            submit = max(cands, key=lambda n: n.center[1], default=None)
        if submit is None:
            self.record("sign in with QA account", "fail",
                        "no submit button found in hierarchy", shot, hier, t0)
            return False
        self.tap_node(submit, settle=2.0)

        nodes, ok = self.wait_for(is_inside_app, timeout=60,
                                  label="bottom bar after sign-in")
        nodes, shot, hier = self.capture("after-signin")
        if not ok:
            err = ""
            for n in nodes:
                low = n.label.lower()
                if any(k in low for k in ("wrong", "error", "failed",
                                          "try again", "closed",
                                          "not found", "invalid")):
                    err = n.label
                    break
            self.record("sign in with QA account", "fail",
                        f"bottom bar never appeared after submit"
                        + (f"; on-screen error: {err}" if err else
                           "; see screenshot/hierarchy"),
                        shot, hier, t0)
            return False
        self.record("sign in with QA account", "pass",
                    "bottom bar visible after email/password sign-in",
                    shot, hier, t0)
        # The auto update check fires once the catalog loads and its
        # dialog would block every later tap: poll briefly and dismiss
        # via 'Later' if it shows (debug builds no longer auto-check,
        # but a release APK under QA still can). tap_bottom_bar also
        # dismisses it if it lands later than this window.
        deadline = time.time() + 8
        while time.time() < deadline:
            nodes, _ = self.dump()
            if self.dismiss_dialogs(nodes):
                break
            time.sleep(2)
        return True

    def tap_bottom_bar(self, label: str) -> bool:
        t0 = time.time()
        nodes, _ = self.dump()
        if self.recover_anr(nodes) or self.dismiss_dialogs(nodes):
            nodes, _ = self.dump()
        if not self.app_pid():
            self.shell("monkey", "-p", self.package, "-c",
                       "android.intent.category.LAUNCHER", "1", timeout=30)
            time.sleep(4)
            nodes, _ = self.dump()
        node = best_match(nodes, label, exact=True, prefer_bottom=True)
        if node is None or (self.screen_h and node.center
                            and node.center[1] < self.screen_h * 0.7):
            # Label may exist in content but not in the bottom bar.
            nodes, shot, hier = self.capture(f"tab-{label.lower()}-missing")
            self.record(f"bottom bar: {label}", "fail",
                        "label not found in the bottom area of the "
                        "hierarchy (see dump for the real labels)",
                        shot, hier, t0)
            return False
        self.tap_node(node, settle=2.5)
        nodes, shot, hier = self.capture(f"tab-{label.lower()}")
        dialog = self.crash_dialog(nodes)
        if dialog or not self.app_pid():
            self.record(f"bottom bar: {label}", "fail",
                        dialog or "process died", shot, hier, t0)
            return False
        selected = best_match(nodes, label, exact=True, prefer_bottom=True)
        ok = bool(selected and (selected.selected or selected.checked))
        self.record(f"bottom bar: {label}", "pass" if ok else "fail",
                    "selected state exposed" if ok else
                    "tapped tab does not expose selected state in hierarchy",
                    shot, hier, t0)
        return ok

    def wait_catalog(self, timeout=90):
        """Wait until labelled song rows render (catalog loaded)."""
        nodes, found = self.wait_for(
            lambda ns: song_candidates(ns, self.screen_w, self.screen_h) or None,
            timeout=timeout, label="catalog song rows")
        return nodes, bool(found)

    def audio_active(self) -> bool:
        _, out = self.shell("dumpsys", "audio", timeout=30)
        # Started playback configurations name the owning package nearby.
        return self.package in out and ("state:started" in out or "started" in out.lower())

    def verify_playing(self, label: str, timeout=60):
        """Poll until Pause UI shows AND position advances (or audio is
        active). Returns (ok, detail, nodes)."""
        t0 = time.time()
        first_pos = None
        last_pos = None
        saw_pause = False
        nodes = []
        while time.time() - t0 < timeout:
            nodes, _ = self.dump()
            if self.crash_dialog(nodes) or not self.app_pid():
                return False, "crash/process death during playback", nodes
            saw_pause = saw_pause or is_playing_ui(nodes)
            pos = playback_position(nodes)
            if pos is not None:
                if first_pos is None:
                    first_pos = pos
                last_pos = pos
                if saw_pause and pos > first_pos:
                    return True, (f"position advanced {first_pos}s -> {pos}s, "
                                  f"Pause control shown"), nodes
            if saw_pause and pos is not None and pos >= 2 and self.audio_active():
                return True, f"position {pos}s, Pause shown, audio session active", nodes
            time.sleep(2)
        return False, (f"playback not verified in {timeout}s "
                       f"(pause_ui={saw_pause}, position {first_pos}->{last_pos}, "
                       f"title={player_title(nodes)!r})"), nodes

    def exercise_chips(self):
        t0 = time.time()
        self.tap_bottom_bar("Home")
        self.wait_catalog(timeout=60)
        nodes, _ = self.dump()
        chips = chip_candidates(nodes, self.screen_h, limit=3,
                                screen_w=self.screen_w)
        if not chips:
            nodes, shot, hier = self.capture("chips-none")
            self.record("chips", "fail",
                        "no on-screen chip label found near the top of Home",
                        shot, hier, t0)
            return
        tapped, verified, unverified = [], [], []
        for chip in chips:
            nodes, _ = self.dump()
            # Visibility-aware: only tap a chip whose centre is on
            # screen (not clipped by the horizontal row's edge).
            node = visible_match(nodes, chip.label, self.screen_w,
                                 self.screen_h, exact=True,
                                 clickable_only=True, prefer_top=True)
            if not node:
                unverified.append(f"{chip.label} (not on screen)")
                continue
            self.tap_node(node, settle=2.0)
            tapped.append(chip.label)
            # Verify the tap took effect: selected state flips, or the
            # navigated page's header carries the chip label.
            nodes, found = self.wait_for(
                lambda ns, lbl=chip.label:
                    chip_verified(ns, lbl, self.screen_h) or None,
                timeout=10, label=f"chip {chip.label} selected/header")
            (verified if found else unverified).append(chip.label)
            nodes, shot, hier = self.capture(
                "chip-" + re.sub(r"[^a-z0-9]+", "-",
                                 chip.label.lower()).strip("-"))
            if self.crash_dialog(nodes) or not self.app_pid():
                self.record("chips", "fail",
                            f"crash after chip {chip.label!r}", shot, hier, t0)
                return
            # Chips that navigate (Albums/Weddings/Artists) leave Home;
            # go back so the next chip is reachable.
            if best_match(nodes, "Home", exact=True, prefer_bottom=True) is None:
                self.back()
            else:
                self.tap_bottom_bar("Home")
                self.wait_catalog(timeout=30)
        ok = bool(tapped) and not unverified
        self.record("chips", "pass" if ok else "fail",
                    f"tapped: {', '.join(tapped) or 'none'}; "
                    f"verified selected/header: {', '.join(verified) or 'none'}"
                    + (f"; unverified: {', '.join(unverified)}"
                       if unverified else ""), t0=t0)

    def derive_search_queries(self) -> list[str]:
        """Search queries that are guaranteed to hit: first a real
        artist token from the authenticated catalog
        (GET /api/songs?slim=1 with the QA credentials), then the
        configured query, then known fallbacks. Hard-fail only when
        every one of them comes back empty."""
        queries = []
        if self.email and self.password:
            try:
                import http.cookiejar
                jar = http.cookiejar.CookieJar()
                opener = urllib.request.build_opener(
                    urllib.request.HTTPCookieProcessor(jar))
                base = self.base_url.rstrip("/")
                req = urllib.request.Request(
                    f"{base}/api/auth/signin",
                    data=json.dumps({"email": self.email,
                                     "password": self.password}).encode(),
                    headers={"content-type": "application/json",
                             "user-agent": "yidmusic-android-qa"},
                    method="POST")
                with opener.open(req, timeout=30) as resp:
                    resp.read()
                with opener.open(f"{base}/api/songs?slim=1",
                                 timeout=60) as resp:
                    payload = json.loads(
                        resp.read().decode("utf-8", "replace"))
                token = search_query_from_catalog(payload)
                if token:
                    queries.append(token)
                    print(f"search query derived from catalog: {token!r}")
            except Exception as exc:
                print(f"catalog-derived search query unavailable: {exc!r}")
        for q in [self.search_query] + SEARCH_FALLBACK_QUERIES:
            if q and q not in queries:
                queries.append(q)
        return queries

    def exercise_search(self):
        t0 = time.time()
        self.tap_bottom_bar("Home")
        nodes, _ = self.dump()
        node = visible_match(nodes, "Search", self.screen_w, self.screen_h,
                             exact=True, clickable_only=True,
                             prefer_top=True)
        if node is None:
            nodes, shot, hier = self.capture("search-missing")
            self.record("search", "fail",
                        "no Search entry (labelled) found on Home",
                        shot, hier, t0)
            return
        self.tap_node(node, settle=1.5)
        nodes, shot, hier = self.capture("search-open")
        fields = edit_texts(nodes)
        if not fields:
            self.record("search", "fail",
                        "search opened but no text field in hierarchy",
                        shot, hier, t0)
            self.back()
            return
        tried = []
        for query in self.derive_search_queries():
            tried.append(query)
            nodes, _ = self.dump()
            fields = edit_texts(nodes)
            if not fields:
                break
            self.tap_node(fields[0], settle=0.8)
            self.clear_field()
            self.type_text(query)
            self.shell("input", "keyevent", "66", timeout=15)  # ENTER
            nodes, found = self.wait_for(
                lambda ns, q=query: (lambda r: r[0] or r[1] or None)(
                    search_results(ns, q, self.screen_w, self.screen_h)),
                timeout=12, label=f"search results for {query!r}")
            rows, hits = search_results(nodes, query, self.screen_w,
                                        self.screen_h)
            if rows or hits:
                nodes, shot, hier = self.capture("search-results")
                self.record("search", "pass",
                            f"query {query!r} (tried: {', '.join(tried)}); "
                            f"{len(rows)} song row(s), {len(hits)} hit "
                            f"label(s)", shot, hier, t0)
                self.hide_keyboard()
                self.back()
                return
            print(f"search {query!r}: no results, trying next query")
        nodes, shot, hier = self.capture("search-results")
        self.record("search", "fail",
                    f"no results for any query tried: {', '.join(tried)}",
                    shot, hier, t0)
        self.hide_keyboard()
        self.back()

    def close_player_overlay(self):
        """Leave the full-screen player (pause first) so a failed song
        step cannot strand the run on the overlay and poison Samples."""
        try:
            nodes, _ = self.dump()
            if not has_player_overlay(nodes):
                return
            pause = best_match(nodes, "Pause", exact=True,
                               clickable_only=True)
            if pause:
                self.tap_node(pause, settle=0.8)
            self.back(settle=1.2)
            nodes, _ = self.dump()
            if has_player_overlay(nodes):
                self.back(settle=1.2)
        except Exception as exc:
            print(f"close_player_overlay failed: {exc!r}")

    def exercise_song(self):
        try:
            self._exercise_song_inner()
        finally:
            self.close_player_overlay()

    def _exercise_song_inner(self):
        t0 = time.time()
        self.tap_bottom_bar("Home")
        nodes, ok = self.wait_catalog(timeout=90)
        rows = song_candidates(nodes, self.screen_w, self.screen_h)
        if not rows:
            # Scroll once: Quick picks rows sit below the album shelf.
            self.swipe_up()
            nodes, ok = self.wait_catalog(timeout=30)
            rows = song_candidates(nodes, self.screen_w, self.screen_h)
        if not rows:
            nodes, shot, hier = self.capture("song-none")
            self.record("play a song", "fail",
                        "no labelled song row found on Home after catalog wait",
                        shot, hier, t0)
            return
        row = rows[0]
        # Tap the row body, not the trailing More button.
        x = min(row.center[0], int((self.screen_w or 1080) * 0.45))
        tap_at = time.time()
        self.tap(x, row.center[1], settle=0.5)
        nodes, shot, hier = self.capture("song-tapped")
        if self.crash_dialog(nodes) or not self.app_pid():
            self.record("play a song", "fail",
                        f"crash after tapping {row.desc!r}", shot, hier, t0)
            return
        if not player_title(nodes):
            nodes, found = self.wait_for(lambda ns: player_title(ns) or None,
                                         timeout=20, label="player/mini")
            nodes, shot, hier = self.capture("song-player-wait")
            if not found:
                self.record("play a song", "fail",
                            f"tapped {row.desc!r} but no player/mini appeared",
                            shot, hier, t0)
                return
        ok, detail, nodes = self.verify_playing("song", timeout=75)
        start_secs = time.time() - tap_at
        nodes, shot, hier = self.capture("song-playing")
        # Instant start is a hard requirement: tap -> position advancing
        # with Pause shown must land inside the budget, not eventually.
        self.record("instant start", "pass" if (ok and start_secs <= 15) else "fail",
                    f"tap to verified playing in {start_secs:.1f}s (budget 15s)",
                    shot, hier, tap_at)
        title1 = player_title(nodes)
        self.record("play a song", "pass" if ok else "fail",
                    f"tapped {row.desc!r}; player {title1!r}; {detail}",
                    shot, hier, t0)
        if not ok:
            return
        # Next song.
        t1 = time.time()
        nodes, _ = self.dump()
        nxt = best_match(nodes, "Next song", exact=True, clickable_only=True)
        if nxt is None:
            nodes, shot, hier = self.capture("next-missing")
            self.record("next song", "fail", "no Next song control",
                        shot, hier, t1)
            return
        self.tap_node(nxt, settle=3.0)
        ok, detail, nodes = self.verify_playing("next", timeout=60)
        nodes, shot, hier = self.capture("song-next")
        title2 = player_title(nodes)
        self.record("next song", "pass" if ok else "fail",
                    f"{title1!r} -> {title2!r}; {detail}", shot, hier, t1)
        # Pause, then confirm Play is offered again.
        t2 = time.time()
        nodes, _ = self.dump()
        pause = best_match(nodes, "Pause", exact=True, clickable_only=True)
        if pause is None:
            nodes, shot, hier = self.capture("pause-missing")
            self.record("pause song", "fail", "no Pause control while playing",
                        shot, hier, t2)
            return
        self.tap_node(pause, settle=1.5)
        nodes, found = self.wait_for(
            lambda ns: best_match(ns, "Play", exact=True,
                                  clickable_only=True),
            timeout=15, label="Play after pause")
        nodes, shot, hier = self.capture("song-paused")
        self.record("pause song", "pass" if found else "fail",
                    "Play control shown after pause" if found else
                    "no Play control after tapping Pause", shot, hier, t2)
        # Close player -> mini player must show.
        self.back(settle=1.5)
        nodes, found = self.wait_for(
            lambda ns: [n for n in ns if n.desc.startswith("Now playing: ")] or None,
            timeout=15, label="mini player")
        nodes, shot, hier = self.capture("mini-player")
        self.record("mini player", "pass" if found else "fail",
                    f"mini: {player_title(nodes)!r}" if found else
                    "no mini player after closing player", shot, hier, t2)

    def exercise_samples(self):
        t0 = time.time()
        if not self.tap_bottom_bar("Samples"):
            self.record("samples item", "fail", "Samples tab failed", t0=t0)
            return
        nodes, found = self.wait_for(
            lambda ns: sample_candidates(ns, self.screen_h) or None,
            timeout=60, label="sample cards")
        cards = sample_candidates(nodes, self.screen_h)
        if not cards:
            nodes, shot, hier = self.capture("samples-none")
            self.record("samples item", "fail",
                        "no labelled sample card found", shot, hier, t0)
            return
        card = cards[0]
        # Tap card centre-left, away from the Like/Download/More rail.
        x = int((self.screen_w or 1080) * 0.40)
        y = card.center[1]
        self.tap(x, y, settle=3.0)
        nodes, shot, hier = self.capture("samples-tapped")
        if self.crash_dialog(nodes) or not self.app_pid():
            self.record("samples item", "fail",
                        f"crash after tapping {card.desc!r}", shot, hier, t0)
            return
        ok, detail, nodes = self.verify_playing("sample", timeout=75)
        nodes, shot, hier = self.capture("samples-playing")
        self.record("samples item", "pass" if ok else "fail",
                    f"tapped {card.desc!r}; player {player_title(nodes)!r}; {detail}",
                    shot, hier, t0)
        if ok:
            nodes, _ = self.dump()
            pause = best_match(nodes, "Pause", exact=True, clickable_only=True)
            if pause:
                self.tap_node(pause, settle=1.0)
        self.back(settle=1.5)

    def find_visible_scrolling(self, label, max_swipes=4):
        """Find a visibility-aware match, swiping up and re-dumping up
        to max_swipes times. A row that exists in the hierarchy below
        the fold (centre off screen / under the bottom bar) is not
        tappable until scrolled into view. Returns (nodes, node|None)."""
        nodes = []
        for attempt in range(max_swipes + 1):
            nodes, _ = self.dump()
            if self.dismiss_dialogs(nodes):
                nodes, _ = self.dump()
            node = visible_match(nodes, label, self.screen_w,
                                 self.screen_h, exact=True,
                                 clickable_only=True)
            if node is not None:
                return nodes, node
            if attempt < max_swipes:
                self.swipe_up()
        return nodes, None


    def _tap_label(self, label, marker, name, max_swipes=6, back_after=True):
        """Tap a labelled row (scrolling to it), verify a marker label on
        the opened screen, optionally go back. Hard failure either way."""
        t0 = time.time()
        nodes, node = self.find_visible_scrolling(label, max_swipes=max_swipes)
        if node is None:
            nodes, shot, hier = self.capture("add-missing-" + name.replace(" ", "-"))
            self.record(name, "fail", f"label {label!r} not found on screen",
                        shot, hier, t0)
            return False
        self.tap_node(node, settle=2.0)
        nodes, found = self.wait_for(
            lambda ns: best_match(ns, marker, exact=False) or None,
            timeout=15, label=marker)
        nodes, shot, hier = self.capture("add-" + name.replace(" ", "-"))
        ok = bool(found) and not self.crash_dialog(nodes) and bool(self.app_pid())
        self.record(name, "pass" if ok else "fail",
                    f"tapped {label!r}; marker {marker!r} " +
                    ("shown" if found else "NOT shown"), shot, hier, t0)
        if back_after:
            self.back(settle=1.2)
        return ok

    def exercise_additions(self):
        # --- Library: playlists ---
        self.tap_bottom_bar("Library")
        t0 = time.time()
        nodes, node = self.find_visible_scrolling("New playlist", max_swipes=3)
        if node is None:
            nodes, shot, hier = self.capture("add-new-playlist-missing")
            self.record("additions: new playlist", "fail",
                        "New playlist row not in Library", shot, hier, t0)
        else:
            self.tap_node(node, settle=2.0)
            nodes, _ = self.dump()
            field = visible_match(nodes, "New playlist name", self.screen_w,
                                  self.screen_h, exact=True)
            create = visible_match(nodes, "Create playlist", self.screen_w,
                                   self.screen_h, exact=True, clickable_only=True)
            if field and create:
                self.tap_node(field, settle=0.8)
                self.type_text("QA Mix")
                self.hide_keyboard()
                nodes, _ = self.dump()
                create = visible_match(nodes, "Create playlist", self.screen_w,
                                       self.screen_h, exact=True,
                                       clickable_only=True) or create
                self.tap_node(create, settle=2.0)
                nodes, found = self.wait_for(
                    lambda ns: best_match(ns, "QA Mix", exact=False) or None,
                    timeout=15, label="created playlist")
                nodes, shot, hier = self.capture("add-playlist-created")
                self.record("additions: new playlist",
                            "pass" if found else "fail",
                            "created playlist QA Mix and opened it" if found
                            else "playlist creation did not open QA Mix",
                            shot, hier, t0)
                self.tap_bottom_bar("Library")
            else:
                nodes, shot, hier = self.capture("add-playlist-sheet")
                self.record("additions: new playlist", "fail",
                            "create-playlist sheet missing name field or "
                            "Create playlist button", shot, hier, t0)
                self.back(settle=1.0)
        for label, marker, name in [
                ("Import playlist", "Import playlist", "additions: import playlist"),
                ("Wedding planner", "Wedding part: Kabbalas Panim",
                 "additions: wedding planner")]:
            self.tap_bottom_bar("Library")
            if label == "Import playlist":
                # Opens a dialog; verify then cancel with Back.
                self._tap_label(label, marker, name, max_swipes=8)
            else:
                self._tap_label(label, marker, name, max_swipes=8)
        # --- Notifications bell ---
        self.tap_bottom_bar("Home")
        self.wait_catalog(timeout=30)
        self._tap_label("Notifications", "Mark all as read",
                        "additions: notifications", max_swipes=0)
        # --- Made for you: Daily Mix plays ---
        self.tap_bottom_bar("Explore")
        t0 = time.time()
        nodes, node = self.find_visible_scrolling("Daily Mix", max_swipes=4)
        if node is None:
            nodes, shot, hier = self.capture("add-daily-missing")
            self.record("additions: daily mix", "fail",
                        "Daily Mix card not in Explore", shot, hier, t0)
        else:
            self.tap_node(node, settle=2.0)
            ok, detail, nodes = self.verify_playing("daily mix", timeout=45)
            nodes, shot, hier = self.capture("add-daily-playing")
            self.record("additions: daily mix", "pass" if ok else "fail",
                        detail, shot, hier, t0)
            self.close_player_overlay()
        # --- Settings additions tap-through ---
        self.tap_bottom_bar("Home")
        nodes, _ = self.dump()
        settings = visible_match(nodes, "Settings", self.screen_w,
                                 self.screen_h, exact=True,
                                 clickable_only=True, prefer_top=True)
        if settings is None:
            self.record("additions: settings rows", "fail",
                        "Settings entry not found", t0=time.time())
            return
        self.tap_node(settings, settle=2.0)
        # Presence of toggle rows (scroll the whole settings page).
        wanted = ["New albums", "Followed singers", "Data saver",
                  "High quality", "Gapless playback", "Kids mode",
                  "Parent PIN to exit", "Android Auto", "Sleep timer"]
        seen = set()
        for _ in range(8):
            nodes, _ = self.dump()
            for n in nodes:
                if n.desc in wanted or n.text in wanted:
                    seen.add(n.desc or n.text)
            if len(seen) >= len(wanted):
                break
            self.swipe_up()
        nodes, shot, hier = self.capture("add-settings-rows")
        missing = [w for w in wanted if w not in seen]
        self.record("additions: settings rows",
                    "pass" if not missing else "fail",
                    "all addition rows present" if not missing
                    else f"missing rows: {missing}", shot, hier)
        # Open each additions page and come back to Settings.
        pages = [
            ("Equalizer", "Equalizer on", "additions: equalizer"),
            ("Smart downloads", "Download now", "additions: smart downloads"),
            ("Family profiles", "Add family profile", "additions: family"),
            ("Premium", "Notify me later", "additions: premium"),
            ("Your year in music", "Share my year", "additions: year stats"),
            ("Top Charts", "Top artists", "additions: top charts"),
            ("Mood mixes", "Daily Mix", "additions: mood mixes"),
            ("Wedding planner", "Share with band", "additions: wedding planner page"),
        ]
        for label, marker, name in pages:
            # Settings rebuilds at the top on Back, so each search
            # scrolls down from the top of the page.
            self._tap_label(label, marker, name, max_swipes=14)
            nodes, _ = self.dump()
            if not best_match(nodes, "Check for updates", exact=True) and \
                    not best_match(nodes, "Sign out", exact=True) and \
                    not best_match(nodes, "Account", exact=True):
                self.tap_bottom_bar("Home")
                nodes, _ = self.dump()
                st = visible_match(nodes, "Settings", self.screen_w,
                                   self.screen_h, exact=True,
                                   clickable_only=True, prefer_top=True)
                if st:
                    self.tap_node(st, settle=2.0)
        # Car mode opens and exits cleanly.
        nodes, node = self.find_visible_scrolling("Open car mode", max_swipes=14)
        t0 = time.time()
        if node is None:
            self.record("additions: car mode", "fail",
                        "Open car mode row not found", t0=t0)
        else:
            self.tap_node(node, settle=2.0)
            nodes, found = self.wait_for(
                lambda ns: best_match(ns, "Exit car mode", exact=True) or None,
                timeout=15, label="car mode")
            nodes, shot, hier = self.capture("add-car-mode")
            self.record("additions: car mode", "pass" if found else "fail",
                        "car mode with Exit shown" if found
                        else "car mode did not open", shot, hier, t0)
            if found:
                exit_node = visible_match(nodes, "Exit car mode", self.screen_w,
                                          self.screen_h, exact=True,
                                          clickable_only=True)
                if exit_node:
                    self.tap_node(exit_node, settle=1.2)
        self.tap_bottom_bar("Home")

    def exercise_settings(self):
        t0 = time.time()
        self.tap_bottom_bar("Home")
        nodes, _ = self.dump()
        node = visible_match(nodes, "Settings", self.screen_w,
                             self.screen_h, exact=True,
                             clickable_only=True, prefer_top=True)
        if node is None:
            nodes, shot, hier = self.capture("settings-missing")
            self.record("settings", "fail",
                        "no on-screen labelled Settings/profile entry "
                        "on Home", shot, hier, t0)
            return
        self.tap_node(node, settle=2.0)
        nodes, fb = self.find_visible_scrolling("Send feedback",
                                                max_swipes=12)
        nodes, shot, hier = self.capture("settings")
        if self.crash_dialog(nodes) or not self.app_pid():
            self.record("settings", "fail", "crash in settings",
                        shot, hier, t0)
            return
        # The capture re-dump may have moved nothing, but re-resolve the
        # row visibility-aware before tapping it.
        fb = visible_match(nodes, "Send feedback", self.screen_w,
                           self.screen_h, exact=True, clickable_only=True) \
            or fb
        self.record("settings", "pass" if fb else "fail",
                    "Settings opened, Send feedback row on screen"
                    if fb else
                    "Settings opened but no on-screen Send feedback row "
                    "after 4 scrolls", shot, hier, t0)
        if not fb:
            # Only Back out of Settings itself; Back on Home exits the app.
            if any(best_match(nodes, m, exact=True) for m in
                   ("Check for updates", "Sign out", "Background play")):
                self.back()
            else:
                self.tap_bottom_bar("Home")
            return
        # Feedback screen.
        t1 = time.time()
        self.tap_node(fb, settle=2.0)
        nodes, found = self.wait_for(
            lambda ns: [n for n in ns if n.desc == "Write your feedback"] or None,
            timeout=20, label="feedback input")
        self.hide_keyboard()
        nodes, send = self.find_visible_scrolling("Send feedback",
                                                  max_swipes=2)
        nodes, shot, hier = self.capture("feedback")
        send = visible_match(nodes, "Send feedback", self.screen_w,
                             self.screen_h, exact=True,
                             clickable_only=True) or send
        ok = bool(found and send)
        self.record("feedback", "pass" if ok else "fail",
                    "feedback input + on-screen Send button present" if ok else
                    f"feedback screen incomplete (input={bool(found)}, "
                    f"send_on_screen={bool(send)})", shot, hier, t1)
        self.hide_keyboard()
        nodes, _ = self.dump()
        if any(n.desc == "Write your feedback" for n in nodes):
            self.back(settle=1.0)  # feedback -> settings
            nodes, _ = self.dump()
        if any(best_match(nodes, m, exact=True) for m in
               ("Check for updates", "Sign out", "Background play")):
            self.back(settle=1.0)  # settings -> home

    def collect_logcat(self):
        t0 = time.time()
        rc, out, _ = self.adb("logcat", "-d", "-v", "threadtime",
                              timeout=60)
        logcat = redact(out.decode("utf-8", "replace"),
                        [self.password, self.email])
        (self.out / "logcat.txt").write_text(logcat, encoding="utf-8",
                                             errors="replace")
        crashes = scan_logcat_for_crash(logcat, self.package)
        self.report.crashes = crashes
        (self.out / "logcat-crash.txt").write_text(
            "\n\n".join(crashes) if crashes else
            f"No FATAL EXCEPTION / AndroidRuntime crash for "
            f"{self.package} in logcat.\n",
            encoding="utf-8")
        if crashes:
            self.record("logcat crash scan", "fail",
                        f"{len(crashes)} crash block(s) for "
                        f"{self.package}; see logcat-crash.txt", t0=t0)
        else:
            self.record("logcat crash scan", "pass",
                        f"no FATAL EXCEPTION / AndroidRuntime crash for "
                        f"{self.package}", t0=t0)

    def write_report(self):
        data = asdict(self.report)
        data["hard_failures"] = [s.name for s in self.report.hard_failures]
        (self.out / "report.json").write_text(
            redact(json.dumps(data, indent=2), [self.password, self.email]),
            encoding="utf-8")
        icon = {"pass": "PASS", "fail": "FAIL", "warn": "WARN",
                "skip": "SKIP"}
        lines = [
            "## YidMusic Android emulator QA",
            "",
            f"- Package: `{self.package}`  Catalog: {self.base_url}",
            f"- Started (UTC): {self.report.started}",
            f"- Result: **{'FAIL' if self.report.hard_failures else 'PASS'}**"
            f" ({len(self.report.hard_failures)} hard failure(s), "
            f"{sum(1 for s in self.report.steps if s.status == 'warn')} "
            f"warning(s))",
            "",
            "| Step | Result | Detail | Evidence |",
            "|---|---|---|---|",
        ]
        for s in self.report.steps:
            ev = ", ".join(p for p in (s.screenshot, s.hierarchy) if p)
            detail = s.detail.replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {s.name} | {icon.get(s.status, s.status)} "
                         f"| {detail} | {ev} |")
        if self.report.crashes:
            lines += ["", "### Crashes (logcat)", "", "```",
                      "\n\n".join(self.report.crashes)[:4000], "```"]
        lines += ["", "Screenshots, hierarchy dumps and logcat are in the "
                      "`yidmusic-android-qa-*` artifact."]
        (self.out / "report.md").write_text(
            redact("\n".join(lines) + "\n", [self.password, self.email]),
            encoding="utf-8")

    def run(self, apk: str) -> int:
        try:
            self.wait_boot()
            if self.install(apk) and self.launch():
                if self.sign_in():
                    for label in BOTTOM_BAR:
                        self.tap_bottom_bar(label)
                    self.exercise_chips()
                    self.exercise_search()
                    self.exercise_song()
                    self.exercise_samples()
                    self.exercise_additions()
                    self.exercise_settings()
                    # Final state + a scroll on Home for good measure.
                    self.tap_bottom_bar("Home")
                    self.swipe_up()
                    nodes, shot, hier = self.capture("final-home-scrolled")
                    self.record("final state", "pass"
                                if self.app_pid() else "fail",
                                "process alive at end of run"
                                if self.app_pid() else "process died",
                                shot, hier)
        except Exception as exc:  # never lose the artifacts to a driver bug
            import traceback
            traceback.print_exc()
            self.record("driver", "fail", f"driver exception: {exc!r}")
            try:
                self.capture("driver-exception")
            except Exception:
                pass
        finally:
            try:
                self.collect_logcat()
            except Exception as exc:
                self.record("logcat crash scan", "fail",
                            f"could not collect logcat: {exc!r}")
            self.write_report()
        failures = self.report.hard_failures
        print(f"\nQA {'FAILED' if failures else 'PASSED'}: "
              f"{len(failures)} hard failure(s); report in {self.out}/")
        return 1 if failures else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_create = sub.add_parser("create-account",
                              help="create a throwaway QA account via API")
    p_create.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p_create.add_argument("--run-tag", default="")
    p_create.add_argument("--env-file", default=None,
                          help="write QA_EMAIL/QA_PASSWORD here "
                               "(default: $GITHUB_ENV)")

    p_run = sub.add_parser("run", help="install and drive the app")
    p_run.add_argument("--apk", required=True)
    p_run.add_argument("--out", default="qa-output")
    p_run.add_argument("--package", default=DEFAULT_PACKAGE)
    p_run.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p_run.add_argument("--search-query",
                       default=os.environ.get("QA_SEARCH_QUERY", "Avraham"))

    args = parser.parse_args(argv)
    if args.command == "create-account":
        return create_account(args.base_url, args.run_tag, args.env_file)
    driver = Driver(
        out=Path(args.out),
        package=args.package,
        base_url=args.base_url,
        email=os.environ.get("QA_EMAIL", ""),
        password=os.environ.get("QA_PASSWORD", ""),
        search_query=args.search_query,
    )
    return driver.run(args.apk)


if __name__ == "__main__":
    sys.exit(main())
