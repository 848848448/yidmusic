#!/usr/bin/env python3
"""Deploy YidMusic to its Cloudflare account (free plan).
Needs a registered connector for that account: set CF_CONNECTOR (default
custom.cloudflare-yidmusic). Token needs ONLY Workers Scripts: Edit +
Account Settings: Read — no KV permission (owner order: no KV). Optional env secrets BOT_TOKEN, CHANNEL_ID,
INGEST_SECRET are bound as secret_text and never printed; omitting them on a
redeploy wipes them, so pass all three once the copier secrets exist.
"""
import json, sys, uuid, urllib.request, urllib.error, os
sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request, read_json_response

ACCOUNT = "0f0d034a"+"95bc81f2"+"92b20ffc"+"b30f2297"
CONN = os.environ.get("CF_CONNECTOR", "custom.cloudflare-yidmusic")
SCRIPT = "yidmusic"
BASE = f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}"

def call(method, path, data=None, ctype="application/json"):
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if ctype: req.add_header("Content-Type", ctype)
    add_surrogate_to_request(req, CONN, allowed_hosts=["api.cloudflare.com"])
    try:
        with urllib.request.build_opener().open(req, timeout=60) as r:
            return r.status, read_json_response(r)
    except urllib.error.HTTPError as e:
        print(method, path, e.code, e.read()[:800]); sys.exit(1)

# NO KV, NO D1: index is a pinned document in the media library channel;
# seed is embedded in worker.js, so a fresh deploy works immediately.
# Upload worker
code = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"worker.js"), "rb").read()
bindings = []  # NO KV
for name in ("BOT_TOKEN", "CHANNEL_ID", "INGEST_SECRET"):
    if os.environ.get(name):
        bindings.append({"type": "secret_text", "name": name, "text": os.environ[name]})
meta = {"main_module": "worker.js", "compatibility_date": "2025-01-01", "bindings": bindings}
b = "----" + uuid.uuid4().hex
def part(name, ctype, data, filename=None):
    h = f'--{b}\r\nContent-Disposition: form-data; name="{name}"'
    if filename: h += f'; filename="{filename}"'
    return (h + f"\r\nContent-Type: {ctype}\r\n\r\n").encode() + data + b"\r\n"
body = part("metadata", "application/json", json.dumps(meta).encode()) \
     + part("worker.js", "application/javascript+module", code, "worker.js") \
     + f"--{b}--\r\n".encode()
status, j = call("PUT", f"/workers/scripts/{SCRIPT}", body, f"multipart/form-data; boundary={b}")
print("worker", status, "success", j.get("success"),
      "secrets", [x["name"] for x in bindings if x["type"] == "secret_text"])

# workers.dev subdomain on + print URL
call("POST", f"/workers/scripts/{SCRIPT}/subdomain", json.dumps({"enabled": True}).encode())
_, j = call("GET", "/workers/subdomain")
sub = (j.get("result") or {}).get("subdomain")
print("URL", f"https://{SCRIPT}.{sub}.workers.dev" if sub else "subdomain unknown, check dashboard")
