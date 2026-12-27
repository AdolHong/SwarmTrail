"""Two pre-registered public clients, local operator approval, short-lived opaque tokens."""
import base64
from hashlib import sha256
import re
import secrets
from urllib.parse import parse_qs, urlencode

from aiohttp import web

from .ledger import READ, NOTIFY, NOTE_READ, SCOPES, digest, expire, issue, now, require, revoke, transaction

REASON = web.RequestKey("reason", str)
CONSOLE = "swarmtrail-console"
CLIENT = "swarmtrail-chatgpt"
COOKIE = "__Host-research-"


def configure(db, uri):
    # Keep only a digest. An exact match is required again on every authorization.
    require(re.fullmatch(r"https://chatgpt\.com/connector/oauth/[A-Za-z0-9_-]{1,256}", uri)
            or uri == "https://chatgpt.com/connector_platform_oauth_redirect")
    if db.execute("SELECT 1 FROM grants WHERE actor='browser'").fetchone():
        revoke(db, "browser")
    db.execute("DELETE FROM pairings WHERE actor='browser'")
    db.execute("INSERT OR REPLACE INTO browser VALUES(1,?)", (digest(uri),))


def unique(fields):
    require(len(fields) == len(set(fields)))
    return dict(fields)


def _callback(redirect_uri, issuer, state, code):
    # Check the final serialized Location, after framework URL normalization.
    # Only a successful round trip can produce a 303 and a redeemable code.
    fields = dict(code=code, state=state, iss=issuer)
    response = web.HTTPSeeOther(redirect_uri+"?"+urlencode(fields))
    location = response.headers["Location"]
    base, _, query = location.partition("?")
    require(base == redirect_uri and "#" not in query)
    require(parse_qs(query, keep_blank_values=True, strict_parsing=True, errors="strict",
                     max_num_fields=3) == {k: [v] for k, v in fields.items()})
    return response


