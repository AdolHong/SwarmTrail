"""Foreground commands for provisioned, isolated roles. No administrative path."""
from contextlib import ExitStack
import getpass
import os
from pathlib import Path
import re
import socket
import sys
import warnings

from .access.client import Rejected
from .assistant import trace
from .origin import Refused, _require, _strings
from .origin_runtime import OriginAgent, _decode, _id
from .review import display, poll, review

HELP = """usage: swarmtrail-m1 once | session | address | ask | view | trace | local
仅限已获准并由受信启动器连接的隔离角色。请勿在参数中提供资料。
once    本人单问。由受信启动器提供原批准连接和独占前台，安装后不能裸启
session 保留原两问验收流程
address 仅核对并确认获准目标
ask     新任务，保留本次连接等待并核对原会话
view    在获准的新连接上，选择自己的原任务号，只读查看
trace   助理按最终消息号核对获准的请求链
local   失联后在受信原配置内按本地号核对记录，不连接网关"""
NOTICE = {
    "confirmation_required": "请先在获准连接上核对并确认目标。",
    "target_changed": "目标已变更，请重新核对。",
    "not_authorized": "未获授权，请核对当前许可。",
    "unavailable": "目标暂时无法核实，请核对连接。",
    "binding_changed": "原绑定或授权范围已变化，请核对原任务。",
    "already_reserved": "此任务号已使用。请按原任务查看，不要重发。",
    "message": "仅确认留言送达，未核实执行。",
    "not_started": "助理已收到，未能继续委托，请核对原授权。",
    "refused": "当前操作未获准。请核对连接和权限。",
}


def notice(screen, code):
    if code in NOTICE:
        screen.write(NOTICE[code] + "\n")
        screen.flush()
    else:
        display(screen, "unknown")


def _failure_code(error):
    if isinstance(error, Rejected):
        return "refused" if str(error) in (
            "forbidden", "unauthenticated", "expired", "stale_generation") else "unknown"
    if isinstance(error, Refused):
        return str(error)
    code = getattr(error, "code", None)
    return code if isinstance(code, str) else "unknown"


def view(agent, local_id, screen, *, review_ready=None):
    """Consume a local check of the launcher's selection before any remote lookup."""
    client = agent.client
    owner = client._front.client if isinstance(client, _FrontStream) else client
    try:
        _require(agent.readonly and callable(review_ready) and not getattr(owner, "_review_used", False))
        row = agent._local_job(local_id)
        _id(row["root"], "r")
        _require(row["connection"] < client.generation and not row["recovered"])
        selected = dict(agent._identity(row), generation_at_submit=row["connection"])
        # Fail closed on a consumed, absent, stale or unverifiable selection.
        owner._review_used = True
        _require(review_ready(selected, client.generation) is True)
        if isinstance(client, _FrontStream):
            client._front._check()
    except Exception:
        screen.write(_NO_REVIEW + "\n")
        screen.flush()
        return "denied"
    state, body = review(agent, local_id)
    if state == "online":
        screen.write("此任务仍关联原连接，本次未核实。请等待授权方核对，不要重发或补签。\n")
        screen.flush()
    else:
        display(screen, state, body)
        if state in ("unknown", "uncertain", "changed", "binding", "denied"):
            screen.write("请保留原本地号，联系授权方只读核对写入与签收记录，不要重发或补签。\n")
            screen.flush()
    return state


