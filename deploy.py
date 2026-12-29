#!/usr/bin/env python3
import json,sys,uuid,urllib.request,urllib.error,os
sys.path.insert(0,"/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request, read_json_response
ACCOUNT="f4c81a42"+"b5a39505"+"cf2cd826"+"4f0a66de"; SCRIPT="yidmusic"
code=open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"worker.js"),"rb").read()
bindings=[]  # NO KV (owner order): index lives pinned in media library
# secrets passed via env only at deploy time, stored as secret_text bindings, never printed
for name in ("BOT_TOKEN","CHANNEL_ID","INGEST_SECRET","GOOGLE_CLIENT_ID","GOOGLE_CLIENT_SECRET"):
    if os.environ.get(name): bindings.append({"type":"secret_text","name":name,"text":os.environ[name]})
meta={"main_module":"worker.js","compatibility_date":"2025-01-01","bindings":bindings}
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
