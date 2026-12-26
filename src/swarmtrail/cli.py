"""Client commands for the shared swarmtrail entry point."""

import argparse
import asyncio
import json
import sys
from contextlib import nullcontext

from ._profiles import Profile, destination, load_profile, save_issued
from .client import ClientError, exchange, valid_id


def main(argv=None) -> int:
    from .__main__ import main as entry

    return entry(argv)


def add_commands(subparsers) -> None:
    """The package entry point supplies home (Path) and profile (--as)."""
    def command(group, name, help_text):
        parser = group.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)
        parser.set_defaults(run=run, operation=name)
        return parser

    agent = subparsers.add_parser("agent", help="register an agent or manage its credentials")
    agents = agent.add_subparsers(required=True)
    register = command(agents, "register", "register ADDRESS and save credentials in a new profile")
    register.add_argument("address", metavar="ADDRESS")
    register.add_argument("--profile", dest="destination", required=True, metavar="NAME")
    disable = command(agents, "revoke", "disable credentials and keep agent history")
    disable.set_defaults(operation="disable")
    disable.add_argument("agent_id", metavar="ID")
    rotate = command(agents, "rotate", "rotate credentials into a new profile or the same agent profile")
    rotate.add_argument("agent_id", metavar="ID")
    rotate.add_argument("--profile", dest="destination", required=True, metavar="NAME")

    grant = command(subparsers, "grant", "grant FROM TO allows one direction, grant show GRANT displays it")
    grant.add_argument("source", metavar="FROM|show")
    grant.add_argument("target", metavar="TO|GRANT")
    revoke = command(subparsers, "revoke", "revoke a grant by ID")
    revoke.add_argument("grant_id", metavar="GRANT")
    audit = subparsers.add_parser("audit", help="inspect redacted audit events")
    audits = audit.add_subparsers(required=True)
    command(audits, "list", "list audit events in reverse commit order")
    command(audits, "show", "show a decision by audit ID").add_argument("audit_id", metavar="ID")

    request = command(subparsers, "request", "send a new request to TO")
    request.add_argument("recipient", metavar="TO")
    command(subparsers, "inbox", "list unacknowledged messages in commit order")
    command(subparsers, "ack", "acknowledge receipt without claiming work or reporting completion").add_argument("message_id", metavar="MESSAGE")
    reply = command(subparsers, "reply", "reply once under the original grant and conversation")
    reply.add_argument("request_id", metavar="REQUEST")
    reply.add_argument("--conversation", required=True, metavar="ID")
    reply.add_argument("--execution", required=True, choices=("unknown", "succeeded", "failed"))
    for parser in (request, reply):
        parser.add_argument("--stdin", required=True, action="store_true",
                            help="read UTF-8 text from stdin, preserving newlines (1–16384 code points)")
    get = command(subparsers, "get", "read a message or history by ID as a participant")
    get.add_argument("resource", choices=("request", "message", "conversation", "trace"))
    get.add_argument("identifier", metavar="ID")


def _id(value: str, prefix: str) -> str:
    if not valid_id(value, prefix):
        raise ClientError(400, "invalid_id")
    return value


def _stdin() -> str:
    try:
        if hasattr(sys.stdin, "buffer"):
            text = sys.stdin.buffer.read(4 * 16384 + 1).decode("utf-8")
        else:
            text = sys.stdin.read(16385)
            text.encode("utf-8")
    except (OSError, ValueError):
        raise ClientError(400, "invalid_stdin") from None
    if not 1 <= len(text) <= 16384:
        raise ClientError(400, "invalid_text_length")
    return text


async def _issue(args, profile: Profile) -> dict:
    rotating = _id(args.agent_id, "agt") if args.operation == "rotate" else None
    path = f"/agents/{rotating}/rotate" if rotating else "/agents"
    body = {} if rotating else {"address": args.address}
    # Leave role enforcement and denial auditing to the Gateway.
    target = nullcontext() if profile.agent_id else destination(args.home, args.destination, rotating)
    received = False
    try:
        with target as stream:
            data = await exchange(args.home, profile.token, path, body, expected=200 if rotating else 201)
            received = True
            if stream is None:
                raise ClientError(503, "unexpected_issuance")
            return save_issued(stream, data, rotating)
    except OSError:
        detail = "credential_not_saved_do_not_retry" if received else "profile_unwritable"
        raise ClientError(503, detail) from None


async def _execute(args, profile: Profile) -> dict:
    async def call(path, body=None, expected=200):
        return await exchange(args.home, profile.token, path, body, expected=expected)

    match args.operation:
        case "register" | "rotate":
            return await _issue(args, profile)
        case "disable":
            return await call(f"/agents/{_id(args.agent_id, 'agt')}/revoke", {})
        case "grant" if args.source == "show":
            return await call(f"/grants/{_id(args.target, 'g')}")
        case "grant":
            return await call("/grants", {
                "sender_id": _id(args.source, "agt"),
                "recipient_id": _id(args.target, "agt"),
            }, 201)
        case "revoke":
            return await call(f"/grants/{_id(args.grant_id, 'g')}/revoke", {})
        case "list":
            return await call("/audit")
        case "show":
            return await call(f"/audit/{_id(args.audit_id, 'a')}")
        case "inbox":
            return await call("/inbox")
        case "ack":
            return await call(f"/messages/{_id(args.message_id, 'm')}/ack", {})
        case "request" | "reply" if profile.agent_id is None:
            raise ClientError(403, "not_sent")
        case "request":
            return await call("/requests", {
                "sender_id": profile.agent_id,
                "recipient_id": _id(args.recipient, "agt"),
                "text": _stdin(),
            }, 201)
        case "reply":
            return await call(f"/requests/{_id(args.request_id, 'r')}/reply", {
                "sender_id": profile.agent_id,
                "conversation_id": _id(args.conversation, "c"),
                "execution": args.execution,
                "text": _stdin(),
            }, 201)
        case "get":
            return await call(f"/{args.resource}s/{_id(args.identifier, args.resource[0])}")
        case _:
            raise ClientError(400)