def ask(agent, local_id, payload, screen, *, collect_prompt=None, show_original=None,
        before_submit=None, verify_pair=None):
    """One open native session for submission, bounded polling and confirmation."""
    if before_submit is None:
        result = agent.submit(local_id, payload)
    else:
        result = agent.submit(local_id, payload, before_submit=before_submit)
    if result["state"] == "not_started":
        display(screen, "not_started")
        return "not_started"
    root = result["request_id"]
    if show_original is not None:
        show_original(result)
    if collect_prompt is not None:
        # Remain on this exact connection. No result reads or polling while idle.
        if collect_prompt("已提交。输入 COLLECT 在原连接收取，其他输入结束 > ") != "COLLECT":
            display(screen, "unknown")
            return "unknown"
    state, _ = poll(agent, root)
    if state != "ready":
        notice(screen, state)
        return state
    report = agent.inspect(root, collect=True)
    if not report["history_match"] or report["delivery"] != "confirmed":
        display(screen, "unknown")
        return "unknown"
    row = agent._job(root)
    original = agent._original(row)
    turn = agent.host.read(original.session, row["turn"])
    _, content = agent._receipt(row, turn.content)
    if verify_pair is not None and set(content) == {"choice", "ref"}:
        # Use the same read-only proof as READ, before the one and only rendering.
        _require(verify_pair() == content, "unconfirmed")
        display(screen, "collected", content)
        return "rechecked"
    display(screen, "collected", content)
    if before_submit is not None and set(content) != {"choice", "ref"}:
        return "unchecked"
    return "collected"


def _line(read, prompt):
    value = read(prompt)
    _require(_strings(value) and value.isprintable() and len(value) <= 2048)
    return value


def _trace(client, message_id, screen):
    _id(message_id, "m")
    result = trace(client, message_id)
    messages, proofs = result["messages"], result["authorizations"]
    rows = result["requests"]
    _require(1 <= len(rows) <= 2 and len(messages) == len(proofs) == 2 * len(rows))
    _require(rows[0].get("parent_request_id") is None and any(
        m["message_id"] == message_id and m["kind"] == "reply"
        and m["request_id"] == rows[0]["request_id"] for m in messages))
    output = []
    for i, row in enumerate(rows, 1):
        if i == 2:
            _require(row["parent_request_id"] == rows[0]["request_id"])
        leg = [m for m in messages if m["request_id"] == row["request_id"]]
        _require([m["kind"] for m in leg] == ["request", "reply"])
        for m, basis in zip(leg, ("grant", "reply_to")):
            proof, = [a for a in proofs if a["message_id"] == m["message_id"]]
            _require(proof["request_id"] == row["request_id"] and proof["basis"] == basis
                     and proof["grant_id"] == row["grant_id"] and proof["audit_id"] == m["audit_id"])
        output.append(f"第 {i} 段已核实定向授权和关联答复。")
    screen.write("\n".join(output) + "\n")
    screen.flush()


def choose_trace(client, finals, read, screen):
    """B foreground. Supply the ordered final message IDs from this live assistant."""
    _require(client.identity["role"] == "b")
    ids = tuple(finals)
    _require(ids and len(set(ids)) == len(ids))
    for mid in ids:
        _id(mid, "m")
    chosen = _line(read, f"按本轮转交顺序选择最终消息（1 至 {len(ids)}） > ")
    _require(chosen.isascii() and chosen.isdecimal() and 1 <= int(chosen) <= len(ids))
    _trace(client, ids[int(chosen) - 1], screen)
    return 0


def _channel(fd):
    stream = socket.socket(fileno=fd)
    try:
        stream.set_inheritable(False)
        _require(stream.family == socket.AF_UNIX and stream.type == socket.SOCK_STREAM
                 and not stream.getsockname() and not stream.getpeername())
        return stream
    except BaseException:
        stream.close()
        raise


def _native():
    # Single-use, local to the origin. No inherited child descriptor or persistent settings.
    with _channel(4) as stream:
        stream.settimeout(3)
        with stream.makefile("rb") as reader:
            line = reader.readline(8193)
            _require(len(line) <= 8192 and line.endswith(b"\n") and not reader.read(1))
            return _decode(line)


def select_for_review(agent, local_id):
    """For the trusted handover channel only, never render this return value."""
    _require(agent.client.identity["role"] == "a")
    row = agent._local_job(local_id)
    _id(row["root"], "r")
    _require(row["connection"] == agent.client.generation and row["root_digest"]
             and not row["recovered"])
    agent._check_source(row)
    return row["root"]


