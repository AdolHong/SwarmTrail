"""What the loopback suite takes for a ready gateway. The real status command against made-up servers on a Unix socket."""

import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import suppress
from pathlib import Path
from threading import Thread

import test_loopback  # The module and not its class, or that suite would run here as well.

READY = b'{"status": "ready"}'


def http(body, status=b"200 OK"):
    return (b"HTTP/1.1 " + status + b"\r\nContent-Type: application/json\r\nContent-Length: "
            + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)


class Ready(unittest.TestCase):
    def setUp(self):
        # A short path, since the address of a Unix socket has little room.
        temp = tempfile.TemporaryDirectory(prefix="rdy-")
        self.addCleanup(temp.cleanup)
        self.suite = test_loopback.Loopback("test_exchange")
        self.suite.root = self.root = Path(temp.name)
        self.suite.home = self.home = self.root / "home"
        self.home.mkdir(mode=0o700)
        self.suite.env = {"HOME": temp.name, "PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1",
                          "PYTHONPATH": str(test_loopback.CLIENT.parents[2])}
        self.suite.m0 = [sys.executable, "-B", "-m", "swarmtrail", "--home", self.home]
        self.suite.server = self.process("import time; time.sleep(60)")
        self.asked = self.open = self.looking = 0

    def process(self, code):
        child = subprocess.Popen([sys.executable, "-I", "-c", code], stdin=subprocess.DEVNULL)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        return child

    def bind(self):
        """What the first look finds between binding and listening."""
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        self.addCleanup(self.close, listener)
        listener.bind(str(self.home / "m0.sock"))
        (self.home / "m0.sock").chmod(0o600)
        return listener

    @staticmethod
    def close(listener):
        with suppress(OSError):
            listener.shutdown(socket.SHUT_RDWR)

    def serve(self, *answers, after=0.0, first=lambda: None):
        """Each health check gets the next answer, the last one stays. None leaves the caller waiting."""
        listener = self.bind()

        def talk(peer):
            with suppress(OSError), peer:
                if not peer.recv(4096):
                    self.open -= 1          # Somebody only looked whether anyone listens, and has left.
                    return
                answer = answers[min(self.asked, len(answers) - 1)]
                self.asked += 1
                self.looking = self.open - 1
                first()
                if answer is None:
                    peer.recv(4096)         # Until the caller gives up.
                else:
                    peer.sendall(answer)
            self.open -= 1

        def loop():
            time.sleep(after)
            listener.listen()
            while True:
                try:
                    peer, _ = listener.accept()
                except OSError:
                    return
                self.open += 1
                # The look stays open during the health check, so each connection has its own thread.
                Thread(target=talk, args=(peer,), daemon=True).start()

        Thread(target=loop, daemon=True).start()

    def once(self):
        """One health check, the look still open during it, and nothing left open afterwards."""
        self.assertEqual((self.asked, self.looking), (1, 1))
        deadline = time.monotonic() + 5
        while self.open and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.open, 0, "a connection was left open")

    def refused(self, *answers, **more):
        """A good answer would follow. Nobody may get that far."""
        self.serve(*answers, http(READY), **more)
        with self.assertRaises((AssertionError, subprocess.TimeoutExpired)):
            self.suite.ready()
        self.once()

    def test_a_ready_gateway_passes_with_one_check(self):
        self.serve(http(READY))
        self.suite.ready()
        self.once()

    def test_late_listening_is_waited_for(self):
        self.serve(http(READY), after=0.5)
        self.suite.ready()
        self.once()

    def test_unavailable_then_ready_fails(self):
        self.refused(http(b'{"error": {"code": "unavailable"}}', b"503 Service Unavailable"))

    def test_broken_json_then_ready_fails(self):
        self.refused(http(b'{"status": '))

    def test_another_structure_then_ready_fails(self):
        self.refused(http(b'{"status": ["ready"]}'))

    def test_no_answer_then_ready_fails(self):
        self.refused(None)

    def test_an_exit_during_a_good_answer_fails(self):
        def leave():
            self.suite.server.kill()
            self.suite.server.wait(timeout=10)

        self.serve(http(READY), first=leave)
        with self.assertRaisesRegex(AssertionError, "exited while"):
            self.suite.ready()
        self.once()

    def test_never_listening_fails_within_the_limit(self):
        self.bind()
        begun = time.monotonic()
        with self.assertRaisesRegex(AssertionError, "never listened"):
            self.suite.ready(limit=0.5)
        self.assertLess(time.monotonic() - begun, 5)

    def test_an_exit_while_waiting_fails(self):
        self.bind()
        self.suite.server = self.process("import time; time.sleep(0.3)")
        with self.assertRaisesRegex(AssertionError, "exited before"):
            self.suite.ready(limit=20)

    def test_anything_else_in_the_place_of_the_socket_fails(self):
        (self.home / "m0.sock").write_text("")
        with self.assertRaisesRegex(AssertionError, "not a socket"):
            self.suite.ready()

    def test_the_first_failure_is_in_the_message(self):
        self.serve(http(READY, b"503 Service Unavailable"))
        with self.assertRaisesRegex(AssertionError, "(?s)7 != 0.*gateway not ready"):
            self.suite.ready()

    def test_looking_leaves_no_trace_in_a_real_gateway(self):
        server = subprocess.Popen([*self.suite.m0, "gateway", "start"], stdin=subprocess.DEVNULL, env=self.suite.env,
                                  cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(server.communicate)
        self.addCleanup(server.kill)
        self.suite.server = server
        self.suite.ready()
        looks = []
        for _ in range(50):
            looks.append(self.suite.listening())
            self.assertIsNotNone(looks[-1])
            self.addCleanup(looks[-1].close)
        self.suite.ready()
        for look in looks:
            look.close()
        self.suite.ready()
        server.send_signal(signal.SIGTERM)
        self.assertEqual(server.communicate(timeout=10), (b"", b""))
        self.assertEqual(server.returncode, 0)


if __name__ == "__main__":
    unittest.main()
