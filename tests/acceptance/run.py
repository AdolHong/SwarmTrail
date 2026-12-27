# /// script
# requires-python = ">=3.11"
# dependencies = ["aiohttp==3.14.5"]
# ///
"""Black-box acceptance client. Explicitly select replay or gateway."""

import argparse
import asyncio
import json
import os
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

import aiohttp

sys.dont_write_bytecode = True
from scenarios import AGENTS, CASES, Correlation, Failure, check, load_steps, probes


def unique(pairs):
    result = dict(pairs)
    check(len(pairs) == len(result), "duplicate JSON key")
    return result


def private(path, kind, mode=0o600):
    info = path.lstat()
    check(info.st_uid == os.getuid() and kind(info.st_mode)
          and stat.S_IMODE(info.st_mode) == mode, "invalid permissions or file type")


def owner_token(home):
    private(home, stat.S_ISDIR, 0o700)
    private(home / "profiles", stat.S_ISDIR, 0o700)
    path = home / "profiles" / "owner.json"
    private(path, stat.S_ISREG)
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    check(data.keys() == {"token"}, "owner profile fields")
    return data["token"]


class Client:
    """One identity per client. Never derive credentials from the JSON sender."""

    def __init__(self, http, token=None):
        # Even a GET can write an audit event. force_close only prevents reuse.
        # aiohttp 3.14.5 has no public switch, so fail closed if it changes.
        check(hasattr(http, "_retry_connection"), "unsupported aiohttp retry policy")
        http._retry_connection = False
        self.http = http
        self.headers = {}
        if token is not None:
            check(isinstance(token, str) and token and token.isascii() and token.isprintable()
                  and " " not in token, "invalid credential")
            self.headers["Authorization"] = f"Bearer {token}"

    async def call(self, method, path, status, body=None):
        async with self.http.request(
            method, "http://localhost" + path, headers=self.headers,
            json=body, allow_redirects=False,
        ) as response:
            check(response.status == status, f"expected HTTP {status}, got {response.status}")
            check(response.content_type == "application/json", "expected JSON")
            return json.loads((await response.read()).decode("utf-8"), object_pairs_hook=unique)


