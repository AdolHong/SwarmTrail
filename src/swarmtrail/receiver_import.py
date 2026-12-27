"""Receiver-only provisioning for independently verified local fixture parts."""

import ast
from contextlib import contextmanager, ExitStack
import json
import os
import stat

from .receiver_endpoint import Rules
from ._receiver_lookup import unique


def rules_from_verified_bytes(metadata, contract):
    """Extract the supplied local vocabulary as data. Never execute package code."""
    role = json.loads(metadata.decode("utf-8"), object_pairs_hook=unique)
    if set(role) != {"scope", "target"}:
        raise ValueError
    tree = ast.parse(contract)
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    receive = list(ast.walk(functions["receive"]))
    project = list(ast.walk(functions["project"]))
    # Require the reviewed grammar. A changed or ambiguous contract fails closed.
    topics, = [ast.literal_eval(node.value) for node in receive
               if isinstance(node, ast.Assign) and isinstance(node.value, ast.Tuple)
               and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "topics"]
    prefix, = [ast.literal_eval(node.args[0]) for node in receive
               if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
               and node.func.attr == "startswith"]
    template, = [node for node in receive if isinstance(node, ast.JoinedStr)]
    start, slot, end = template.values
    if not isinstance(slot, ast.FormattedValue) or slot.format_spec or slot.conversion != -1:
        raise ValueError
    active, = [node.comparators[0].value for node in project
               if isinstance(node, ast.Compare) and isinstance(node.left, ast.Subscript)
               and isinstance(node.left.slice, ast.Constant) and node.left.slice.value == "state"
               and isinstance(node.ops[0], ast.NotEq) and isinstance(node.comparators[0], ast.Constant)]
    values = (*role.values(), *topics, start.value, end.value, prefix, active)
    if not topics or not all(type(v) is str and 0 < len(v) <= 512 for v in values):
        raise ValueError
    questions = tuple((start.value + topic + end.value, topic) for topic in topics)
    return Rules(role["target"], role["scope"], questions, prefix, active)


class Sources:
    """Trusted provisioning only. Each tuple holds a private directory FD and one leaf."""

    def __init__(self, base):
        self._base = base
        self._addition = None

    def extend(self, endpoint, first, provide):
        # The distributor must defer even verifying the extra part until the initial
        # read is confirmed. Never open any new part as part of the status check.
        if (endpoint.sources is not self or self._addition is not None
                or endpoint.status(first) != "read"
                or endpoint.inspect(first)["execution"].get("exit_code") != 0):
            raise ValueError("initial read required")
        self._addition = provide()

    @contextmanager
    def __call__(self):
        with ExitStack() as stack:
            fds = []
            for item in (self._base, self._addition):
                if item is None:
                    continue
                directory, name = item
                if type(name) is not str or "/" in name or name in ("", ".", ".."):
                    raise ValueError
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=directory)
                stack.callback(os.close, fd)
                if not os.path.samestat(info, os.fstat(fd)):
                    raise ValueError
                fds.append(fd)
            yield tuple(fds)