def _recheck(agent, local_id, payload, screen, first):
    """Read only this open session's already confirmed pair. No transport call."""
    row = agent._local_job(local_id)
    identity = agent.client.identity
    _require(row["actor"] == identity["agent_id"] and row["device"] == identity["device_id"]
             and row["connection"] == agent.client.generation and not row["recovered"]
             and (row["peer"], row["grant_id"]) == (identity["recipient_id"], identity["grant_id"])
             and row["confirmed"] == 1 and row["outcome"] == "read")
    original = agent._original(row)
    _require(original == first and original.content == payload)
    snapshot = agent.host.snapshot(original.session)
    body = {key: snapshot[key] for key in ("choice", "ref")}
    _require(snapshot == {**payload, **body})
    _, content = agent._receipt(row, body)
    _require(content == body)
    if screen is None:
        return body
    screen.write("本人原线程核对一致，未新增写入或签收。\n"
                 + "本地号　" + local_id + "\n原问　" + payload["question"] + "\n")
    display(screen, "received", body)


def run(action, client, home, read, screen, native=None, *, handover=None, manual_collect=False,
        outcome=None, personal=False, foreground=None, review_ready=None):
    """Trusted foreground on one BusinessClient. No transport or owner secrets."""
    identity = client.identity
    _require(foreground is None or ((personal or action == "view") and identity["role"] == "a"
                                    and foreground.client is client))
    single = foreground is not None and foreground._mode == "once"
    allowed = {"trace": ("b",), "view": ("a",), "ask": ("a", "c"),
               "session": ("a", "c"), "address": ("a", "c")}
    _require(identity["role"] in allowed.get(action, ()))
    _require(handover is None or (identity["role"] == "a" and action in ("session", "ask")))
    _require(type(manual_collect) is bool and (not manual_collect or action in ("session", "ask")))
    _require(type(personal) is bool and (not personal or (action == "ask" and manual_collect
             and handover is None)))
    if action == "view" and (not callable(review_ready) or getattr(client, "_review_used", False)):
        screen.write(_NO_REVIEW + "\n")
        screen.flush()
        return 2
    if foreground is not None:
        client = _FrontStream(foreground)
    if action == "trace":
        _trace(client, _line(read, "最终消息号 > "), screen)
        return 0
    target = identity["target"]
    _require(_strings(target) and target.isprintable())
    if action == "session":
        run("address", client, home, read, screen)
        if read("输入 ASK 发起一条新任务，其他输入结束 > ") != "ASK":
            return 0
        return run("ask", client, home, read, screen, native, handover=handover,
                   manual_collect=manual_collect, outcome=outcome)
    if action == "address":
        from .address import check
        def confirm(verified):
            _require(verified == target)
            return read(f"已核对目标 {verified}，输入 YES 确认 > ") == "YES"
        _require(check(home, client, _line(read, "目标地址 > "), confirm=confirm) == target)
        screen.write("目标已核对。\n")
        screen.flush()
        return 0
    _require(action in ("ask", "view"))
    if single:
        from secrets import token_hex
        local_id = token_hex(12)
    else:
        local_id = _line(read, "原本地任务号 > " if foreground and action == "view" else "本地任务号 > ")
    readonly = action == "view"
    if not readonly:
        from .address import guard
        if foreground is not None:
            screen.write("输入后将先在原线程记录问题，ASK 才提交。中断时可能只留空线程或原问绑定，"
                         "不能据此判断已发送。请保留配置和已有号码，联系授权方核对，不要重发。\n")
            screen.flush()
        prompt = ("问题（[记录标识] 后一个半角空格，再写问题） > " if single else
                  "问题（[稳定标识] 后一个半角空格，问句含本次标记且无方括号） > ")
        question = _line(read, prompt if foreground else "问题 > ")
        if personal:
            scope = identity["scope"]
            _require(scope.isprintable())
            if foreground is not None:
                foreground.check_question(question)
        else:
            scope = _line(read, "范围 > ")
        payload = dict(question=question, scope=scope)
        if payload["scope"] != identity["scope"]:
            notice(screen, "not_authorized")
            return 2
        client = guard(home, client, target)
    from .codex_history import CodexHistory
    opts = native if native is not None else _native()
    _require(set(opts) == {"binary", "model_port", "model_token"})
    binary = Path(opts["binary"])
    _require(binary.is_absolute() and type(opts["model_port"]) is int
             and 1024 <= opts["model_port"] < 65536 and _strings(opts["model_token"]))
    private = home / "host"
    _require(not private.is_symlink() and private.is_dir()
             and private.stat().st_uid == os.getuid() and not private.stat().st_mode & 0o077)
    config = {k: identity[k] for k in ("agent_id", "device_id", "target")}
    checks = {"check_live": foreground._check} if foreground is not None else {}
    with CodexHistory(private, binary=binary, model_port=opts["model_port"],
                      model_token=opts["model_token"], read_only=readonly, **checks) as host:
        agent = OriginAgent(home, config, host=host, client=client, readonly=readonly, **checks)
        try:
            if readonly:
                if foreground is not None:
                    foreground._check()
                status = view(agent, local_id, screen, review_ready=review_ready)
            else:
                first = None

                def preview(turn):
                    nonlocal first
                    _require(turn.content == payload and host.snapshot(turn.session) == payload)
                    first = turn
                    lines = "本地号　" + local_id + "\n已核对原问　" + turn.content["question"] + "\n"
                    if foreground is not None:
                        screen.write("请保留本地号。中断时提交、执行和签收均须核对。" + _READ_ONLY + "\n")
                    _require(screen.write(lines) == len(lines))
                    screen.flush()
                    if read(f"目标 {target}，范围 {scope}，输入 ASK 确认 > ") != "ASK":
                        raise _Cancelled
                    _require(host.snapshot(turn.session) == payload, "wrong_input")
                    if foreground is not None:
                        foreground._check()
                        foreground._submitting = True
                    return True

                def show_original(result):
                    row = agent._local_job(local_id)
                    _require(row["root_digest"] and not row["recovered"] and not row["nonce"]
                             and row["connection"] == client.generation
                             and agent._identity(row) == {k:v for k,v in result.items() if k != "state"})
                    _require(first == agent._original(row) and first.content == payload
                             and host.snapshot(first.session) == payload)
                    if foreground is not None:
                        foreground.wait_return()

                def verify_pair():
                    foreground._check()
                    return _recheck(agent, local_id, payload, None, first)

                status = ask(agent, local_id, payload, screen, collect_prompt=read if manual_collect else None,
                             before_submit=preview if personal else None,
                             verify_pair=verify_pair if single else None,
                             show_original=show_original if personal else None)
            if personal and status == "collected":
                if read("输入 READ 核对本次原问与已签收答复，其他输入结束 > ") == "READ":
                    try:
                        _recheck(agent, local_id, payload, screen, first)
                        status = "rechecked"
                    except Exception:
                        screen.write("本次原线程复核未确认。" + _READ_ONLY + "\n")
                        screen.flush()
                        status = "unchecked"
            if outcome is not None:
                outcome(status)  # Local foreground only. Preserve the original CLI exit codes.
            if (handover is not None and not readonly and status in ("unknown", "collected")
                    and read("如需申请只读换接，请输入 VIEW，其他输入结束 > ") == "VIEW"):
                chosen = _line(read, "选择原本地任务号 > ")
                _require(chosen == local_id)
                handover(select_for_review(agent, chosen))
        finally:
            agent.db.close()  # Outer BusinessClient context owns the connection.
    return 0 if status in ("rechecked", "collected", "received", "view", "uncertain") else 2


