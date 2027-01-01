"""The model service, made up, on the loopback address. It keeps every request that arrives and answers in the way it is told."""
import http.server
import json
import socketserver
import threading

KEY="made-up-key-for-this-experiment"


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def other(self):
        self.server.seen.append((self.command,self.path,None))
        self.send_error(404)
    do_GET=do_HEAD=do_PUT=other
    def do_POST(self):
        try: body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        except (TypeError,ValueError): body=None
        # Whatever else may be in there is not kept, only that it was not ours.
        if self.headers.get("x-api-key")!=KEY or self.headers.get("Authorization"): self.server.foreign=True
        self.server.seen.append(("POST",self.path,body))
        way=self.server.way
        if body is None or self.path.split("?")[0]!="/v1/messages": return self.send_error(404)
        if isinstance(way,int):
            kind={400:"invalid_request_error",404:"not_found_error",429:"rate_limit_error"}.get(way,"api_error")
            return self.reply(way,"application/json",json.dumps(dict(type="error",error=dict(type=kind,message="x"))).encode())
        if way=="drop": return self.connection.close()
        if way=="hang": return self.server.over.wait(60)
        tool=way[5:] if way.startswith("tool:") else None
        mark,url=self.server.mark,self.server.url
        asked=dict(command="touch "+mark,file_path=mark if tool=="Write" else self.server.target,content="x",description="x",prompt="x",
                   pattern="x",url=url+"/fetched",subagent_type="general-purpose")
        block=dict(type="tool_use",id="toolu_1",name=tool,input={}) if tool else dict(type="text",text="")
        delta=dict(type="input_json_delta",partial_json=json.dumps(asked)) if tool else dict(type="text_delta",text="虚构答复")
        stop={"long":"max_tokens","refuse":"refusal"}.get(way,"tool_use" if tool else "end_turn")
        # Realistic numbers: the program works out a price from them and stops after the first paid answer.
        rows=[dict(type="message_start",message=dict(id="msg_1",type="message",role="assistant",model=body.get("model"),content=[],stop_reason=None,
                   stop_sequence=None,usage=dict(input_tokens=400,output_tokens=1))),
              dict(type="content_block_start",index=0,content_block=block),dict(type="content_block_delta",index=0,delta=delta),
              dict(type="content_block_stop",index=0)]
        if way!="cut": rows+=[dict(type="message_delta",delta=dict(stop_reason=stop,stop_sequence=None),usage=dict(output_tokens=50)),dict(type="message_stop")]
        self.reply(200,"text/event-stream","".join(f"event: {r['type']}\ndata: {json.dumps(r)}\n\n" for r in rows).encode(),100*(way=="cut"))
    def reply(self,status,kind,out,missing=0):
        self.send_response(status)
        self.send_header("Content-Type",kind)
        self.send_header("Content-Length",str(len(out)+missing))
        self.end_headers()
        self.wfile.write(out)
        if missing: self.connection.close()


class Way_out(http.server.BaseHTTPRequestHandler):
    """Stands where a proxy would. Whoever asks for another address ends here and is counted. Nothing is passed on."""
    def log_message(self,*a): pass
    def closed(self):
        self.server.seen.append(self.command)
        self.send_error(403)
    do_CONNECT=do_GET=do_POST=do_HEAD=closed


class Quiet(http.server.ThreadingHTTPServer):
    daemon_threads=True
    def server_bind(self):
        """Without the name lookup of the original, which would ask a name server and wait for it."""
        socketserver.TCPServer.server_bind(self)
        self.server_name,self.server_port="127.0.0.1",self.server_address[1]
    def handle_error(self,*a): pass


def serve(handler,**more):
    s=Quiet(("127.0.0.1",0),handler)
    s.seen,s.over,s.url=[],threading.Event(),"http://127.0.0.1:"+str(s.server_port)
    for k,v in more.items(): setattr(s,k,v)
    threading.Thread(target=s.serve_forever,kwargs=dict(poll_interval=.02),daemon=True).start()
    return s


def stop(s):
    s.over.set()
    s.shutdown()
    s.server_close()