def register(app, home, issuer, *, events_enabled=False):
    supported = SCOPES + ([NOTIFY, NOTE_READ] if events_enabled else [])
    resource = issuer + "/mcp"
    # Restart invalidates open browser sessions and unredeemed codes.
    pending, codes = {}, {}

    async def protected(request):
        return web.json_response(dict(resource=resource, authorization_servers=[issuer],
                                      scopes_supported=supported, bearer_methods_supported=["header"]))

    async def metadata(request):
        return web.json_response(dict(
            issuer=issuer, authorization_endpoint=issuer+"/authorize", token_endpoint=issuer+"/token",
            response_types_supported=["code"],
            token_endpoint_auth_methods_supported=["none"], code_challenge_methods_supported=["S256"],
            grant_types_supported=["authorization_code"], authorization_response_iss_parameter_supported=True,
            scopes_supported=supported))

    def prune():
        for entries in (pending, codes):
            for key, value in list(entries.items()):
                if value["expires"] <= now():
                    del entries[key]
            require(len(entries) < 256)

    async def authorize(request):
        p = unique(request.query)
        request[REASON] = "client"
        require(p["client_id"] in (CLIENT, CONSOLE))
        actor = "browser" if p["client_id"] == CLIENT else "console"
        request[REASON] = "resource"
        require(p["resource"] == resource and p.get("iss", issuer) == issuer)
        request[REASON] = "authorization"
        require(p["response_type"] == "code"
                and p["code_challenge_method"] == "S256" and re.fullmatch("[a-zA-Z0-9_-]{43}", p["code_challenge"])
                and 0 < len(p["state"]) <= 1024)
        request[REASON] = "scope"
        scope = " ".join(sorted(set(p.get("scope", " ".join(SCOPES)).split())))
        require(READ in scope.split() and set(scope.split()) <= set(supported))
        require(NOTIFY not in scope.split() or actor == "browser")
        require(NOTE_READ not in scope.split() or NOTIFY in scope.split())
        prune()
        session, challenge = secrets.token_urlsafe(32), secrets.token_hex(6)
        with transaction(home) as db:
            expire(db)
            request[REASON] = "redirect"
            if actor == "browser":
                require(db.execute("SELECT 1 FROM browser WHERE redirect_hash=?",
                                   (digest(p["redirect_uri"]),)).fetchone())
            else:
                require(p["redirect_uri"] == issuer + "/console-return")
            db.execute("INSERT INTO pairings VALUES(?,?,?,NULL,?)", (challenge, scope, now()+300, actor))
        pending[session] = dict(challenge=challenge, expires=now()+300, pkce=p["code_challenge"],
                                scope=scope, state=p["state"], client_id=p["client_id"],
                                redirect_uri=p["redirect_uri"], resource=p["resource"], issuer=issuer)
        response = consent(pending[session])
        response.set_cookie(COOKIE+challenge, session, secure=True, httponly=True, samesite="Lax", max_age=300)
        return response

    def consent(entry, status=200):
        challenge, scope = entry["challenge"], entry["scope"]
        label = "ChatGPT" if entry["client_id"] == CLIENT else "本地终端"
        message = "尚未核准，请在本机核准下方编号后再次点击。" if status != 200 else ""
        extra = "允许订阅本人设备的来信提醒，仅包含设备名和留言号。" if NOTIFY in scope.split() else ""
        if NOTE_READ in scope.split():
            extra = "允许订阅设备来信提醒，并按留言号读取发给本人、仍获准的设备来信正文。"
        page = f"""<!doctype html><meta charset=utf-8><title>SwarmTrail</title>
        <h1>连接 {label} 与 AutoResearch</h1>
        <p>仅限已批准的实验记录。向 {label} 分享查询结果与出处。权限 {scope}</p><p>{extra}</p>
        <p>仅本人发起连接时，在可信管理终端核准本页编号 <strong>{challenge}</strong>（五分钟内有效）。</p>
        <p>{message}</p><form method=post action="/authorize">
        <input type=hidden name=pair value="{challenge}"><button>已核准，允许连接</button></form>"""
        # no-referrer can suppress the Origin of a browser's same-origin form POST.
        return web.Response(text=page, content_type="text/html", status=status,
                            headers={"Referrer-Policy": "origin"})

    async def confirm(request):
        request[REASON] = "origin"
        require(request.headers.getall("Origin", []) == [issuer])
        request[REASON] = "form"
        require(request.content_type == "application/x-www-form-urlencoded")
        form = unique(await request.post())
        challenge = form["pair"]
        require(re.fullmatch("[a-f0-9]{12}", challenge))
        request[REASON] = "cookie"
        session = request.cookies[COOKIE+challenge]
        request[REASON] = "session"
        p = pending[session]
        require(p["challenge"] == challenge and p["expires"] > now())
        request[REASON] = "approval"
        with transaction(home) as db:
            row = db.execute("""SELECT epoch FROM pairings JOIN grants USING(epoch)
                WHERE challenge=? AND pairings.expires>? AND grants.expires>?""",
                             (p["challenge"], now(), now())).fetchone()
            if not row:
                return consent(p, 403)
            db.execute("DELETE FROM pairings WHERE challenge=?", (p["challenge"],))
        del pending[session]
        code = secrets.token_urlsafe(32)
        request[REASON] = "callback"
        response = _callback(p["redirect_uri"], issuer, p["state"], code)
        codes[code] = dict(p, epoch=row["epoch"], expires=now()+60)
        response.del_cookie(COOKIE+challenge, secure=True)
        raise response

    async def token(request):
        require(request.content_type == "application/x-www-form-urlencoded")
        p = unique(await request.post())
        request[REASON] = "code"
        code = codes.pop(p["code"], None)
        require(code and code["expires"] > now() and p["grant_type"] == "authorization_code")
        for field in ("client_id", "redirect_uri", "resource"):
            request[REASON] = field
            require(p[field] == code[field])
        request[REASON] = "issuer"
        require(p.get("iss", issuer) == code["issuer"] == issuer)
        request[REASON] = "scope"
        require(set(p.get("scope", code["scope"]).split()) == set(code["scope"].split()))
        request[REASON] = "pkce"
        require(re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", p["code_verifier"]))
        proof = base64.urlsafe_b64encode(sha256(p["code_verifier"].encode()).digest()).decode().rstrip("=")
        require(secrets.compare_digest(proof, code["pkce"]))
        request[REASON] = "grant"
        with transaction(home) as db:
            return web.json_response(issue(db, code["epoch"], code["scope"], resource))

    for suffix in ("", "/mcp"):
        app.router.add_get("/.well-known/oauth-protected-resource"+suffix, protected)
    app.router.add_get("/.well-known/oauth-authorization-server", metadata)
    app.router.add_get("/authorize", authorize)
    app.router.add_post("/authorize", confirm)
    app.router.add_post("/token", token)