LOCAL = {
    "record": "本地留有原问绑定和请求号记录。网关收件、执行、答复和签收均未确认。请保留本地号，联系授权方核对，不要重发。",
    "missing": "此配置下没有找到所选本地号。请核对原配置和号码，不要重发。",
    "uncertain": "本地证据不足，无法核实处理或签收。请保留原记录并联系授权方，不要重发。",
}


def _local_record(home, profile, key):
    # A stopped, exclusive private profile only. Read opaque metadata, never transcripts.
    import fcntl
    import sqlite3
    import stat
    from contextlib import closing
    from .codex_history import _alias, CodexHistory

    actor, device = profile["agent_id"], profile["device_id"]
    _require(profile["role"] == "a" and _strings(actor, device))
    def db(path):
        info = path.lstat()
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
                 and not info.st_mode & 0o077)
        for suffix in ("-wal", "-journal", "-shm"):
            _require(not os.path.lexists(str(path) + suffix))
        con = stack.enter_context(closing(sqlite3.connect(
            path.as_uri()+"?mode=ro&immutable=1", uri=True, timeout=0)))
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA trusted_schema=OFF")
        return con

    with ExitStack() as stack:
        host = home / "host" / "codex-history"
        for directory in (home, host.parent, host):
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            _require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700)
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        jobs = db(home / "origin.sqlite")
        rows = jobs.execute("""SELECT actor,device,session,event,input_digest,connection,
            root,root_digest,confirmed,nonce,turn,recovered FROM jobs
            WHERE actor=? AND device=? AND local_id=?""", (actor,device,key)).fetchall()
        if not rows:
            return "missing"
        row, = rows
        session = OriginAgent._session(row)
        _id(row["root"], "r")
        _require(row["connection"] > 0 and session.generation == 1 and not row["confirmed"]
                 and not row["nonce"] and not row["turn"] and not row["recovered"]
                 and re.fullmatch("[a-f0-9]{64}", row["root_digest"])
                 and re.fullmatch("[a-f0-9]{64}", row["input_digest"]))
        binding, = db(host / "bindings.db").execute("""SELECT session,tid,first,question_hash
            FROM bindings WHERE alias=? AND active=1 AND second IS NULL AND reply IS NULL""",
            (session.thread,)).fetchall()
        _require(binding["session"] == row["session"] and binding["question_hash"] == row["input_digest"]
                 and session.thread == _alias(actor,device,session.instance,binding["tid"],binding["first"])
                 and row["event"] == CodexHistory._event(binding, "first"))
        return "record"


