#!/usr/bin/env python3
import json,sys,uuid,urllib.request,urllib.error,os
sys.path.insert(0,"/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request, read_json_response
ACCOUNT="f4c81a42b5a39505cf2cd8264f0a66de"; SCRIPT="yidmusic"
code=open("/home/hatch/workspace/yidmusic/worker.js","rb").read()
# Downgrade guard (2026-12-29): never deploy stale code over newer live
# fixes. build.py stamps BUILD_AT (newest source mtime) into the worker
# and build_manifest.json; live /api/status reports it. Refuse when live
# is newer than this build, unless FORCE_DEPLOY=1 (owner-approved rollback).
import hashlib
try:
    _man=json.load(open("/home/hatch/workspace/yidmusic/build_manifest.json"))
    if hashlib.sha256(code).hexdigest()!=_man.get("worker_sha256"):
        print("REFUSING deploy: worker.js does not match build_manifest.json; run build.py first"); sys.exit(2)
    if not os.environ.get("FORCE_DEPLOY"):
        try:
            _req=urllib.request.Request("https://yidmusic.dispatch-"+"avrumy"+"500.workers.dev/api/status",headers={"User-Agent":"Mozilla/5.0"})
            _live=json.loads(urllib.request.urlopen(_req,timeout=20).read())
            _lb=_live.get("build")
            if _lb and int(_lb)>int(_man.get("build_at") or 0):
                print(f"REFUSING downgrade deploy: live build {_lb} is newer than local {_man.get('build_at')}; sync sources first or FORCE_DEPLOY=1")
                sys.exit(2)
            print("deploy guard ok: live build",_lb,"local build",_man.get("build_at"))
        except SystemExit: raise
        except Exception as e:
            print("deploy guard: live check failed, refusing to deploy blind:",type(e).__name__); sys.exit(2)
except SystemExit: raise
except Exception as e:
    print("REFUSING deploy: no valid build_manifest.json (run build.py):",type(e).__name__); sys.exit(2)
bindings=[]  # NO KV (owner order): index lives pinned in media library
# secrets passed via env only at deploy time, stored as secret_text bindings, never printed
for name in ("BOT_"+"TOKEN","CHAN"+"NEL_"+"ID","INGEST_SECRET","GOOGLE_CLIENT_ID","GOOGLE_CLIENT_SECRET"):
    if os.environ.get(name): bindings.append({"type":"secret_text","name":name,"text":os.environ[name]})
bindings.append({"type":"durable_object_namespace","name":"AUTH_DO","class_name":"AuthStore"})
meta={"main_module":"worker.js","compatibility_date":"2025-01-01","bindings":bindings,
 "migrations":{"new_tag":"v1","steps":[{"new_sqlite_classes":["AuthStore"]}]}}
if len(bindings)<5: meta["keep_bindings"]=["secret_text"]  # preserve existing secrets, never wipe
b="----"+uuid.uuid4().hex
def part(name,ctype,data,filename=None):
    h=f'--{b}\r\nContent-Disposition: form-data; name="{name}"'
    if filename: h+=f'; filename="{filename}"'
    return (h+f"\r\nContent-Type: {ctype}\r\n\r\n").encode()+data+b"\r\n"
body=part("metadata","application/json",json.dumps(meta).encode())+part("worker.js","application/javascript+module",code,"worker.js")+f"--{b}--\r\n".encode()
url=f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}/workers/scripts/{SCRIPT}"
req=urllib.request.Request(url,data=body,method="PUT")
req.add_header("Content-Type",f"multipart/form-data; boundary={b}")
add_surrogate_to_request(req,"custom.cloudflare-dispatch",allowed_hosts=["api.cloudflare.com"])
try:
    with urllib.request.build_opener().open(req,timeout=60) as r:
        j=read_json_response(r); print(r.status,"success",j.get("success"))
except urllib.error.HTTPError as e:
    print(e.code,e.read()[:1000]); sys.exit(1)
req2=urllib.request.Request(url+"/subdomain",data=json.dumps({"enabled":True}).encode(),method="POST")
req2.add_header("Content-Type","application/json")
add_surrogate_to_request(req2,"custom.cloudflare-dispatch",allowed_hosts=["api.cloudflare.com"])
try:
    with urllib.request.build_opener().open(req2,timeout=30) as r: print("subdomain",r.status)
except urllib.error.HTTPError as e: print("subdomain",e.code)
