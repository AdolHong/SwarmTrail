"""No private bind or dial. Exercise policy with synthetic addresses only."""

import asyncio
import json
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from swarmtrail.access.client import Client, HOST, Rejected, endpoint
from swarmtrail.access.network import Listener
from swarmtrail.access.server import Access

IP = "192.168.42.7"
PEERS = ("192.168.42.11/32", "10.12.13.0/28")
INVALID = ("", "*", "0.0.0.0", "::", "::ffff:10.0.0.1", "10.0.0.01", "10.1",
           "192.168.0.1/32", "127.0.0.1", "198.51.100.30", "1.2.3.4",
           "169.254.1.1", "172.32.0.1", "100.64.0.2", "gateway.invalid", 123, None)


class Private(unittest.IsolatedAsyncioTestCase):
    def test_literal_and_opt_in(self):
        self.assertEqual(Listener(0).host, HOST)
        self.assertTrue(Listener(0).accepts((HOST, 1)))
        self.assertFalse(Listener(0).accepts((IP, 1)))
        self.assertEqual(endpoint(1234, False, None, None), (HOST, None))
        with patch("socket.socket", side_effect=AssertionError("no dial")):
            for ip in INVALID:
                with self.subTest(ip=ip):
                    with self.assertRaises(ValueError):
                        Listener(4433, True, ip, PEERS)
                    with self.assertRaises(ValueError):
                        Client(4433, None, None, None, "a", "b", enable_private=True,
                               server_ip=ip, server_cert=Path("unused"))
            for enabled, ip, cert in ((False, IP, None), (True, IP, None), (True, None, None)):
                with self.assertRaises(ValueError):
                    Client(4433, None, None, None, "a", "b", enable_private=enabled,
                           server_ip=ip, server_cert=cert)
        for port in (-1, 0, 65536, True, "1234"):
            with self.assertRaises(ValueError):
                Listener(port, True, IP, PEERS)
        print(json.dumps({"event": "offline_config", "invalid_literals": len(INVALID),
                          "private_sockets": 0, "missing_opt_in_or_leaf": "denied"}))

    def test_explicit_networks(self):
        for peers in ((), ("*",), ("0.0.0.0/0",), ("127.0.0.1/32",), ("10.0.0.0/8",),
                      ("10.0.1.1/24",), ("10.12.13.1",), ("10.2.3.0/255.255.255.0",),
                      ("172.15.0.0/24",), ("1.2.3.4/32",), PEERS + ("::/0",)):
            with self.assertRaises(ValueError):
                Listener(4433, True, IP, peers)
        with self.assertRaises(ValueError):
            Listener(4433, False, IP, PEERS)
        p = Listener(4433, True, IP, PEERS)
        for address in ("192.168.42.11", "10.12.13.8"):
            self.assertTrue(p.accepts((address, 7)))
        for peer in (None, (), ("192.168.42.12", 1), ("10.12.13.16", 2),
                     ("1.2.3.4", 1), ("::ffff:10.12.13.8", 2, 0, 0)):
            self.assertFalse(p.accepts(peer))
        self.assertEqual(Listener(4433, True, "172.31.1.1", PEERS).host, "172.31.1.1")

    async def test_injected_bind_policy(self):
        p = Listener(4433, True, IP, PEERS)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        access = Access(Path("unused"), context, p)
        self.assertTrue(access.require_tickets)
        loop = asyncio.get_running_loop()
        listener = MagicMock()
        listener.__aenter__.return_value = listener
        listener.sockets[0].getsockname.return_value = (IP, 4433)
        with patch("swarmtrail.access.server.registry"), patch("builtins.print"), \
                patch.object(loop, "create_server", AsyncMock(return_value=listener)) as bind, \
                patch("socket.socket", side_effect=AssertionError("no bind")):
            lifetime = access.lifetime(None)
            await anext(lifetime)
            await lifetime.aclose()
        self.assertEqual(bind.await_args.args[1:], (IP, 4433))
        self.assertIs(bind.await_args.kwargs["ssl"], context)
        print(json.dumps({"event": "offline_listener", "bind": "injected",
                          "single_ip": IP, "require_tickets": access.require_tickets}))

    async def test_injected_peer_denied_before_read(self):
        access = Access(Path("unused"), None, Listener(4433, True, IP, PEERS))
        writer, reader = Mock(), AsyncMock()
        writer.get_extra_info.return_value = ("192.168.42.12", 5050)
        writer.wait_closed = AsyncMock()
        await access.handle(reader, writer)
        reader.readline.assert_not_awaited()
        writer.close.assert_called_once()
        self.assertFalse(access.current)
        print(json.dumps({"event": "offline_peer_filter", "allowed": PEERS,
                          "outside": "closed_before_read", "peer_source": "injected"}))

    def test_injected_client_endpoint_and_pin(self):
        # The entire connect and TLS wrapper are fakes. Real mTLS runs on loopback only.
        with tempfile.TemporaryDirectory() as folder:
            pin = Path(folder) / "pin.pem"
            pin.write_text(ssl.DER_cert_to_PEM_cert(b"synthetic-leaf"))
            with patch("socket.socket") as dial, patch("ssl.SSLContext") as tls:
                raw = dial.return_value.__enter__.return_value
                wrapped = tls.return_value.wrap_socket.return_value
                wrapped.getpeercert.return_value = b"other-leaf"
                with self.assertRaisesRegex(Rejected, "server_identity_mismatch"):
                    Client(4433, None, None, None, "a", "box-a", enable_private=True,
                           server_ip=IP, server_cert=pin)
                raw.connect.assert_called_once_with((IP, 4433))
                tls.return_value.wrap_socket.assert_called_once_with(raw, server_hostname=IP)
                wrapped.sendall.assert_not_called()
                wrapped.close.assert_called_once()
        print(json.dumps({"event": "offline_client", "ip_san_target": IP,
                          "wrong_pin": "closed_before_hello", "dial": "injected"}))