def local_status(home, profile, read, screen):
    """Only the trusted launcher supplies the original role's local profile."""
    key = _line(read, "仅查本机记录，请输入原本地任务号 > ")
    try:
        state = _local_record(home, profile, key)
    except Exception:
        state = "uncertain"
    screen.write("所选本地号　" + key + "\n" + LOCAL[state] + "\n")
    screen.flush()
    return state


class _Cancelled(Refused):
    pass


_READ_ONLY = ("仅在原连接已换接且另获本笔新连接的只读批准后，才可按原本地号用 view 只读核对。"
              "失联未换接或无新许可请联系授权方，不要重发或补签。"
              "本机记录只能核对绑定，不能证明收件、执行或签收。")
_NO_REVIEW = ("无法核实本笔新查阅许可或原请求号，未发起查询。请保留原本地号和配置，"
              "联系授权方核对，不要重发或补签。本机记录只能核对绑定，不能证明收件、执行或签收。")
_NEXT = {
    "message": "请联系授权方核对是否已获执行许可。留言送达不代表已执行。",
    "not_started": "请联系授权方核对提交和委托权限。",
    "refused": "请联系授权方核对本次连接和授权范围。",
    "unchecked": "未取得完整结论和出处，请联系授权方核对范围与处理记录。",
}


class _FrontStream:
    """Only forward existing business operations while this foreground is still live."""
    def __init__(self, front):
        self._front = front
        self.identity = front.client.identity.copy()
        self.generation = front.client.generation

    def call(self, op, **fields):
        front = self._front
        allowed = (("resolve", "review_record") if front._mode == "view" else
                   ("resolve", "submit", "result", "history", "confirm"))
        _require(op in allowed)
        front._check()
        value = front.client.call(op, **fields)
        front._check()
        return value

    def close(self):
        self._front.client.close()


