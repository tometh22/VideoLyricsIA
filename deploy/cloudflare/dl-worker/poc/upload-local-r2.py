import json, urllib.request, urllib.parse, sys
B='http://127.0.0.1:8787'; key='poc/umg_master.mov'; f='test-4_5GiB.bin'; P=64*1024*1024
def req(path, data=None, method='POST'):
    r=urllib.request.Request(B+path, data=data, method=method); return json.loads(urllib.request.urlopen(r, timeout=600).read())
up=req(f'/dev/mpu/create?key={key}')['uploadId']
parts=[]; n=0
with open(f,'rb') as fh:
    while True:
        b=fh.read(P)
        if not b: break
        n+=1; parts.append(req(f'/dev/mpu/part?key={key}&uploadId={urllib.parse.quote(up)}&n={n}', b, 'PUT'))
print(req(f'/dev/mpu/complete?key={key}&uploadId={urllib.parse.quote(up)}', json.dumps(parts).encode()))
