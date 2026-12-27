"""Copyable Python 3.11+ client. No SwarmTrail installation or M0 token needed."""

import argparse
import json
from ipaddress import IPv4Address, IPv4Network
import socket
import ssl
import sys
from pathlib import Path

HOST = "127.0.0.1"
LIMIT = 256 * 1024
RESPONSE_LIMIT = 8 * 1024 * 1024


_PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def private_ip(value: str) -> str:
    """Reject non-RFC1918 ranges, ambiguous IPv4 spellings and hostnames."""
    if type(value) is not str:
        raise ValueError("expected private IPv4 literal")
    ip = IPv4Address(value)
    if str(ip) != value or not any(ip in block for block in _PRIVATE):
        raise ValueError("expected private IPv4 literal")
    return value


def endpoint(port, enable_private, server_ip, server_cert):
    if type(port) is not int or not 1 <= port <= 65535 or type(enable_private) is not bool:
        raise ValueError("invalid endpoint")
    if enable_private:
        host = private_ip(server_ip)
        if not isinstance(server_cert, Path):
            raise ValueError("private access requires the trusted server leaf")
    else:
        if server_ip is not None:
            raise ValueError("private access requires explicit opt-in")
        host = HOST
    pin = None
    if server_cert is not None:
        pin = ssl.PEM_cert_to_DER_cert(server_cert.read_text(encoding="ascii"))
    return host, pin


class Rejected(Exception):
    """A gateway decision. Never retry an uncertain write automatically."""


class Client:
    """One synchronous, sequential session. Reconnect by creating a new Client."""

    def __init__(self, port: int, ca: Path, cert: Path, key: Path,
                 agent_id: str, device_id: str, *, enable_private: bool = False,
                 server_ip: str | None = None, server_cert: Path | None = None,
                 connected: socket.socket | None = None):
        host, pin = endpoint(port, enable_private, server_ip, server_cert)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.load_verify_locations(cafile=ca)
        context.load_cert_chain(cert, key, password=b"")
        with (connected if connected is not None else socket.socket(socket.AF_INET)) as raw:
            raw.settimeout(10)
            if connected is None:
                raw.connect((host, port))
            elif (raw.family != socket.AF_INET or raw.type != socket.SOCK_STREAM
                  or raw.getpeername() != (host, port)):
                raise Rejected("server_identity_mismatch")
            self.socket = context.wrap_socket(raw, server_hostname=host)
        # The IP SAN and chain have already been verified by OpenSSL.
        if pin is not None and self.socket.getpeercert(binary_form=True) != pin:
            self.socket.close()
            raise Rejected("server_identity_mismatch")
        self.reader = self.socket.makefile("rb")
        try:
            self.identity = self._exchange({"op": "hello", "agent_id": agent_id,
                                            "device_id": device_id})
            if (self.identity["agent_id"], self.identity["device_id"]) != (agent_id, device_id):
                raise Rejected("identity_mismatch")
            self.generation = self.identity["generation"]
            if type(self.generation) is not int or self.generation <= 0:
                raise Rejected("stale_generation")
        except BaseException:
            self.close()
            raise

    def _exchange(self, payload: dict) -> dict:
        line = json.dumps(payload, allow_nan=False).encode() + b"\n"
        if len(line) > LIMIT:
            raise Rejected("invalid_request")
        try:
            self.socket.sendall(line)
            raw = self.reader.readline(RESPONSE_LIMIT + 1)
            if len(raw) > RESPONSE_LIMIT or not raw.endswith(b"\n"):
                raise ConnectionError("missing receipt")
            response = json.loads(raw)
            if "error" in response:
                raise Rejected(response["error"])
            return response["result"]
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            self.close()
            # TLS 1.3 can report a rejected client certificate on first read.
            if payload["op"] == "hello":
                raise Rejected("tls_or_connection_failed") from None
            raise Rejected("submission_unknown_do_not_retry") from None

    def call(self, op: str, **fields) -> dict:
        if "generation" in fields:
            raise Rejected("invalid_request")
        return self._exchange({"op": op, "generation": self.generation, **fields})

    @property
    def is_loopback(self) -> bool:
        return self.socket.getpeername()[0] == HOST

    def send_mail(self, address: str, text: str, *, client_request_id: str, ttl=86400):
        """Use a caller-persisted random 128-bit hex ID. Never retry on a lost reply."""
        peer = self.call("resolve", address=address)
        grant = peer["grant"]
        if (not grant or not grant["active"] or grant["sender_id"] != self.identity["agent_id"]
                or grant["recipient_id"] != peer["agent_id"]):
            raise Rejected("forbidden")
        return self.call("mail_send", client_request_id=client_request_id, ttl=ttl,
                         recipient_id=peer["agent_id"], grant_id=grant["grant_id"], text=text)

    def close(self):
        self.reader.close()
        self.socket.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for flag in ("ca", "cert", "key"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--agent-id", required=True)
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--enable-private", action="store_true")
    parser.add_argument("--server-ip", action="append")
    parser.add_argument("--server-cert", type=Path)
    args = parser.parse_args()
    if args.server_ip is not None:
        if len(args.server_ip) != 1:
            parser.error("choose one server IP")
        args.server_ip = args.server_ip[0]
    try:
        with Client(**vars(args)) as session:
            print(json.dumps({"result": session.identity}), flush=True)
            for line in sys.stdin:
                try:
                    result = session.call(**json.loads(line))
                except Rejected as exc:
                    print(json.dumps({"error": str(exc)}), flush=True)
                    if str(exc) in ("submission_unknown_do_not_retry", "stale_generation",
                                    "unauthenticated", "expired"):
                        return 1
                except (ValueError, TypeError, RecursionError):
                    print('{"error":"invalid_request"}', flush=True)
                else:
                    print(json.dumps({"result": result}), flush=True)
    except Rejected as exc:
        print(json.dumps({"error": str(exc)}), flush=True)
        return 1
    except (OSError, ValueError, OverflowError):
        print('{"error":"tls_or_connection_failed"}', flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