class PersonalSession:
    """One launcher's single-use foreground. No endpoint creation or stdin fallback.

    The trusted launcher owns the client, exclusive non-echoing terminal and
    deadlines. The two synchronization callbacks receive only the round ordinal.
    """
    def __init__(self, client, terminal, live, returned, completed):
        self.client, self._terminal = client, terminal
        self._live, self._returned, self._completed = live, returned, completed
        self._identity = client.identity.copy()
        self._index = 0
        self._mode = None
        self._submitting = False
        self._key = None

    def _check(self):
        # A failed probe must stay terminal even if an outer handler tries to render.
        try:
            _require(self._index in (1, 2) and self._live() is True
                     and self._terminal.isatty() is True and self._identity["role"] == "a"
                     and self._identity["online"] is True and self.client.identity == self._identity
                     and self.client.generation == self._identity["generation"], "binding_changed")
            # Ownership can end inside the terminal probe. Sample again on return.
            _require(self._live() is True, "binding_changed")
        except BaseException:
            self._index = -1
            raise

    def write(self, text):
        self._check()
        count = self._terminal.write(text)
        _require(type(count) is int and count == len(text))
        return count

    def flush(self):
        self._check()
        self._terminal.flush()
        self._check()

    def _read(self, prompt):
        self.write(prompt)
        self.flush()
        line = self._terminal.readline(2050)
        self._check()
        _require(type(line) is str and len(line) <= 2049 and line.endswith("\n")
                 and line[:-1].isprintable())
        return line[:-1]

    def check_question(self, question):
        _require(type(question) is str and question.isprintable() and len(question) <= 2048,
                 "bad_question")
        match = re.fullmatch(r"\[([A-Za-z0-9][A-Za-z0-9._-]{0,63})\] ([^\[\]]+)", question)
        _require(match and match[2] == match[2].strip()
                 and (self._index == 1 or match[1] == self._key), "bad_question")
        self._key = match[1]

    def wait_return(self):
        # Do not depend on being able to write to a lost terminal later.
        self._submitting = False
        self.write("已提交。请保留当前窗口，等待本笔转回。\n")
        self.flush()
        _require(self._returned(self._index) is True)
        self.write("已收到转回提示，请在原连接收取核验。\n")
        self.flush()

    def _once(self, home, native):
        from .address import check

        def confirm(verified):
            _require(verified == self._identity["target"] and verified.isprintable())
            return self._read(f"已核对目标 {verified}，输入 YES 确认 > ") == "YES"

        target = self._identity["target"]
        self._check()
        _require(check(home, _FrontStream(self), target, confirm=confirm) == target)
        states = []
        code = run("ask", self.client, home, self._read, self, native,
                   personal=True, manual_collect=True, foreground=self, outcome=states.append)
        if code != 0 or states != ["rechecked"]:
            state = states[0] if states else "unknown"
            self.write(_NEXT.get(state, "处理或签收未确认。") + _READ_ONLY + "\n")
            self.flush()
            return 2
        self._check()
        _require(self._completed(1) is True)
        self._check()
        return 0

    def _operate(self, home, native, mode="session", review_ready=None):
        from .restricted import BusinessClient
        _require(self._index == 0 and isinstance(self.client, BusinessClient)
                 and callable(self._live) and (mode == "view" or
                     (callable(self._returned) and callable(self._completed))))
        self._index = 1
        self._mode = mode
        try:
            self._check()
            if sys.platform == "darwin":
                self.write("本机观察使用发起端 RPC 替身。\n")
            if mode == "once":
                return self._once(home, native)
            if mode == "view":
                return run("view", self.client, home, self._read, self, native, foreground=self,
                           review_ready=review_ready)
            _require(run("address", self.client, home, self._read, self) == 0)
            for index in (1, 2):
                self._index = index
                self.write(f"第 {index} 问。请使用新的本地号和同一记录标识。\n")
                states = []
                code = run("ask", self.client, home, self._read, self, native,
                           personal=True, manual_collect=True, foreground=self,
                           outcome=states.append)
                if code != 0 or states != ["rechecked"]:
                    self.write("本轮停止。" + _READ_ONLY + "\n")
                    self.flush()
                    return 2
                if index == 1:
                    self.write("首问已复核，正在等待独立更新。\n")
                    self.flush()
                self._check()
                _require(self._completed(index) is True)
                self._check()
            self.write("两次原线程复核完成。\n")
            self.flush()
            return 0
        except _Cancelled:
            self.write("已取消，未提交。该本地号已保留。\n")
            self.flush()
            return 2
        except (Exception, KeyboardInterrupt) as error:
            code = _failure_code(error)
            if code == "bad_question":
                self.write("请核对记录标识和问句格式。本轮未提交此问。\n")
                self.flush()
            elif self._submitting:
                self.write("提交状态未确认。没有可核的原请求号时，view 无法找回映射。"
                           "请保留原本地号和配置，联系授权方只读核对，不要重发或补签。\n")
                self.flush()
            else:
                notice(self, code)
                if mode == "once":
                    self.write(_READ_ONLY + "\n")
                    self.flush()
            return 2
        finally:
            self._index = -1
            self._key = None


