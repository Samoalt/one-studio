"""Loopback-only browser interface. No persistence, remote calls or uploads to Studio."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import json
import secrets
from .inspector import inspect_package,compare
from .bridge import MAX_PACKAGE_BYTES

def serve(port=8097):
    token=secrets.token_urlsafe(32)
    html=Path(__file__).with_name("inspector.html").read_text(encoding="utf-8").replace("__LOCAL_TOKEN__",token)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def send(self,body,content_type,status=200):
            self.send_response(status); self.send_header("Content-Type",content_type)
            self.send_header("Cache-Control","no-store"); self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy","default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
        def result(self,obj,status=200):
            self.send(json.dumps(obj,ensure_ascii=False).encode(),"application/json",status)
        def allowed(self):
            return self.headers.get("Host") in (f"127.0.0.1:{port}",f"localhost:{port}")
        def do_GET(self):
            if self.path!="/" or not self.allowed(): self.result({"error":"Not found"},404); return
            self.send(html.encode(),"text/html; charset=utf-8")
        def do_POST(self):
            if not self.allowed() or self.headers.get("X-Inspector-Token")!=token:
                self.result({"error":"Forbidden"},403); return
            try:
                n=int(self.headers.get("Content-Length","0"))
                if n<=0 or n>MAX_PACKAGE_BYTES: raise ValueError("Invalid request size")
                body=self.rfile.read(n)
                if self.path=="/inspect": result=inspect_package(body)
                elif self.path=="/compare":
                    data=json.loads(body); result=compare(data["previous"],data["current"])
                else: self.result({"error":"Not found"},404); return
                self.result(result)
            except Exception as exc: self.result({"error":str(exc)},400)
    print(f"Local Product Inspector: http://127.0.0.1:{port}",flush=True)
    HTTPServer(("127.0.0.1",port),Handler).serve_forever()
