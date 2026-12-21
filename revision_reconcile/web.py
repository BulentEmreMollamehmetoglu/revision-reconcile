"""Loopback JSON API. X-Demo-Actor simulates identity; never deploy as real auth."""
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse,unquote
import json
import sqlite3
from .ledger import Forbidden,Conflict,NotFound

def strict_object(pairs):
    obj={}
    for key,value in pairs:
        if key in obj:raise ValueError("duplicate JSON key")
        obj[key]=value
    return obj
def invalid_constant(_):raise ValueError("nonfinite JSON")

def make_server(ledger,port=8766):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):pass  # no query or request body logging
        def send_payload(self,status,body,content_type="application/json"):
            data=json.dumps(body,ensure_ascii=True).encode() if content_type=="application/json" else body
            self.send_response(status)
            self.send_header("Content-Type",content_type+"; charset=utf-8")
            self.send_header("Content-Length",str(len(data)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy","default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)
        def actor(self):
            values=self.headers.get_all("X-Demo-Actor") or []
            if len(values)!=1 or not values[0]:raise Forbidden("document unavailable or permission denied")
            return values[0]
        def route(self):
            uri=urlparse(self.path)
            if uri.query:raise ValueError("query is not supported")
            parts=uri.path.split("/")
            if len(parts) not in (4,5,6) or parts[:3]!=["","v1","documents"]:
                raise NotFound("route unavailable")
            if len(parts)==6:
                if parts[4]!="revisions" or not parts[5].isdigit():raise NotFound("route unavailable")
                return unquote(parts[3]),"revisions",int(parts[5])
            return unquote(parts[3]),parts[4] if len(parts)==5 else "",None
        def payload(self):
            content_types=self.headers.get_all("Content-Type") or []
            lengths=self.headers.get_all("Content-Length") or []
            if len(content_types)!=1 or content_types[0].split(";")[0].strip().lower()!="application/json":
                raise ValueError("JSON content type required")
            if len(lengths)!=1 or not lengths[0].isdigit():raise ValueError("content length required")
            length=int(lengths[0])
            if not 1<=length<=100000:raise ValueError("invalid body length")
            obj=json.loads(self.rfile.read(length).decode("utf-8"),object_pairs_hook=strict_object,parse_constant=invalid_constant)
            if not isinstance(obj,dict):raise ValueError("expected object")
            return obj
        def fields(self,obj,required,optional=()):
            if not set(required)<=set(obj) or set(obj)-set(required)-set(optional):raise ValueError("missing or unexpected fields")
        def error(self,error):
            # All message text comes from controlled exception strings; invalid payloads
            # use a generic response to avoid reflecting request content.
            if isinstance(error,Forbidden):return self.send_payload(403,{"error":"document unavailable or permission denied"})
            if isinstance(error,Conflict):return self.send_payload(409,{"error":str(error)})
            if isinstance(error,NotFound):return self.send_payload(404,{"error":str(error)})
            if isinstance(error,(ValueError,TypeError,UnicodeError,RecursionError)):return self.send_payload(400,{"error":"invalid request"})
            if isinstance(error,sqlite3.OperationalError):return self.send_payload(503,{"error":"database temporarily unavailable; retry same operation ID"})
            return self.send_payload(500,{"error":"internal error"})
        def do_GET(self):
            try:
                if self.path=="/":return self.send_payload(200,Path(__file__).with_name("index.html").read_bytes(),"text/html")
                if self.path=="/health":return self.send_payload(200,{"status":"ok"})
                doc,operation,version=self.route();actor=self.actor()
                if operation=="revisions" and version is not None:
                    return self.send_payload(200,ledger.revision(doc,actor,version))
                handlers={"":ledger.show,"history":ledger.history,"reviews":ledger.reviews,"audit":ledger.audit}
                if operation not in handlers:raise NotFound("route unavailable")
                return self.send_payload(200,handlers[operation](doc,actor))
            except Exception as error:self.error(error)
        def do_POST(self):
            try:
                doc,operation,version=self.route();actor=self.actor();obj=self.payload()
                if operation=="sync":
                    self.fields(obj,("op","base","set"),("unset",))
                    result=ledger.sync(doc,actor,obj["op"],obj["base"],obj["set"],obj.get("unset",[]))
                elif operation=="review":
                    self.fields(obj,("op","review_id","decision","expected_head"),("choices",))
                    result=ledger.review(doc,actor,obj["op"],obj["review_id"],obj["decision"],obj.get("choices"),obj["expected_head"])
                elif operation=="access":
                    self.fields(obj,("expected_epoch","acl"))
                    result=ledger.access(doc,actor,obj["expected_epoch"],obj["acl"])
                else:raise NotFound("route unavailable")
                return self.send_payload(200,result)
            except Exception as error:self.error(error)
    return ThreadingHTTPServer(("127.0.0.1",port),Handler)
