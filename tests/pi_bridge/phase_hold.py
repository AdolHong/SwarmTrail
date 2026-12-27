"""Transport-only observation. No TLS references retained and no response fabrication."""
import os
from pathlib import Path
import socket
import ssl
import stat
import sys
import time
from swarmtrail.restricted import series
from roles import check,emit


def contact(stream,channel,offer,cfg,send_receipt):
    import resource
    counts=dict(load=0,handshake=0,hold=0)
    home=Path.cwd()
    info=(home/"key.pem").lstat()
    check(info.st_nlink==1 and stat.S_ISREG(info.st_mode))

    def alone(control):
        sockets=[]
        for n in range(min(4096,resource.getrlimit(resource.RLIMIT_NOFILE)[0])):
            try:
                f=os.fstat(n)
            except OSError:
                continue
            check((f.st_dev,f.st_ino)!=(info.st_dev,info.st_ino))
            if stat.S_ISSOCK(f.st_mode):
                sockets.append(n)
        check(sockets==[control.fileno()] and stream.fileno()==channel.fileno()==-1
              and not (home/"key.pem").exists())

    sends=[]
    decision=[]
    def receipt(item):
        check(counts==dict(load=1,handshake=1,hold=0))
        check(len(decision)==item["sent_before"]+2 and len(sends)==item["sent_after"]+1)
        return send_receipt(receipt=item,decided=decision[-1])

    with socket.socket(fileno=cfg["control"]) as control:
        def profile(frame,event,fn):
            if event=="call" and frame.f_code is ssl.SSLSocket.do_handshake.__code__:
                counts["handshake"]+=1
            if event=="call" and frame.f_code is ssl.SSLSocket.sendall.__code__:
                sends.append(time.monotonic())
            if event=="call" and frame.f_code is series._send.__code__:
                decision.append(time.monotonic())
            if event!="c_call":
                return
            name=getattr(fn,"__name__",None)
            if name=="load_cert_chain":
                counts["load"]+=1
            if (name=="sendall" and getattr(fn,"__self__",None) is control
                    and channel.fileno()==-1 and stream.fileno()==-1):
                alone(control)
                if not counts["hold"]:
                    counts["hold"]+=1
                    check(sends[-1]<decision[-1])
                    emit(start=time.monotonic(),held=True,only_control=True,tls_app_frames=len(sends)-1,**counts)
        sys.setprofile(profile)
        try:
            series.contact_transport(stream,channel,home=home,approval=offer,
                trace_port=cfg["reserved"],control=control,receipt=receipt)
        finally:
            sys.setprofile(None)
    check(counts==dict(load=1,handshake=1,hold=1) and control.fileno()==-1)
    emit(closed=True)