_MESSAGE = {
    "message_id", "kind", "request_id", "conversation_id", "trace_id", "root_message_id",
    "parent_message_id", "sender_id", "recipient_id", "text", "created_at", "grant_id",
    "audit_id", "delivery", "execution",
}
_EVENT = {
    "audit_id", "actor_id", "action", "outcome", "basis", "grant_id", "request_id",
    "message_id", "target_id", "occurred_at",
}
_ID_PREFIX = {
    "agent_id": "agt", "sender_id": "agt", "recipient_id": "agt", "actor_id": "agt",
    "target_id": "agt", "message_id": "m", "root_message_id": "m", "parent_message_id": "m",
    "request_id": "r", "conversation_id": "c", "trace_id": "t", "grant_id": "g", "audit_id": "a",
}


def _record(item, fields) -> bool:
    if not isinstance(item, dict) or item.keys() != fields:
        return False
    for key, value in item.items():
        if fields == _EVENT:
            if key == "actor_id" and (value == "owner" or (value is None and item["outcome"] == "deny")):
                continue
            if value is None and key in {"target_id", "request_id", "message_id", "grant_id"}:
                continue
        if key == "parent_message_id" and value is None:
            continue  # Checked against the message kind below.
        if key in _ID_PREFIX:
            if not valid_id(value, _ID_PREFIX[key]):
                return False
        elif not isinstance(value, bool if key == "active" else str):
            return False
    if fields == _MESSAGE:
        root = item["root_message_id"]
        if item["kind"] == "request":
            return root == item["message_id"] and item["parent_message_id"] is None
        return (item["kind"] == "reply" and item["parent_message_id"] == root
                and item["message_id"] != root)
    return True


def _history(messages: list[dict], agent_id: str | None) -> bool:
    if not 1 <= len(messages) <= 2:
        return False
    root = messages[0]
    if root["kind"] != "request" or agent_id not in (root["sender_id"], root["recipient_id"]):
        return False
    if len(messages) == 1:
        return True
    reply = messages[1]
    shared = ("request_id", "conversation_id", "trace_id", "grant_id", "root_message_id")
    return (reply["kind"] == "reply" and all(reply[k] == root[k] for k in shared)
            and reply["sender_id"] == root["recipient_id"] and reply["recipient_id"] == root["sender_id"]
            and reply["audit_id"] != root["audit_id"])


def _public_result(args, result: dict, agent_id: str | None) -> bool:
    """Allow only the expected envelope and public, flat records on stdout."""
    def collection(name, fields):
        return (result.keys() == {name} and isinstance(result[name], list)
                and all(_record(item, fields) for item in result[name]))

    match args.operation:
        case "register" | "rotate":
            return _record(result, {"agent_id", "address"})
        case "disable":
            return _record(result, {"agent_id", "active"}) and result["agent_id"] == args.agent_id
        case "grant" | "revoke":
            if not _record(result, {"grant_id", "sender_id", "recipient_id", "active"}):
                return False
            if args.operation == "revoke":
                return result["grant_id"] == args.grant_id
            if args.source == "show":
                return result["grant_id"] == args.target
            return result["sender_id"] == args.source and result["recipient_id"] == args.target
        case "show":
            return _record(result, _EVENT) and result["audit_id"] == args.audit_id
        case "list":
            return collection("events", _EVENT)
        case "ack":
            return _record(result, {"message_id", "delivery"}) and result["message_id"] == args.message_id
        case "get" if args.resource != "message":
            return (collection("messages", _MESSAGE) and _history(result["messages"], agent_id)
                    and result["messages"][0][args.resource + "_id"] == args.identifier)
        case "inbox":
            return (collection("messages", _MESSAGE)
                    and all(m["recipient_id"] == agent_id for m in result["messages"]))
        case _:
            if result.keys() != {"message"} or not _record(result["message"], _MESSAGE):
                return False
            message = result["message"]
            if args.operation == "get":
                return (message["message_id"] == args.identifier
                        and agent_id in (message["sender_id"], message["recipient_id"]))
            if message["kind"] != args.operation or message["sender_id"] != agent_id:
                return False
            if args.operation == "request":
                return message["recipient_id"] == args.recipient
            return (message["request_id"] == args.request_id
                    and message["conversation_id"] == args.conversation)


def run(args: argparse.Namespace) -> int:
    try:
        profile = load_profile(args.home, args.profile)
        result = asyncio.run(_execute(args, profile))
        if not _public_result(args, result, profile.agent_id):
            raise ClientError(503, "submission_unknown_do_not_retry")
        output = json.dumps(result)
        if profile.token in output:
            raise ClientError(503, "unsafe_response_do_not_retry")
        print(output)
        return 0
    except ClientError as exc:
        error = {"code": exc.code}
        if exc.detail:
            error["detail"] = exc.detail
        print(json.dumps({"error": error}), file=sys.stderr)
        return exc.exit_code
