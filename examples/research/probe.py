"""Interactive test client for a private gateway. No access tokens on disk or in arguments."""
import argparse
import base64
import hashlib
import http.client
import json
from pathlib import Path
import re
import secrets
import ssl
from urllib.parse import parse_qs, urlencode, urlsplit

CLIENT = "swarmtrail-console"


class Probe:
    def __init__(self, issuer, ca, port):
        origin = urlsplit(issuer)
        if origin.scheme != "https" or not origin.hostname:
            raise ValueError("expected HTTPS")
        self.issuer, self.port = issuer, port
        self.host = origin.hostname
        self.context = ssl.create_default_context(cafile=ca)
        self.token = None

    def exchange(self, path, data=None, *, form=False, headers=None):
        # Preserve issuer, Host, SNI and certificate checks across a local SSH forward.
        conn = http.client.HTTPConnection("127.0.0.1" if self.port else self.host, self.port or 443, timeout=10)
        try:
            conn.connect()
            conn.auto_open = False
            conn.sock = self.context.wrap_socket(conn.sock, server_hostname=self.host)
            fields = {"Host": urlsplit(self.issuer).netloc, **(headers or {})}
            body = None
            if data is not None:
                fields["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
                body = urlencode(data) if form else json.dumps(data)
            conn.request("GET" if body is None else "POST", path, body, fields)
            res = conn.getresponse()
            return res.status, res.headers, res.read(65536)
        finally:
            conn.close()

    def pair(self, approve, scope="research.read research.submit"):
        def get(path, status, *args, **kwargs):
            got, headers, body = self.exchange(path, *args, **kwargs)
            if got != status:
                raise ValueError(f"HTTP {got}")
            return headers, body

        resource = self.issuer + "/mcp"
        if json.loads(get("/.well-known/oauth-protected-resource/mcp", 200)[1])["resource"] != resource:
            raise ValueError("resource mismatch")
        if json.loads(get("/.well-known/oauth-authorization-server", 200)[1])["issuer"] != self.issuer:
            raise ValueError("issuer mismatch")
        callback = self.issuer + "/console-return"
        verifier, state = secrets.token_urlsafe(32), secrets.token_urlsafe(20)
        proof = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        common = dict(client_id=CLIENT, resource=resource, redirect_uri=callback)
        query = urlencode(dict(common, state=state, scope=scope, response_type="code",
                               code_challenge_method="S256", code_challenge=proof))
        headers, page = get("/authorize?"+query, 200)
        pair = re.search(r"<strong>([0-9a-f]{12})</strong>", page.decode())[1]
        approve(pair)
        response, _ = get("/authorize", 303, {"pair": pair}, form=True, headers={
            "Origin": self.issuer, "Cookie": headers["Set-Cookie"].split(";")[0]})
        dest, params = response["Location"].split("?", 1)
        values = parse_qs(params)
        if dest != callback or values["iss"] != [self.issuer] or values["state"] != [state]:
            raise ValueError("bad redirect")
        grant = dict(common, grant_type="authorization_code", code=values["code"][0], code_verifier=verifier)
        self.token = json.loads(get("/token", 200, grant, form=True)[1])["access_token"]
        get("/token", 400, grant, form=True)

    def rpc(self, method, **params):
        headers = {"Accept": "application/json, text/event-stream"}
        if self.token:
            headers["Authorization"] = "Bearer "+self.token
        status, _, body = self.exchange("/mcp", dict(jsonrpc="2.0", id=1, method=method, params=params),
                                        headers=headers)
        if status != 200:
            raise ValueError(f"HTTP {status}")
        return json.loads(body)["result"]

    def lookup(self, key):
        return self.rpc("tools/call", name="research_status", arguments={"submission_id": key})["structuredContent"]

    def ask(self, key, question, parent=None):
        args = dict(submission_id=key, question=question)
        if parent:
            args["parent_id"] = parent
        return self.rpc("tools/call", name="ask_research", arguments=args)["structuredContent"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ca", type=Path)
    p.add_argument("--endpoint-file", type=Path)
    p.add_argument("--port", type=int, default=8743)
    p.add_argument("--read-only", action="store_true")
    args = p.parse_args()
    if args.endpoint_file:
        client = Probe(args.endpoint_file.read_text().strip().removesuffix("/mcp"), None, None)
    else:
        client = Probe("https://127.0.0.1:8743", args.ca, args.port)
    client.pair(lambda code: input(f"在管理端核准编号 {code} 后按回车。"),
                "research.read" if args.read_only else "research.read research.submit")
    print([t["name"] for t in client.rpc("tools/list")["tools"]])
    print("输入问题，或用 ?提交号 查询，+原号 空格 问题 追问。空行退出。")
    while line := input("> ").strip():
        try:
            if line.startswith("?"):
                print(json.dumps(client.lookup(line[1:]), ensure_ascii=False))
                continue
            if args.read_only:
                continue
            parent = None
            if line.startswith("+"):
                parent, line = line[1:].split(" ", 1)
            key = secrets.token_hex(16)
            print("提交号", key, flush=True)
            result = client.ask(key, line, parent)
            print(json.dumps(result, ensure_ascii=False))
        except (OSError, ValueError, http.client.HTTPException):
            print("状态未知。检查权限和连接，先查原号。")


if __name__ == "__main__":
    main()
