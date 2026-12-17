# Proxy HTTP (absolute-URI) + CONNECT con límite de velocidad y corte por archivo.
# *.genly.test se resuelve a 127.0.0.1 (prueba local del Worker).
import asyncio, os, sys, time, json
from urllib.parse import urlsplit
PORT=int(sys.argv[1]); RATE=float(sys.argv[2])*1024*1024; CUT_FLAG=sys.argv[3]; LOG=sys.argv[4]
def log(**k):
    k['t']=round(time.time(),3)
    with open(LOG,'a') as f: f.write(json.dumps(k)+'\n')
async def pipe(r,w,limit,stat):
    try:
        start=time.time(); sent=0
        while not os.path.exists(CUT_FLAG):
            data=await r.read(65536)
            if not data: break
            w.write(data); await w.drain(); sent+=len(data)
            if limit:
                stat['down']+=len(data)
                ahead=sent/RATE-(time.time()-start)
                if ahead>0: await asyncio.sleep(ahead)
    except Exception: pass
    finally:
        try: w.close()
        except Exception: pass
async def handle(cr,cw):
    try:
        head=b''
        while True:
            line=await cr.readline()
            if not line: return
            head+=line
            if line in (b'\r\n',b'\n'): break
        if os.path.exists(CUT_FLAG):
            log(ev='refused'); cw.transport.abort(); return
        reqline,rest=head.split(b'\r\n',1)
        method,target,ver=reqline.decode().split(' ',2)
        if method=='CONNECT':
            host,port=target.rsplit(':',1); first=b''
        else:
            u=urlsplit(target); host=u.hostname; port=u.port or 80
            path=(u.path or '/')+('?'+u.query if u.query else '')
            hdrs=[l for l in rest.split(b'\r\n') if l and not l.lower().startswith((b'connection:',b'proxy-connection:',b'keep-alive:'))]
            first=f'{method} {path} {ver}\r\n'.encode()+b'\r\n'.join(hdrs)+b'\r\nConnection: close\r\n\r\n'
        addr='127.0.0.1' if host.endswith('.genly.test') else host
        sr,sw=await asyncio.open_connection(addr,int(port))
        if method=='CONNECT':
            cw.write(b'HTTP/1.1 200 Connection established\r\n\r\n'); await cw.drain()
        else:
            sw.write(first); await sw.drain()
        stat={'down':0}; tid=id(cw)
        log(ev='open',host=host,method=method,tid=tid)
        async def watch():
            while not os.path.exists(CUT_FLAG): await asyncio.sleep(0.2)
            for w in (cw,sw):
                try: w.transport.abort()
                except Exception: pass
        wt=asyncio.create_task(watch())
        await asyncio.gather(pipe(cr,sw,False,stat),pipe(sr,cw,True,stat))
        wt.cancel(); log(ev='close',tid=tid,down=stat['down'],cut=os.path.exists(CUT_FLAG))
    except Exception as e:
        try: cw.transport.abort()
        except Exception: pass
async def main():
    s=await asyncio.start_server(handle,'127.0.0.1',PORT)
    async with s: await s.serve_forever()
asyncio.run(main())
