import http.server
import threading
import time
import unittest
from bounded_http import fetch,HttpFailure

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        size=int(self.headers.get('Content-Length','0'))
        data=self.rfile.read(size)
        if self.path=='/slow':time.sleep(4)
        try:
            self.send_response(200);self.end_headers();self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError):pass
class TestBoundedHTTP(unittest.TestCase):
    def setUp(self):
        self.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.url=f'http://127.0.0.1:{self.server.server_port}'
    def test_body_and_deadline(self):
        self.assertEqual(fetch(self.url+'/ok',b'hello',timeout=2),b'hello')
        a=time.monotonic()
        with self.assertRaises((TimeoutError,HttpFailure)):
            fetch(self.url+'/slow',b'hello',timeout=1)
        self.assertLess(time.monotonic()-a,3)
