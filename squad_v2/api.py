"""Local compatibility endpoints. The desktop is not served through HTTP."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import secrets
import threading

class API:
    def __init__(self,engine,port,token):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def respond(self,code,data):
                b=json.dumps(data,ensure_ascii=False).encode('utf-8');self.send_response(code)
                self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(b)))
                self.end_headers();self.wfile.write(b)
            def do_GET(self):
                if self.path not in ('/','/dglab/status'):return self.respond(404,{'error':'not_found'})
                self.respond(200,dict(service='SQUAD_DGLAB',mode='real_dglab',dglab_real=True,**engine.status()))
            def do_POST(self):
                if self.path!='/trigger':return self.respond(404,{'error':'not_found'})
                expected='Bearer '+token
                if not secrets.compare_digest(self.headers.get('Authorization',''),expected):return self.respond(401,{'success':False,'error':'unauthorized'})
                try:
                    size=int(self.headers.get('Content-Length','0'))
                    if not 0<size<=4096:raise ValueError('body_size')
                    body=json.loads(self.rfile.read(size));event=body['event']
                    if event not in ('bleeding','incap','death'):raise ValueError('unknown_event')
                    ok=engine.trigger(event);self.respond(200,{'success':ok,'event':event,'message':'已接受反馈请求（不代表设备执行）' if ok else '未运行、冷却中、挑战已触发或提交失败'})
                except (ValueError,KeyError,TypeError):self.respond(400,{'success':False,'error':'invalid_request'})
        self.server=ThreadingHTTPServer(('127.0.0.1',port),Handler);self.server.daemon_threads=True
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
    def close(self):self.server.shutdown();self.server.server_close();self.thread.join(2)
