"""Trusted, in-process foreground for one already provisioned assistant stream."""
from dataclasses import dataclass
from io import StringIO
import math
import time

from swarmtrail import assistant, m1
from swarmtrail.restricted import BusinessClient


class Stopped(Exception):
    """Terminal. The trusted caller must unwind its existing supervision scope."""


def require(ok):
    if not ok:
        raise Stopped()


@dataclass(frozen=True, repr=False, kw_only=True)
class MailTerminal:
    """Private projection of a committed supervisor decision, never user input."""
    agent_id: str
    device_id: str
    generation: int
    root: str
    child: str
    state: str
    root_ack: bool
    child_ack: bool
    started: bool
    replied: bool
    in_flight: bool
    checked_at: float
    expires_at: float


class Desk:
    def __init__(self, client, read, screen, observe, *, take_mail=None):
        require(isinstance(client, BusinessClient) and callable(read) and callable(observe))
        require(take_mail is None or callable(take_mail))
        self._take_mail = take_mail
        self._client, self._read, self._screen, self._observe = client, read, screen, observe
        self._identity = who = client.identity.copy()
        require(who["role"] == "b" and who["online"] is True and screen.isatty())
        require(all(type(who[k]) is str and who[k].strip() for k in (
            "agent_id", "device_id", "address", "recipient_id", "recipient_device_id",
            "target", "grant_id", "scope")) and who["agent_id"] != who["recipient_id"])
        self._available = True
        self._tasks = {}       # Request -> stable ordinal and routing metadata only
        self._used = set()
        self._pending = None   # Exactly one root and its delegated request
        self._finals = []      # In relay order, never supplied by the operator
        self._check()

    def _check(self):
        require(self._client.identity == self._identity and self._screen.isatty()
                and self._client.generation == self._identity["generation"])

    def _show(self, line):
        self._screen.write(line + "\n")
        self._screen.flush()

    def _action(self, action):
        require(self._available)
        self._available = False
        try:
            self._check()
            state = action()
            self._check()
        except (Exception, KeyboardInterrupt):
            try:
                if self._screen.isatty():
                    self._show("已停止。处理结果可能未确认，请勿重试。")
            except Exception:
                pass
            raise Stopped() from None
        self._available = True
        return state

    def step(self):
        """Refresh once, then handle at most one explicit inbox selection."""
        return self._action(self._step)

    def _step(self):
        who = self._identity
        rows = self._client.call("inbox")["messages"]
        self._check()
        options, seen = {}, set()
        for row in rows:
            rid, mid = row["request_id"], row["message_id"]
            require(row["recipient_id"] == who["agent_id"] and row["delivery"] == "accepted"
                    and row["sender_id"] != who["agent_id"] and rid not in self._used
                    and rid not in seen and mid not in seen and rid != mid)
            seen.update((rid, mid))
            if row["kind"] == "request":
                require(row["root_message_id"] == mid and row["parent_message_id"] is None)
                binding = (mid, row["sender_id"], row["grant_id"])
                number, original = self._tasks.setdefault(rid, (len(self._tasks) + 1, binding))
                require(binding == original)
                if self._pending is None:
                    options[str(number)] = row
            else:
                require(row["kind"] == "reply" and self._pending is not None
                        and rid == self._pending[1] and row["sender_id"] == who["recipient_id"]
                        and row["grant_id"] == who["grant_id"]
                        and row["parent_message_id"] == row["root_message_id"] != mid)
                options[str(self._tasks[self._pending[0]][0])] = row

        if not options:
            self._show("等待所选任务的回复，未转交。" if self._pending else "暂无可选收件。")
            return "waiting" if self._pending else "empty"
        verb = "转交" if self._pending else "委托"
        number = self._read(f"按首次收件编号选择一项{verb}（{'、'.join(options)}） > ")
        self._check()
        row = options[number]
        rid = row["request_id"]
        self._used.add(rid)
        reports = []
        assistant.process(self._client, row, lambda state, **data: reports.append((state, data)))
        (state, proof), = reports
        self._check()
        task, final = int(number), None
        if self._pending is None:
            require(proof["root"] == rid)
            if state == "delegated":
                child = proof["child"]
                require(child and child not in self._tasks and child not in self._used)
                self._pending = (rid, child)
                self._delegated_on = self._client
                self._delegated_at = time.monotonic()
                notice = "已委托，尚未确认查找或转交。"
            else:
                require(state in ("message", "not_started") and proof["child"] is None)
                notice = m1.NOTICE[state]
        else:
            root, child = self._pending
            original, _, grant = self._tasks[root][1]
            messages = proof["messages"]
            require(state == "relayed" and (proof["root"], proof["child"]) == (root, child)
                    and proof["grants"] == [grant, who["grant_id"]]
                    and len(set(messages)) == 4 and messages[0] == original
                    and messages[2:] == [row["root_message_id"], row["message_id"]]
                    and messages[1] not in (mid for _, mid in self._finals))
            self._finals.append((task, messages[1]))
            self._pending = None
            final = len(self._finals)
            notice = f"已转交，回复 {final}。发起人是否收取尚未核实。"
        self._observe(state, task=task, final=final, **proof)
        self._show(f"任务 {task}　{notice}")
        return state

    def confirm_mail(self):
        """Trusted supervisor only, after its decision, before admitting more work."""
        return self._action(self._confirm_mail)

    def _confirm_mail(self):
        require(self._pending is not None and self._take_mail is not None)
        root, child = self._pending
        require(self._client is self._delegated_on and self._tasks.keys() <= self._used)
        take, self._take_mail = self._take_mail, None
        fact = take()
        who = self._identity
        require(type(fact) is MailTerminal and fact.state == "mail_only"
                and fact.agent_id == who["agent_id"] and fact.device_id == who["device_id"]
                and type(fact.generation) is int and fact.generation == who["generation"]
                and (fact.root, fact.child) == (root, child)
                and fact.root_ack is True and fact.child_ack is True
                and fact.started is False and fact.replied is False and fact.in_flight is False
                and all(type(t) in (int, float) and math.isfinite(t)
                        for t in (fact.checked_at, fact.expires_at))
                and self._delegated_at <= fact.checked_at <= time.monotonic() < fact.expires_at)
        self._check()
        # Recheck this live business stream after the gateway has released its lock.
        # Empty inbox alone never establishes a terminal state.
        require(self._client is self._delegated_on and self._client.call("inbox")["messages"] == [])
        self._check()
        require(time.monotonic() < fact.expires_at)
        task = self._tasks[root][0]
        self._observe("mail_only", task=task, final=None, root=root, child=child)
        self._check()
        require(time.monotonic() < fact.expires_at)
        self._show(f"任务 {task}　仅留言，两段已签收，未启动、未答复。")
        require(self._client is self._delegated_on and time.monotonic() < fact.expires_at)
        self._used.add(child)
        self._pending = None
        return "mail_only"

    def trace(self):
        """One manual selection, one existing participant trace read."""
        return self._action(self._trace)

    def _trace(self):
        if not self._finals:
            self._show("本轮暂无已转交回复。")
            return "empty"
        for i, (task, _) in enumerate(self._finals, 1):
            self._show(f"回复 {i}　任务 {task}")
        chosen = []

        def select(prompt):
            answer = self._read(prompt)
            self._check()
            chosen.append(answer)
            return answer

        out = StringIO()
        ids = [mid for _, mid in self._finals]
        require(m1.choose_trace(self._client, ids, select, out) == 0)
        self._check()
        require(len(out.getvalue().splitlines()) == 2)
        final = int(chosen[0])
        task, mid = self._finals[final - 1]
        self._observe("traced", task=task, final=final, message_id=mid)
        self._show(f"回复 {final}　任务 {task}　各段请求依据定向授权，答复依据原请求。")
        self._show(out.getvalue().rstrip())
        return "traced"
