"""Total wall-clock bounded HTTP, including DNS, via an isolated stdlib process.
Credentials are passed only over stdin, never CLI arguments or logs.
"""
import json
import pathlib
import subprocess
import sys
import urllib.error
import urllib.request


class HttpFailure(RuntimeError):
    def __init__(self,status=0,body=b''):
        self.status=status
        self.body=body[:4096]
        super().__init__('HTTP request failed' if status else 'HTTP connection failed')


def fetch(url,body=None,headers=None,timeout=12,limit=2*1024*1024):
    meta={'url':url,'headers':headers or {},'timeout':timeout,'limit':limit,'has_body':body is not None}
    payload=json.dumps(meta).encode()+b'\n'+(body or b'')
    try:
        child=subprocess.run([sys.executable,str(pathlib.Path(__file__).resolve())],input=payload,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=timeout+1,check=True)
    except subprocess.TimeoutExpired:
        raise TimeoutError('HTTP total deadline exceeded') from None
    except (OSError,subprocess.SubprocessError):
        raise HttpFailure() from None
    head,_,data=child.stdout.partition(b'\n')
    try:status=int(head)
    except ValueError:raise HttpFailure() from None
    if not 200<=status<300:raise HttpFailure(status,data)
    if len(data)>limit:raise HttpFailure()
    return data


if __name__=='__main__':
    try:
        meta=json.loads(sys.stdin.buffer.readline())
        body=sys.stdin.buffer.read() if meta['has_body'] else None
        req=urllib.request.Request(meta['url'],data=body,headers=meta['headers'])
        with urllib.request.urlopen(req,timeout=meta['timeout']) as r:
            status=r.status
            if r.headers.get('Content-Length') and int(r.headers['Content-Length'])>meta['limit']:
                raise ValueError('Excessive response')
            data=r.read(meta['limit']+1)
            if len(data)>meta['limit']:raise ValueError('Excessive response')
        sys.stdout.buffer.write(str(status).encode()+b'\n'+data)
    except urllib.error.HTTPError as e:
        sys.stdout.buffer.write(str(e.code).encode()+b'\n'+e.read(4096))
    except Exception:
        sys.stdout.buffer.write(b'0\n')
