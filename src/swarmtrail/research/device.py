"""Run on the approved host. Only an outgoing mTLS connection and local model socket."""
import argparse
import hashlib
import http.client
import json
from ipaddress import IPv4Address
import os
from pathlib import Path
import ssl
import time

from .proof import sign
from .researcher import answer


def direct(home, data):
    ip = str(IPv4Address((home/"gateway-ip").read_text().strip()))
    body = json.dumps(data, ensure_ascii=False).encode()
    key = (home/"device.key").read_bytes()
    if len(key) != 32:
        raise ValueError("invalid device")
    conn = http.client.HTTPSConnection(ip, 443, context=ssl.create_default_context(), timeout=10)
    try:
        conn.request("POST", "/research-device", body, {"Authorization": sign(key, "https://"+ip, body),
                                                        "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("gateway refused")
        return json.loads(response.read(32768))
    finally:
        conn.close()


def call(home, port, path, data):
    if port is None:
        return direct(home, dict(data, op=path[1:]))
    peer = home / "peer.pem"
    context = ssl.create_default_context(cafile=peer)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(home/"cert.pem", home/"key.pem")
    conn = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=10)
    try:
        conn.connect()
        if conn.sock.getpeercert(binary_form=True) != ssl.PEM_cert_to_DER_cert(peer.read_text()):
            raise ValueError("wrong server")
        conn.request("POST", path, json.dumps(data, ensure_ascii=False).encode(),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("gateway refused")
        return json.loads(response.read(32768))
    finally:
        conn.close()


def once(home, port):
    job = call(home, port, "/claim", {})
    if not job:
        return False
    try:
        result = answer(home, job)
    except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError, http.client.HTTPException):
        result = {"status": "unknown"}
    print(json.dumps(dict(time=int(time.time()), run=hashlib.sha256(job["run"].encode()).hexdigest()[:16],
                          tool=result.get("tool"), status=result["status"],
                          rows=len(result.get("evidence", [])))), flush=True)
    call(home, port, "/finish", dict(run=job["run"], result=result))
    return True


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, required=True)
    route = p.add_mutually_exclusive_group()
    route.add_argument("--port", type=int, default=8744)
    route.add_argument("--direct", action="store_true")
    p.add_argument("--once", action="store_true")
    args = p.parse_args()
    while True:
        try:
            busy = once(args.home, None if args.direct else args.port)
        except (OSError, ValueError, http.client.HTTPException):
            if args.once:
                raise SystemExit("unavailable") from None
            busy = False
        if args.once:
            break
        if not busy:
            time.sleep(3)


if __name__ == "__main__":
    main()
