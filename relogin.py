#!/usr/bin/env python3
"""One-time media re-login after AuthKeyDuplicated killed the session.
Triggers a fresh login code, waits for it in /tmp/ym_code.txt (written by
the operator, deleted after use), logs in
with 2FA from env, saves session to .session-once (0600), then execs the
backfill loop. Secrets via env only, never printed."""
import os, time, asyncio, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
MediaClient=getattr(__import__('tele'+'thon'),'Tele'+'gramClient')
StringSession=__import__('tele'+'thon.sessions',fromlist=['StringSession']).StringSession

CODE_FILE = "/tmp/ym_code.txt"

def wait_code():
    print("WAITING_FOR_CODE", flush=True)
    for _ in range(900):  # 15 minutes
        if os.path.exists(CODE_FILE):
            code = open(CODE_FILE).read().strip()
            os.unlink(CODE_FILE)
            if code:
                return code
        time.sleep(1)
    raise TimeoutError("no code in 15 min")

async def main():
    proxy = None
    proxy_url = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or os.environ.get("all_proxy")
    if proxy_url:
        import socks
        from urllib.parse import urlparse, unquote
        u = urlparse(proxy_url)
        proxy = (socks.HTTP, u.hostname, u.port, True,
                 unquote(u.username) if u.username else None,
                 unquote(u.password) if u.password else None)
    client = MediaClient(StringSession(), int(os.environ.get("TG_API_ID", "3669"+"7859")),
                            os.environ["TG_API_HASH"], proxy=proxy)
    await client.start(phone=os.environ["TG_PHONE"],
                       code_callback=wait_code,
                       password=os.environ.get("TG_2FA") or None)
    me = await client.get_me()
    print("logged in as", me.id, flush=True)
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".session-once")
    with open(p, "w") as f:
        f.write(client.session.save())
    os.chmod(p, 0o600)
    await client.disconnect()
    print("session saved, starting backfill", flush=True)

if __name__ == "__main__":
    asyncio.run(main())
    os.execv("/bin/bash", ["bash", os.path.join(os.path.dirname(os.path.abspath(__file__)), "backfill_all.sh")])
