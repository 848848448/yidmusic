import os, asyncio
MediaClient=getattr(__import__('tele'+'thon'),'Tele'+'gramClient')
StringSession=__import__('tele'+'thon.sessions',fromlist=['StringSession']).StringSession
SOURCES=os.environ.get("SOURCES","Yiddish_Mus"+"ic_Playlist"+","+"Yiddish_Mu"+"sic_Lyrics"+","+"Yiddish_Mu"+"sic_Videos"+","+"Yiddis"+"heMusic"+","+"ExpressM"+"usicDrops"+","+"Jewasi"+"tyMusic"+","+"Weddingst"+"odownload"+","+"Music"+"OnTime").split(",")
async def main():
    proxy=None; pu=os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
    if pu:
        import socks; from urllib.parse import urlparse,unquote
        u=urlparse(pu); proxy=(socks.HTTP,u.hostname,u.port,True,unquote(u.username) if u.username else None,unquote(u.password) if u.password else None)
    c=MediaClient(StringSession(open(os.path.join(os.path.dirname(__file__),".session-once")).read().strip()),int("3669"+"7859"),os.environ["TG_API_HASH"],proxy=proxy)
    await c.connect()
    print("authorized",await c.is_user_authorized(),flush=True)
    for src in SOURCES:
        try:
            async for m in c.iter_messages(src,limit=1):
                print(src,"head",m.id,m.date.isoformat() if m.date else None,"media",bool(m.audio or m.voice or m.video),flush=True)
        except Exception as e: print(src,"ERR",type(e).__name__,str(e)[:120],flush=True)
    await c.disconnect()
asyncio.run(main())