def main(argv=None, *, channel=None, native=None, handover=None, manual_collect=False,
         local_profile=None, foreground=None, review_ready=None):
    args = sys.argv[1:] if argv is None else argv
    if foreground is not None:
        try:
            _require(args in (["once"], ["session"], ["view"]) and type(foreground) is PersonalSession
                     and channel is handover is local_profile is None
                     and manual_collect is False and native is not None)
            home = Path.cwd()
            _require(home.stat().st_uid == os.getuid() and not home.stat().st_mode & 0o077)
            return foreground._operate(home, native, args[0], review_ready)
        except (Exception, KeyboardInterrupt):
            return 2  # No fallback screen or diagnostic carrying user input.
    if args in ([], ["-h"], ["--help"]):
        print(HELP)
        return 0
    if args == ["once"]:
        print("请从受信启动器打开本人单问，需已批准连接和独占前台。", file=sys.stderr)
        return 2
    if args == ["view"] and not callable(review_ready):
        print(_NO_REVIEW, file=sys.stderr)
        return 2
    if len(args) != 1 or args[0] not in ("session", "address", "ask", "view", "trace", "local"):
        return 2
    os.umask(0o077)
    try:
        from .restricted import BusinessClient
        with ExitStack() as stack:
            home = Path.cwd()
            _require(home.stat().st_uid == os.getuid() and not home.stat().st_mode & 0o077)
            if args == ["local"]:
                _require(channel is native is handover is None and not manual_collect
                         and local_profile is not None and local_profile["role"] == "a")
            else:
                _require(local_profile is None)
                stream = stack.enter_context(_channel(3) if channel is None else channel)
                stream.set_inheritable(False)
                client = stack.enter_context(BusinessClient(stream))
                _require(args != ["session"] or client.identity["role"] != "a")
            screen = stack.enter_context(open("/dev/tty", "w", encoding="utf-8"))
            _require(screen.isatty())
            stack.enter_context(warnings.catch_warnings())
            warnings.simplefilter("error", getpass.GetPassWarning)
            def read(prompt):
                return getpass.getpass(prompt, stream=screen)
            try:
                if args == ["local"]:
                    return 0 if local_status(home, local_profile, read, screen) == "record" else 2
                return run(args[0], client, home, read, screen, native,
                           handover=handover, manual_collect=manual_collect, review_ready=review_ready)
            except (Exception, KeyboardInterrupt) as error:
                notice(screen, _failure_code(error))
                return 2
    except (Exception, KeyboardInterrupt):
        print("受控入口未就绪。请核对本角色的启动条件。", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
