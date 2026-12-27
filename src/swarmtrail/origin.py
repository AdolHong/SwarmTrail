"""Initiator-only adapter. All ports are trusted local dependencies, never wire APIs."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from dataclasses import asdict, dataclass, replace
from secrets import token_hex
from typing import Protocol


class Refused(ValueError):
    """A fixed diagnostic, safe to return without peer or prompt contents."""

    def __str__(self):
        code = super().__str__()
        return code if code in {
            "invalid", "bad_question", "bad_manifest", "duplicate_key", "duplicate_id",
            "bad_answer", "unexpected_body", "missing_identity", "missing_binding",
            "delegation_denied", "expired", "binding_changed", "wake_denied",
            "origin_changed", "bad_input", "wrong_target", "wrong_input", "already_reserved",
            "invalid_chain", "not_visible", "wrong_reply", "unconfirmed",
        } else "unavailable"


def _require(condition, code="invalid"):
    if not condition:
        raise Refused(code)


def _strings(*values):
    return all(type(v) is str and v.strip() and not _surrogate(v) for v in values)


def _surrogate(value):
    return any(0xD800 <= ord(c) <= 0xDFFF for c in value)


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class Question:
    id: str
    target: str
    question: str
    scope: str

    def payload(self):
        _require(_strings(self.id, self.target, self.question, self.scope), "bad_question")
        return {"question": self.question, "scope": self.scope}


def questions(raw: bytes) -> list[Question]:
    """Parse the local manifest only. Reject duplicate keys before conversion."""
    def unique(pairs):
        obj = dict(pairs)
        _require(len(obj) == len(pairs), "duplicate_key")
        return obj

    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise Refused("bad_manifest") from None
    _require(type(data) is list and data, "bad_manifest")
    result = []
    seen = set()
    for obj in data:
        _require(type(obj) is dict and set(obj) == {"id", "target", "question", "scope"},
                 "bad_question")
        item = Question(**obj)
        item.payload()
        _require(item.id not in seen, "duplicate_id")
        seen.add(item.id)
        result.append(item)
    return result


@dataclass(frozen=True)
class Session:
    actor: str
    device: str
    instance: str
    generation: int
    thread: str


@dataclass(frozen=True)
class Binding:
    session: Session
    auth: str          # Verified authentication record ID, never a token
    grant: str         # Immutable grant version
    target: str        # Authorized local alias
    peer: str          # Authenticated destination
    expires: int
    delegate: bool
    wake: bool


@dataclass(frozen=True)
class Chain:
    root: str
    child: str | None
    run: str | None
    root_event: str
    child_event: str | None


@dataclass(frozen=True)
class DelegationRefusal:
    """Trusted local dispatch result for an acknowledged root and a proven child refusal."""
    chain: Chain
    event: str
    binding: Binding
    audit: str


@dataclass(frozen=True)
class Reply:
    chain: Chain
    event: str
    parent_event: str
    sender: str
    recipient: str
    auth: str
    grant: str
    kind: str
    body: dict[str, str] | None = None


@dataclass(frozen=True)
class Turn:
    session: Session
    event: str
    role: str
    content: dict[str, str]
    complete: bool
    reply_event: str | None = None
    nonce: str | None = None


class Authority(Protocol):
    def resolve(self, event: str, payload: dict[str, str]) -> Binding | None:
        """Revalidate the original event, identity and exact authorized content."""
        ...


class Host(Protocol):
    def current(self, thread: str) -> Session | None: ...
    def read(self, session: Session, event: str) -> Turn | None: ...
    def submit(self, binding: Binding, reply_event: str, nonce: str,
               body: dict[str, str]) -> str:
        """Compare the binding at append time. Return the assistant event ID."""
        ...


class RootOnly(Protocol):
    def root(self, binding: Binding, event: str, payload: dict[str, str]) -> Chain:
        """Optional local registration only, without sending or creating a child."""
        ...


class Transport(Protocol):
    def dispatch(self, binding: Binding, event: str, payload: dict[str, str]) -> Chain | DelegationRefusal:
        """Atomically enforce delegation. Only payload crosses to the peer."""
        ...

    def history(self, chain: Chain) -> Reply | None:
        """Read authenticated evidence for exactly this exchange. Never trust body metadata."""
        ...


def _session(s):
    return (type(s) is Session and _strings(s.actor, s.device, s.instance, s.thread)
            and type(s.generation) is int and s.generation > 0)


def _chain(chain, event, local_id, delegate):
    _require(type(chain) is Chain and _strings(chain.root, chain.root_event)
             and (chain.child is None) == (chain.child_event is None)
             and (chain.child is None or delegate)
             and (chain.run is None or chain.child is not None), "invalid_chain")
    ids = [v for v in asdict(chain).values() if v is not None]
    _require(_strings(*ids) and len(set(ids)) == len(ids)
             and local_id not in ids and event not in ids, "invalid_chain")
    return chain


# Project trusted outcomes to local copy. Never echo a diagnostic from a peer.
_REASONS = {
    "waiting": "等待可核验的答复。",
    "message": "仅确认留言送达，尚未确认执行结果。",
    "unknown": "无法确认执行结果。",
    "not_started": "请求未启动，无法提供结论。",
    "denied": "当前授权范围不足，无法核实。",
    "failed": "请求处理失败，未取得可核验的结果。",
    "read": "获准范围内的依据不足，无法核实。",
}


def _refusal(row):
    return (row["delivery"] == "stored" and row["outcome"] == "not_started"
            and row["notice"] is not None and row["reply"] is None)


def _answer(reply):
    return answer_body(reply.kind, reply.body)


def answer_body(kind, body):
    """Validate a scoped reply and replace remote diagnostics with local copy."""
    if kind in ("message", "unknown"):
        _require(body is None, "unexpected_body")
        return None
    _require(kind in ("read", "not_started", "denied", "failed") and type(body) is dict, "bad_answer")
    _require(set(body) == {"reason"} or (kind == "read" and set(body) == {"choice", "ref"}),
             "bad_answer")
    _require(_strings(*body.values()), "bad_answer")
    return {"reason": _REASONS[kind]} if "reason" in body else body.copy()


def _matches(turn, session, event, role, content, reply_event=None, nonce=None):
    return (type(turn) is Turn and _session(turn.session) and turn.session == session
            and turn.event == event and turn.role == role and turn.complete is True
            and turn.content == content and turn.reply_event == reply_event and turn.nonce == nonce)


class Origin:
    """Private pre-integration ledger. All evidence is explicitly simulation-only."""

    def __init__(self, path, actor: str, authority: Authority, host: Host, transport: Transport):
        _require(_strings(actor), "missing_identity")
        self.actor, self.authority, self.host, self.transport = actor, authority, host, transport
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("""CREATE TABLE IF NOT EXISTS requests(
            actor TEXT NOT NULL, event TEXT PRIMARY KEY, local_id TEXT, binding TEXT, payload TEXT,
            root TEXT UNIQUE, child TEXT UNIQUE, run TEXT UNIQUE,
            root_event TEXT UNIQUE, child_event TEXT UNIQUE, reply TEXT UNIQUE, peer_auth TEXT,
            outcome TEXT DEFAULT 'waiting', body TEXT, delivery TEXT DEFAULT 'dispatch_uncertain',
            notice TEXT UNIQUE, notice_auth TEXT, nonce TEXT UNIQUE, turn TEXT UNIQUE,
            history_digest TEXT)""")

    def close(self):
        self.db.close()

    def _authorized(self, event, payload):
        b = self.authority.resolve(event, payload.copy())
        _require(type(b) is Binding and _session(b.session) and b.session.actor == self.actor
                 and _strings(b.auth, b.grant, b.target, b.peer) and b.peer != self.actor
                 and type(b.expires) is int and type(b.wake) is bool, "missing_binding")
        _require(type(b.delegate) is bool, "delegation_denied")
        _require(b.expires > time.time(), "expired")
        return b

    def _live(self, event, payload, expected=None, *, wake=False):
        b = self._authorized(event, payload)
        _require(expected is None or b == expected or
                 (not b.wake and b == replace(expected, wake=False)), "binding_changed")
        _require(not wake or b.wake, "wake_denied")
        current = self.host.current(b.session.thread)
        _require(_session(current) and current == b.session, "origin_changed")
        return b

    def start(self, event: str, item: Question) -> str:
        """event comes from a trusted host, not the manifest. Return a runtime root ID."""
        _require(_strings(event) and type(item) is Question, "bad_input")
        payload = item.payload()
        b = self._live(event, payload)
        dispatch = self.transport.dispatch if b.delegate else getattr(self.transport, "root", None)
        _require(callable(dispatch), "delegation_denied")
        _require(b.target == item.target, "wrong_target")
        _require(_matches(self.host.read(b.session, event), b.session, event, "user", payload),
                 "wrong_input")
        _require(self._live(event, payload, b) == b, "binding_changed")
        saved = self.db.execute("""INSERT INTO requests(actor,event,local_id,binding,payload)
            VALUES(?,?,?,?,?) ON CONFLICT(event) DO NOTHING""",
                                (self.actor, event, item.id, _json(asdict(b)), _json(payload)))
        _require(saved.rowcount == 1, "already_reserved")
        result = dispatch(b, event, payload.copy())
        if type(result) is DelegationRefusal:
            chain = _chain(result.chain, event, item.id, b.delegate)
            _require(b.delegate and result.binding == b and result.event == event
                     and chain.child is None and _strings(result.audit)
                     and result.audit not in (chain.root, chain.root_event, event), "invalid_chain")
            self._live(event, payload, b)
            _require(_matches(self.host.read(b.session, event), b.session, event, "user", payload),
                     "wrong_input")
            # Persist only the authenticated prefix. No reply, return attempt or completion.
            updated = self.db.execute("""UPDATE requests SET root=?,root_event=?,notice=?,
                outcome='not_started',delivery='stored'
                WHERE actor=? AND event=? AND root IS NULL AND delivery='dispatch_uncertain'""",
                                      (chain.root, chain.root_event, result.audit, self.actor, event))
            _require(updated.rowcount == 1, "already_reserved")
            return chain.root
        chain = _chain(result, event, item.id, b.delegate)
        ids = tuple(asdict(chain).values())
        self.db.execute("""UPDATE requests SET root=?,child=?,run=?,root_event=?,child_event=?,
                        delivery='waiting' WHERE event=?""", (*ids, event))
        return chain.root

    def start_many(self, pairs):
        results = []
        for event, item in pairs:
            try:
                results.append({"root": self.start(event, item)})
            except Refused as error:
                results.append({"error": str(error)})
            except Exception:
                results.append({"error": "dispatch_uncertain"})
        return results

    def _row(self, key, column="root"):
        _require(type(column) is str and column in ("root", "event", "reply", "child", "turn",
                                                   "notice") and _strings(key), "not_visible")
        row = self.db.execute(f"SELECT * FROM requests WHERE actor=? AND {column}=?",
                              (self.actor, key)).fetchone()
        _require(row is not None, "not_visible")
        return row

    @staticmethod
    def _binding(row):
        b = json.loads(row["binding"])
        b["session"] = Session(**b["session"])
        return Binding(**b)

    def lookup(self, key, *, by="root"):
        row = self._row(key, by)
        b = self._binding(row)
        state = row["delivery"]
        if state == "waiting":
            try:
                self._live(row["event"], json.loads(row["payload"]), b)
            except Refused as error:
                state = str(error)
            except Exception:
                state = "unavailable"
        return {**{k: row[k] for k in ("event", "root", "child", "run", "root_event",
                                       "child_event", "reply", "peer_auth", "outcome",
                                       "notice", "notice_auth", "turn", "history_digest")},
                "delivery": state, "evidence_mode": "simulation",
                "session": asdict(b.session), "auth": b.auth, "grant": b.grant,
                "attempts": int(row["nonce"] is not None),
                "history_match": row["history_digest"] is not None,
                "body": json.loads(row["body"]) if row["body"] else None}

    def status(self, root):
        """Caller-scoped projection. Never return raw ledger data or another session."""
        try:
            row = self._row(root)
            b = self._binding(row)
            payload = json.loads(row["payload"])
            current = self._authorized(row["event"], payload)
            _require(current == b or (not current.wake and current == replace(b, wake=False)))
            refusal = _refusal(row)
            if refusal:
                _require(self.host.current(b.session.thread) == b.session and
                         _matches(self.host.read(b.session, row["event"]), b.session,
                                  row["event"], "user", payload))
        except Exception:
            raise Refused("not_visible") from None
        state = row["delivery"]
        if (state == "waiting" or refusal) and not current.wake:
            state = "wake_denied"
        reason = _REASONS[row["outcome"]]
        if refusal:
            reason = "助理已收到请求，但未能继续委托，任务未启动。"
        if row["outcome"] == "read" and "reason" not in json.loads(row["body"]):
            reason = "已取得有依据的答复。"
        return_reason = {
            "wake_denied": "没有原会话回传权限。",
            "origin_changed": "原会话不可用或已换代。",
            "history_unconfirmed": "无法核实请求历史，未回传。",
            "unconfirmed": "无法确认原会话历史。",
            "return_failed": "原会话回传失败。",
            "stored": "仅保留了请求记录。",
        }.get(state)
        if state not in ("waiting", "confirmed_by_stub") and not return_reason:
            return_reason = "无法确认原会话授权或状态。"
        return dict(outcome=row["outcome"], delivery=state, reason=reason,
                    return_reason=return_reason, evidence_mode="simulation")

    def collect(self, roots):
        """One result per key. Never surface callback messages or automatically resubmit."""
        results = []
        for root in roots:
            try:
                self._consume(root)
                results.append(self.lookup(root))
            except Refused as error:
                results.append({"error": str(error)})
            except Exception:
                results.append({"error": "unavailable"})
        return results

    def _consume(self, root):
        row = self._row(root)
        if row["reply"] is not None or _refusal(row):
            return
        b = self._binding(row)
        chain = Chain(*(row[k] for k in ("root", "child", "run", "root_event", "child_event")))
        try:
            reply = self.transport.history(chain)
            if reply is None:
                return
            body = self._validate(row, b, chain, reply)
        except Exception:
            self.db.execute("""UPDATE requests SET delivery='history_unconfirmed'
                            WHERE root=? AND reply IS NULL AND notice IS ?""",
                            (root, row["notice"]))
            raise
        self._record(row, b, chain, reply, body)

    @staticmethod
    def _validate(row, b, chain, reply):
        _require(type(reply) is Reply, "wrong_reply")
        actual = _chain(reply.chain, row["event"], row["local_id"], b.delegate)
        # Authenticated history may extend a prefix. Never replace recorded evidence.
        _require(all(old is None or old == getattr(actual, key)
                     for key, old in asdict(chain).items())
                 and _strings(reply.event, reply.auth, reply.parent_event)
                 and reply.event not in (*asdict(actual).values(), row["event"])
                 and (reply.event != row["notice"] or reply.kind == row["outcome"])
                 and reply.parent_event in (actual.root_event, actual.child_event)
                 and reply.grant == b.grant and reply.sender == b.peer
                 and reply.recipient == b.session.actor, "wrong_reply")
        body = _answer(reply)
        _require(reply.kind != "read" or actual.run is not None, "invalid_chain")
        _require(reply.kind not in ("message", "not_started", "denied")
                 or actual.run == chain.run, "invalid_chain")
        _require(reply.kind != "not_started" or actual.run is None, "invalid_chain")
        return body

    def _record(self, row, b, chain, reply, body):
        root = chain.root
        actual = reply.chain
        edges = (actual.child, actual.child_event, actual.run)
        if body is None:
            self.db.execute("""UPDATE requests SET child=?,child_event=?,run=?,
                             outcome=?,notice=?,notice_auth=?,delivery='waiting' WHERE root=? AND reply IS NULL
                             AND child IS ? AND run IS ? AND outcome!='message'""",
                            (*edges, reply.kind, reply.event, reply.auth, root, chain.child, chain.run))
            return
        # Claim once, even across processes. An interrupted submit remains unconfirmed.
        claimed = self.db.execute("""UPDATE requests SET child=?,child_event=?,run=?,
            reply=?,peer_auth=?,outcome=?,body=?,delivery='unconfirmed'
            WHERE root=? AND reply IS NULL AND child IS ? AND run IS ? AND notice IS NOT ?""",
                                  (*edges, reply.event, reply.auth, reply.kind, _json(body),
                                   root, chain.child, chain.run, reply.event))
        if not claimed.rowcount:
            return
        payload = json.loads(row["payload"])
        state, digest = "unconfirmed", None
        try:
            self._live(row["event"], payload, b, wake=True)
            original = self.host.read(b.session, row["event"])
            _require(_matches(original, b.session, row["event"], "user", payload), "unconfirmed")
            self._live(row["event"], payload, b, wake=True)
            nonce = token_hex(16)
            self.db.execute("UPDATE requests SET nonce=? WHERE root=?", (nonce, root))
            state = "return_failed"
            try:
                turn = self.host.submit(b, reply.event, nonce, body.copy())
                state = "unconfirmed"
            finally:
                self._live(row["event"], payload, b, wake=True)
            _require(_strings(turn) and turn not in (row["event"], reply.event), "unconfirmed")
            self.db.execute("UPDATE requests SET turn=? WHERE root=?", (turn, root))
            try:
                observed = self.host.read(b.session, turn)
            finally:
                self._live(row["event"], payload, b, wake=True)
            if _matches(observed, b.session, turn, "assistant", body, reply.event, nonce):
                digest = hashlib.sha256(_json(asdict(observed)).encode()).hexdigest()
                state = "confirmed_by_stub"
        except Refused as error:
            state = str(error)
        except Exception:
            # No exception text leaves the local port. Preserve the last known phase.
            pass
        self.db.execute("UPDATE requests SET delivery=?,history_digest=? WHERE root=?",
                        (state, digest, root))
