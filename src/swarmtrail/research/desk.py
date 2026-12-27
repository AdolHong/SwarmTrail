"""A small, same-origin browser inbox for the research ledger."""
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
import html
import json
import re
import secrets
from urllib.parse import unquote_plus, urlencode

from aiohttp import web

from . import ledger as sql, peers
from .ledger import require

_ID = re.compile(sql.ID)
_NONCE = re.compile(r"[a-f0-9]{32}")


def _h(value):
    return html.escape(str(value), quote=True)


def _render_evidence(evidence, missing_metric=""):
    blocks = []
    for item in evidence:
        record = item["record"]
        blocks.append('<dl>')
        for label, value in (("实验", record["experiment"]), ("日期", record["date"]),
                             ("指标", ", ".join(f"{name} {value}" for name, value in record["metrics"].items())),
                             ("结论", record["conclusion"] or "无"),
                             ("建议", record["suggestion"] or "无"),
                             ("来源行", item["line"]), ("SHA-256", item["sha256"])):
            blocks.append(f'<dt>{label}</dt><dd>{_h(value)}</dd>')
        blocks.append('</dl>')
    if missing_metric:
        blocks.append(f'<p><strong>缺失指标：</strong>{_h(missing_metric)}</p>')
    return "".join(blocks) or '<p class="muted">没有匹配证据。</p>'


