"""Offline rejection tests against a freshly built candidate."""

from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import candidate as cd


class CandidateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bundle = Path(tmp.name) / "bundle"
        shutil.copytree(original, self.bundle)
        self.wheel = self.bundle / cd.WHEEL

    def rejected(self):
        with self.assertRaises(cd.Failure):
            cd.verify(self.bundle, commit)

    def test_reference(self):
        cd.verify(self.bundle, commit)
        self.assertEqual(cd.normalize(self.wheel, cd.ROOT), self.wheel.read_bytes())

    def test_extra_files_and_links(self):
        for name in ("archive.tar.gz", "raw.log", ".env", "owner.json"):
            with self.subTest(name=name):
                path = self.bundle / name
                path.write_bytes(b"synthetic")
                self.rejected()
                path.unlink()
        self.wheel.unlink()
        self.wheel.symlink_to(original / cd.WHEEL)
        self.rejected()

    def test_checksum_version_source_and_sensitive_fields(self):
        manifest = self.bundle / "manifest.json"
        data = manifest.read_bytes()
        for replacement in (
            data.replace(cd.VERSION.encode(), b"9.9.9"),
            data.replace(commit.encode(), b"0" * 40),
            data.replace(b"{", b'{"uid":123,"user":"example","token":"synthetic",'),
        ):
            manifest.write_bytes(replacement)
            self.rejected()
        manifest.write_bytes(data)
        (self.bundle / "SHA256SUMS").write_bytes(b"0" * 64 + b"  " + cd.WHEEL.encode() + b"\n")
        self.rejected()

    def test_changed_wheel_and_forged_sidecars(self):
        with ZipFile(self.wheel, "a") as archive:
            archive.comment = b"uid=123 user=example"
        self.rejected()
        changed = cd.digest(self.wheel.read_bytes()).encode()
        for name in ("SHA256SUMS", "manifest.json"):
            path = self.bundle / name
            path.write_bytes(path.read_bytes().replace(cd.APPROVED.encode(), changed))
        self.rejected()

    def test_unexpected_archive_entries(self):
        for name in ("../outside", "swarmtrail/credentials.json", "logs/output.txt"):
            with self.subTest(name=name):
                shutil.copyfile(original / cd.WHEEL, self.wheel)
                with ZipFile(self.wheel, "a") as archive:
                    archive.writestr(name, b"synthetic")
                self.rejected()
                with self.assertRaises(cd.Failure):
                    cd.normalize(self.wheel, cd.ROOT)

    def test_header_source_and_metadata(self):
        for field in ("comment", "extra", "symlink", "source", "license", "metadata"):
            with self.subTest(field=field):
                with ZipFile(original / cd.WHEEL) as src, ZipFile(self.wheel, "w") as dst:
                    for info in src.infolist():
                        payload = src.read(info)
                        if info.filename.endswith("/METADATA"):
                            if field == "comment":
                                info.comment = b"token=synthetic"
                            if field == "extra":
                                info.extra = b"ux\x03\x00123"
                            if field == "symlink":
                                info.external_attr = 0o120777 << 16
                            if field == "metadata":
                                payload += b"Author: example\n"
                        if field == "source" and info.filename.endswith("/cli.py"):
                            payload += b'\nTOKEN = "synthetic"\n'
                        if field == "license" and info.filename.endswith("/licenses/LICENSE"):
                            payload = b"truncated"
                        dst.writestr(info, payload)
                self.rejected()
                if field == "metadata":
                    self.assertNotEqual(cd.digest(cd.normalize(self.wheel, cd.ROOT)), cd.APPROVED)
                else:
                    with self.assertRaises(cd.Failure):
                        cd.normalize(self.wheel, cd.ROOT)


if __name__ == "__main__":
    original, commit = Path(sys.argv[1]), sys.argv[2]
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CandidateTest)
    result = unittest.TextTestRunner().run(suite)
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 6 and not result.skipped else 1)