@contextmanager
def foreground(options, home, tape):
    # Feed only the replay process a transcript, through a private anonymous file.
    with tempfile.TemporaryFile(mode="w+", dir=os.environ.get("TMPDIR", "/tmp")) as stream:
        if options.mode == "replay":
            stream.write(tape)
            stream.seek(0)
            cmd = [sys.executable, "-B", str(Path(__file__).with_name("replay.py")), str(home)]
        else:
            cmd = [*options.command, "--home", str(home), "gateway", "start"]
        process = subprocess.Popen(cmd, stdin=stream, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            yield process
            check(process.poll() is None, "foreground process exited early")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise
        check(process.returncode in (0, -signal.SIGTERM), "unclean process exit")
        check(not os.path.lexists(home / "m0.sock"), "socket left after SIGTERM")


async def ready(process, path, anonymous):
    async with asyncio.timeout(10):
        while True:
            check(process.poll() is None, "startup failed")
            if path.exists():
                private(path, stat.S_ISSOCK)
                try:
                    health = await anonymous.call("GET", "/v0/health", 200)
                except aiohttp.ClientConnectorError:
                    # The socket may be bound before listen(). Once connected,
                    # a dropped response must fail the run, even for health.
                    pass
                else:
                    check(health == {"status": "ready"}, "health response")
                    return
            await asyncio.sleep(0.05)


class Case:
    def __init__(self, name):
        self.name = name
        self.stage = "setup"
        self.ids = Correlation()
        self.tokens = {"invalid": secrets.token_urlsafe(32)}
        self.snapshot = None
        self.restarted = False

    async def register(self, owner):
        for who, alias in AGENTS.items():
            self.stage = f"register {who}"
            address = who.lower() + "@local"
            data = await owner.call("POST", "/v0/agents", 201, {"address": address})
            check(data.keys() == {"address", "agent_id", "token"} and data["address"] == address,
                  "registration JSON")
            self.ids.bind(alias, data["agent_id"])
            check(data["token"] and data["token"] not in self.tokens.values(), "credential reuse")
            self.tokens[who] = data["token"]

    async def play(self, clients):
        for index, step in enumerate(self.steps, 1):
            expected = step["expect"]
            self.stage = f"step {index} {step['actor']} {expected['audit']['action']}"
            result = await clients[step["actor"]].call(
                step["method"], self.ids.resolve(step["path"]), expected["status"],
                self.ids.resolve(step.get("body")),
            )
            self.ids.response(expected, result)

    async def audit(self, owner):
        self.stage = "audit list"
        data = await owner.call("GET", "/v0/audit", 200)
        check(data.keys() == {"events"} and isinstance(data["events"], list), "audit list shape")
        events = data["events"]
        # Registration, health and audit queries may also generate events.
        fields = self.steps[0]["expect"]["audit"].keys()
        for event in events:
            check(event.keys() == fields, "unexpected audit fields")
        raw = json.dumps(events, ensure_ascii=False)
        check(all(token not in raw for token in self.tokens.values()), "credential in audit")
        check("/v0/" not in raw, "URL in audit")
        for step in self.steps:
            if "text" in step.get("body", {}):
                text, marker = step["body"]["text"].rsplit(" ", 1)
                check(text not in raw and marker.strip("[]") not in raw, "content in audit")
        if self.snapshot is not None:
            check(events[-len(self.snapshot):] == self.snapshot, "changed audit history")
            return
        check(len(events) >= len(self.steps), "missing audit events")
        for i, (step, event) in enumerate(zip(self.steps, reversed(events[:len(self.steps)])), 1):
            self.stage = f"audit step {i}"
            self.ids.audit(step["expect"]["audit"], event)
        self.snapshot = events

    async def phase(self, home, options, tape):
        self.stage = "start"
        path = home / "m0.sock"
        with foreground(options, home, tape) as process:
            async with aiohttp.ClientSession(
                connector=aiohttp.UnixConnector(path=str(path), force_close=True),
                timeout=aiohttp.ClientTimeout(total=5), trust_env=False,
                cookie_jar=aiohttp.DummyCookieJar(),
            ) as http:
                anonymous = Client(http)
                await ready(process, path, anonymous)
                self.stage = "owner profile"
                token = owner_token(home)
                check(token and self.tokens.setdefault("owner", token) == token, "changed owner")
                if not self.restarted:
                    await self.register(Client(http, token))
                clients = {who: Client(http, key) for who, key in self.tokens.items()}
                clients["anonymous"] = anonymous
                if not self.restarted:
                    await self.play(clients)
                await self.audit(clients["owner"])
                if self.name == "roundtrip":
                    for i, (who, route, status, expected) in enumerate(probes(self.steps), 1):
                        self.stage = f"probe {i} {who}"
                        actual = await clients[who].call("GET", self.ids.resolve(route), status)
                        self.ids.compare(expected, actual)
                self.stage = "stop"

    async def run(self, options):
        self.steps = load_steps(self.name)
        roundtrip = self.name == "roundtrip"
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR", "/tmp"), prefix="st-") as directory:
            home = Path(directory)
            home.chmod(0o700)
            if options.mode == "replay":
                from replay import transcript

                tokens = {who: secrets.token_urlsafe(32) for who in ("owner", *AGENTS)}
                tokens.update(self.tokens)
                aliases = self.ids.values.copy()
            phases = (False, True) if roundtrip else (False,)
            for restarted in phases:
                self.restarted = restarted
                tape = None
                if options.mode == "replay":
                    tape = transcript(self.steps, tokens, aliases,
                                      roundtrip=roundtrip, restarted=restarted)
                await self.phase(home, options, tape)


async def main(options):
    for name in ([options.case] if options.case else CASES):
        case = Case(name)
        try:
            await case.run(options)
        except Exception as error:
            # Only our own constant assertion labels and numeric HTTP status are safe.
            reason = str(error) if isinstance(error, Failure) else type(error).__name__
            phase = "restart" if case.restarted else "initial"
            print(f"FAIL {options.mode} {name} {phase} {case.stage} ({reason})", file=sys.stderr)
            return 1
        note = " (simulated restart)" if options.mode == "replay" else " (process restart)"
        print(f"PASS {options.mode} {name}" + (note if name == "roundtrip" else ""))
    return 0


class RunnerParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's diagnostic may contain arbitrary command-line values.
        self.exit(2, "Invalid arguments. See run.py --help.\n")


def arguments():
    parser = RunnerParser(description=__doc__)
    parser.add_argument("--case", choices=CASES)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("replay")
    gateway = modes.add_parser("gateway")
    gateway.add_argument("command", nargs=argparse.REMAINDER, help="CLI prefix after --")
    opts = parser.parse_args()
    if opts.mode == "gateway":
        if opts.command[:1] == ["--"]:
            opts.command.pop(0)
        if not opts.command:
            parser.error("gateway requires a foreground CLI command")
    return opts


if __name__ == "__main__":
    sys.exit(asyncio.run(main(arguments())))