def _page(content):
    nonce = secrets.token_urlsafe(18)
    return web.Response(text=f'''<!doctype html><html lang="zh-Hans"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>SwarmTrail · 私人收件箱</title>
<style nonce="{nonce}">
:root{{--ink:#142b3a;--muted:#55707a;--teal:#087f78;--line:#d7e5e3;--paper:#f4f8f7;--card:#fff}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--paper);color:var(--ink);font:16px/1.6 system-ui,-apple-system,"PingFang SC",sans-serif}}
main{{max-width:820px;margin:0 auto;padding:32px 20px 64px}}header{{padding:24px 26px;background:#123647;color:white;border-radius:18px}}
h1{{font-size:clamp(1.55rem,5vw,2.2rem);margin:0}}header p{{color:#c6e3e0;margin:.45rem 0 0}}
section,.job{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:20px;margin-top:18px}}
h2{{font-size:1.2rem;margin:0 0 10px}}label{{display:block;font-weight:650;margin:12px 0 6px}}
textarea,input,select{{font:inherit;width:100%;border:1px solid #a9c4c1;border-radius:9px;padding:11px;color:var(--ink);background:#fff}}
textarea{{min-height:110px;resize:vertical}}button,.button{{display:inline-block;margin-top:12px;border:0;border-radius:9px;padding:10px 16px;background:var(--teal);color:white;font:inherit;font-weight:650;text-decoration:none;cursor:pointer}}
.muted{{color:var(--muted)}}.code{{font:700 1.6rem ui-monospace,monospace;letter-spacing:.12em;color:var(--teal)}}.status{{font-weight:700;color:var(--teal)}}
.job h3,p,code{{overflow-wrap:anywhere}}dl{{display:grid;grid-template-columns:minmax(100px,150px) 1fr;gap:5px 12px}}dt{{color:var(--muted)}}dd{{margin:0;overflow-wrap:anywhere}}.job h3{{margin:0}}.row{{border-top:1px solid var(--line);padding-top:10px;margin-top:10px}}
@media(max-width:520px){{main{{padding:16px 12px 40px}}header,section,.job{{padding:16px}}dl{{grid-template-columns:1fr;gap:0}}dd{{margin-bottom:8px}}}}
a{{color:#08645f;text-underline-offset:3px}}button:hover,.button:hover{{background:#056a64}}
:focus-visible{{outline:3px solid #ce791d;outline-offset:3px}}nav{{display:flex;gap:16px;flex-wrap:wrap;align-items:center;margin:16px 2px}}
nav a{{font-weight:650}}nav span{{font-size:.9rem;color:var(--muted);margin-left:auto}}.letter .muted{{font:13px/1.5 ui-monospace,monospace}}
.job h3{{font-size:1rem}}.job dd{{margin-left:0}}.job dl{{padding:12px 0}}.job dt{{font-size:.93rem}}
.letter{{padding:16px 0}}.letter p{{margin:.4rem 0}}.letter strong{{color:#096d67}}.letter button{{padding:7px 14px}}
@media(max-width:520px){{nav span{{margin-left:0}}nav{{gap:8px 18px}}main{{padding-top:8px}}}}
</style></head><body><main><header><h1>SwarmTrail · 私人收件箱</h1><p>仅限虚构实验 · unknownpc 本地模型</p></header>{content}</main></body></html>''',
                       content_type="text/html", headers={"Content-Security-Policy":
                       f"default-src 'none'; style-src 'nonce-{nonce}'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})


async def _form(request):
    require(not request.query and request.content_type == "application/x-www-form-urlencoded")
    raw = await request.read()
    text = raw.decode("utf-8", "strict")
    result = {}
    for pair in text.split("&") if text else []:
        require("=" in pair)
        key, value = pair.split("=", 1)
        key, value = unquote_plus(key, errors="strict"), unquote_plus(value, errors="strict")
        require(key not in result)
        result[key] = value
    return result


_COOKIE = "__Host-sw_session"
_STATUS = {"accepted": "已受理，等待处理", "searching": "正在查询", "completed": "已完成",
           "unknown": "结果未知", "no_result": "没有匹配结果", "refused": "已拒绝"}


def _set_cookie(response, value, ttl):
    response.set_cookie(_COOKIE, value, max_age=ttl, secure=True, httponly=True,
                        samesite="Strict", path="/")
    return response


def _pairing(challenge, status=200):
    page = _page(f"""<section><h2>批准浏览器配对</h2><p>配对后可提交虚构实验查询、查看本窗口的结果，并向已接入的本人设备收发测试留言。</p>
<p>仅供本人核对。请在 Mac 可信终端运行 <code>~/.local/share/swarmtrail/m21/research approve</code>，
输入下方编号。核准后再进入，编号 5 分钟内有效。</p>
<p class="code">{_h(challenge)}</p><form method="post" action="/desk">
<input type="hidden" name="action" value="enter"><button>进入收件箱</button></form></section>""")
    page.set_status(status)
    return page


def _expired(closed=False):
    page = _page('<section><h2>授权已失效</h2><a class="button" href="/desk">重新配对</a></section>')
    if closed:
        page = _page('<section><h2>试用窗口已关闭</h2><p>需要使用时，在本人 Mac 的可信终端运行 '
                     '<code>~/.local/share/swarmtrail/m21/research desk</code>，再返回此页。</p>'
                     '<a class="button" href="/desk">重新检查</a></section>')
    page.set_status(401)
    return _set_cookie(page, "", 0)


def _form_id():
    return f'<input type="hidden" name="submission_id" value="{secrets.token_hex(16)}">'


def _job(value, parent=None):
    rid, status = _h(value["submission_id"]), value["status"]
    out = [f'<article class="job"><h3>请求 {rid}</h3><p class="status">{_h(_STATUS[status])}</p>']
    if parent:
        out.append(f'<p>父请求：{_h(parent)}</p>')
    if status in ("completed", "no_result"):
        out.append(_render_evidence(value["evidence"], value["missing_metric"]))
    if status == "completed":
        out.append(f"""<div class="row"><form method="post" action="/desk">
<label for="follow-{rid}">追问</label><textarea id="follow-{rid}" name="question" maxlength="800" required></textarea>
{_form_id()}<input type="hidden" name="parent_id" value="{rid}"><button>提交追问</button></form></div>""")
    if status in ("accepted", "searching"):
        out.append(f'<a href="/desk?lookup={rid}">手动刷新此请求</a>')
    return "".join(out) + "</article>"


def _inbox(db, auth, lookup, before=None):
    parts = [f"""<section id="ask"><h2>向 AutoResearch 提问</h2>
<form method="post" action="/desk"><label for="question">问题</label>
<textarea id="question" name="question" maxlength="800" placeholder="查实验 LAB-042 的得分和下一步建议" required></textarea>
{_form_id()}<button>提交问题</button></form><p><a href="/desk">手动刷新</a></p>
<form method="post" action="/desk"><label for="lookup">按请求 ID 查询</label>
<input id="lookup" name="lookup_id" pattern="[A-Za-z0-9_\\-]{{12,64}}" required>
<button>查询状态</button></form></section>"""]
    if lookup:
        row = sql.request(db, auth, {"submission_id": lookup}, False)
        parent = db.execute("SELECT parent FROM jobs WHERE epoch=? AND id=?", (auth["epoch"], lookup)).fetchone()
        parts.append(_job(row, parent[0] if parent else None))
    for job in db.execute("""SELECT * FROM jobs WHERE epoch=? AND id<>?
                           ORDER BY created DESC,rowid DESC LIMIT 10""", (auth["epoch"], lookup or "")):
        parts.append(_job(dict(submission_id=job["id"], status=job["status"],
                               **json.loads(job["answer"] or "{}")), job["parent"]))
    panel = peers.panel(db, auth, before)
    expiry = datetime.fromtimestamp(auth["expires"], timezone(timedelta(hours=8)))
    link = '<a href="#messages">设备留言</a>' if panel else ""
    parts.insert(0, f'<nav><a href="#ask">实验查询</a>{link}'
                    f'<span>本次会话至北京时间 {expiry:%H:%M:%S}</span></nav>')
    parts.append(panel)
    return _page("".join(parts))


def register(app, home, issuer):
    peers.register(app, home)
    audience = issuer + "/desk"
    pending = OrderedDict()
    counts = {}

    async def route(request):
        if request.method == "HEAD":
            return web.Response(status=405, headers={"Allow": "GET, POST"})
        post = request.method == "POST"
        if post:
            require(request.headers.getall("Origin", []) == [issuer])
        form = await _form(request) if post else {}
        before = request.query.get("before")
        if request.query:
            require(len(request.query) == 1)
            if before is not None:
                require(re.fullmatch(r"[1-9][0-9]{0,18}", before) and int(before) < 2**63)
                before = int(before)
            else:
                require(_ID.fullmatch(request.query.get("lookup", "")))
        cookie = request.cookies.get(_COOKIE, "")
        key = sql.digest(cookie)
        stamp = sql.now()
        while pending and next(iter(pending.values()))[1] <= stamp:
            pending.popitem(last=False)
        with sql.transaction(home) as db:
            sql.expire(db)
            grant = db.execute("SELECT * FROM grants WHERE actor='browser' AND expires>?", (stamp,)).fetchone()
            if not grant or not set(sql.SCOPES) <= set(grant["scope"].split()):
                return _expired(closed=True)
            auth = sql.authenticate(db, cookie, audience) if cookie else None
            if auth:
                require(auth["epoch"] == grant["epoch"] and set(sql.SCOPES) <= set(auth["scope"].split()))
                if not post:
                    return _inbox(db, auth, request.query.get("lookup"), before)
                if form.get("action") == "note":
                    peers.send_from_web(db, auth, form)
                    return web.HTTPSeeOther(location="/desk#messages")
                if set(form) == {"lookup_id"}:
                    lookup = form["lookup_id"]
                    require(_ID.fullmatch(lookup))
                else:
                    require(_NONCE.fullmatch(form["submission_id"]))
                    form["question"] = form["question"].replace("\r\n", "\n").replace("\r", "\n")
                    lookup = sql.request(db, auth, form, True)["submission_id"]
                return web.HTTPSeeOther(location="/desk?" + urlencode({"lookup": lookup}))
            if key in pending:
                challenge, _, epoch = pending[key]
                row = db.execute("""SELECT * FROM pairings WHERE challenge=? AND actor='browser'
                                    AND expires>?""", (challenge, stamp)).fetchone()
                if epoch != grant["epoch"] or not row:
                    pending.pop(key)
                    return _expired()
                if not post:
                    return _pairing(challenge)
                require(form == {"action": "enter"})
                if not row["epoch"]:
                    return _pairing(challenge, 403)
                require(row["epoch"] == epoch)
                token = sql.issue(db, epoch, " ".join(sql.SCOPES), audience)
                db.execute("DELETE FROM pairings WHERE challenge=?", (challenge,))
                pending.pop(key)
                return _set_cookie(web.HTTPSeeOther(location="/desk"), token["access_token"], token["expires_in"])
            if cookie or post:
                return _expired()
            bucket = stamp // 60
            if bucket not in counts:
                counts.clear()
            counts[bucket] = counts.get(bucket, 0) + 1
            if counts[bucket] > 12 or len(pending) >= 128:
                raise web.HTTPTooManyRequests()
            challenge, session = secrets.token_hex(6), secrets.token_urlsafe(32)
            db.execute("""INSERT INTO pairings(challenge,requested,expires,actor)
                          VALUES(?,?,?,'browser')""", (challenge, " ".join(sql.SCOPES), stamp+300))
            pending[sql.digest(session)] = (challenge, stamp+300, grant["epoch"])
            return _set_cookie(_pairing(challenge), session, 300)

    app.router.add_get("/desk", route)
    app.router.add_post("/desk", route)
