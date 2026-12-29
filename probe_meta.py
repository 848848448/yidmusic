import os, asyncio, json
from telethon import TelegramClient
from telethon.sessions import StringSession
async def main():
    proxy=None; pu=os.environ.get('https_proxy') or os.environ.get('HTTPS_PROXY')
    if pu:
        import socks; from urllib.parse import urlparse,unquote
        u=urlparse(pu); proxy=(socks.HTTP,u.hostname,u.port,True,unquote(u.username) if u.username else None,unquote(u.password) if u.password else None)
    sess=open(os.path.join(os.path.dirname(__file__),'.session-once')).read().strip()
    c=TelegramClient(StringSession(sess),36697859,os.environ['TG_API_HASH'],proxy=proxy)
    await c.start()
    samples={'ExpressMusicDrops':[15026,15000,14900,1000,100],'JewasityMusic':[2277,2200,1000],'MusicOnTime':[21502,21500,21400],'Yiddish_Music_Playlist':[975,900,500],'Weddingstodownload':[2182,2100,1000],'Yiddish_Music_Videos':[242,200],'YiddisheMusic':[132,110]}
    for src,ids in samples.items():
        try: ent=await c.get_entity(src)
        except Exception as e: print(src,'entity err',type(e).__name__); continue
        for mid in ids:
            m=await c.get_messages(ent,ids=mid)
            if not m: print(src,mid,'none'); continue
            doc=m.document
            print('\n',src,mid,'grouped',m.grouped_id,'kind','audio' if m.audio else 'video' if m.video else type(m.media).__name__ if m.media else None)
            print(' caption',repr((m.message or '')[:200]))
            print(' file',repr(getattr(m.file,'name',None)),getattr(m.file,'mime_type',None),getattr(m.file,'size',None))
            pass # audio attrs below
            if doc:
                print(' doc thumbs',[(type(t).__name__,getattr(t,'type',None),getattr(t,'w',None),getattr(t,'h',None),len(getattr(t,'bytes',b'') or b'')) for t in (doc.thumbs or [])])
                print(' attrs',[(type(a).__name__,getattr(a,'file_name',None),getattr(a,'title',None),getattr(a,'performer',None),getattr(a,'w',None),getattr(a,'h',None)) for a in doc.attributes])
            if m.photo: print(' photo sizes',[(type(s).__name__,getattr(s,'type',None),getattr(s,'w',None),getattr(s,'h',None)) for s in m.photo.sizes])
            # neighbors for grouped/photo context
            nb=await c.get_messages(ent,ids=[mid-2,mid-1,mid+1,mid+2])
            for n in nb:
                if n: print('  nb',n.id,'grouped',n.grouped_id,'media',type(n.media).__name__ if n.media else None,'cap',repr((n.message or '')[:80]),'file',repr(getattr(n.file,'name',None)) if n.file else None)
    await c.disconnect()
asyncio.run(main())
