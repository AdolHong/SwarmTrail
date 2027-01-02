"""Opt-in long-window service generation and duration limits. No real launchd/systemd changes."""
import plistlib
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import host,link,provision
from studio.link import Error,gen


class ServiceFiles(unittest.TestCase):
    def setUp(self):
        work=tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home=Path(work.name)
        self.space_dir=self.home/"space"
        self.space_dir.mkdir(mode=0o700)
        self.cfg=dict(version=link.VERSION,space=gen(),local=False,service=True,url="https://swarmtrail-lab-0123456789.pages.dev",end=link.now()+86400000)

    def test_duration_and_local_service_limits(self):
        self.assertEqual(link.MAX_MINUTES,1500)
        with patch.object(provision,"exclusive",return_value=nullcontext()):
            with self.assertRaisesRegex(Error,"duration"):
                provision.launch(minutes=4)
            with self.assertRaisesRegex(Error,"duration"):
                provision.launch(minutes=1501)
            with self.assertRaisesRegex(Error,"service_local"):
                provision.launch(local=True,service=True)

    def test_mac_launchd_install_start_stop(self):
        run=SimpleNamespace(returncode=0)
        with patch.object(host.Path,"home",return_value=self.home), \
             patch.object(host,"folder",return_value=self.space_dir), \
             patch.object(host.sys,"platform","darwin"), \
             patch.object(host.subprocess,"run",return_value=run) as sub:
            path=host.service_install(self.cfg)
            self.assertEqual(path.parent,self.home/"Library"/"LaunchAgents")
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            data=plistlib.loads(path.read_bytes())
            self.assertEqual(data["Label"],host.service_name(self.cfg))
            self.assertEqual(data["ProgramArguments"][-2:],["_serve",self.cfg["space"]])
            self.assertTrue(data["RunAtLoad"])
            self.assertNotIn("KeepAlive",data)
            host.service_start(self.cfg)
            commands=[call.args[0] for call in sub.call_args_list]
            self.assertTrue(any(c[:2]==["launchctl","bootstrap"] for c in commands))
            with patch.object(host,"request",side_effect=FileNotFoundError):
                self.assertEqual(host.stop(self.cfg),{"ok":True,"running":False})
            self.assertFalse(path.exists())
            self.assertTrue(any(c[:2]==["launchctl","bootout"] for c in map(lambda x:x.args[0],sub.call_args_list)))

    def test_linux_systemd_install_start_stop(self):
        run=SimpleNamespace(returncode=0)
        with patch.object(host.Path,"home",return_value=self.home), \
             patch.object(host,"folder",return_value=self.space_dir), \
             patch.object(host.sys,"platform","linux"), \
             patch.object(host.subprocess,"run",return_value=run) as sub:
            path=host.service_install(self.cfg)
            self.assertEqual(path.parent,self.home/".config"/"systemd"/"user")
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            text=path.read_text()
            self.assertIn("ExecStart=",text)
            self.assertIn("_serve "+self.cfg["space"],text)
            self.assertIn("WantedBy=default.target",text)
            host.service_start(self.cfg)
            commands=[call.args[0] for call in sub.call_args_list]
            self.assertTrue(any(c==["systemctl","--user","daemon-reload"] for c in commands))
            self.assertTrue(any(c[:4]==["systemctl","--user","enable","--now"] for c in commands))
            with patch.object(host,"request",side_effect=FileNotFoundError):
                host.stop(self.cfg)
            self.assertFalse(path.exists())
            self.assertTrue(any("disable" in c for c in map(lambda x:x.args[0],sub.call_args_list)))

    def test_expired_at_boot_removes_only_this_window_even_without_service_manager(self):
        for platform in ("darwin","linux"):
            with self.subTest(platform=platform), patch.object(host.sys,"platform",platform), \
                 patch.object(host.Path,"home",return_value=self.home), \
                 patch.object(link,"BASE",self.home/platform), \
                 patch.object(host,"now",return_value=self.cfg["end"]), \
                 patch.object(host.subprocess,"run",side_effect=OSError), patch.object(host,"spawn") as spawn:
                home=link.folder(self.cfg["space"])
                other=link.folder(gen())
                for directory in (home,other):
                    link.save(directory/"atlas.token","dummy")
                path=host.service_install(self.cfg)
                if platform=="linux":
                    wants=path.parent/"default.target.wants"/path.name
                    wants.parent.mkdir()
                    wants.symlink_to(path)
                for entry in (host.serve,host.start):
                    with self.assertRaisesRegex(Error,"expired"): entry(self.cfg)
                spawn.assert_not_called()
                self.assertTrue((home/"retired").exists())
                self.assertFalse((home/"atlas.token").exists())
                self.assertTrue((other/"atlas.token").exists())
                self.assertFalse(path.exists())
                if platform=="linux": self.assertFalse(wants.is_symlink())

    def test_service_start_is_used_instead_of_detached_spawn(self):
        with patch.object(host,"folder",return_value=self.space_dir), \
             patch.object(host,"wheel"), \
             patch.object(host,"service_start") as service_start, \
             patch.object(host,"request",side_effect=[FileNotFoundError(),{"ok":True,"live":["model"]}]), \
             patch.object(host,"spawn") as spawn:
            self.assertEqual(host.start(self.cfg),{"ok":True,"live":["model"]})
            service_start.assert_called_once_with(self.cfg)
            spawn.assert_not_called()


class Local(unittest.TestCase):
    def test_the_servers_of_this_computer_start_without_asking_for_a_name(self):
        """On a Mac without an answer that question takes half a minute, and so did every page."""
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        import socket
        from studio import gate,page,route
        with patch.object(socket,"getfqdn",side_effect=AssertionError("asked for a name")):
            with gate.Gate("http://127.0.0.1:1"): pass
            self.assertTrue(issubclass(page.Desk,route.Near) and page.Desk.server_bind is route.Near.server_bind)
            # The same server without that rule asks.
            with self.assertRaisesRegex(AssertionError,"asked for a name"): ThreadingHTTPServer(("127.0.0.1",0),BaseHTTPRequestHandler)


if __name__=="__main__":
    unittest.main()
