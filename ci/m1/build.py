"""Deterministic private pure-Python wheel with an explicit resource allowlist."""
import argparse
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import tomllib
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import HERE, ROOT, clean, git, main, need, plain, sha

VERSION = "0.2.0.dev2"
WHEEL = f"swarmtrail-{VERSION}-py3-none-any.whl"
DIST = f"swarmtrail-{VERSION}.dist-info"
SCRIPTS = {"swarmtrail": "swarmtrail.__main__:main", "swarmtrail-m1": "swarmtrail.m1:main",
           "swarmtrail-mail": "swarmtrail.access.mail:main"}
FORBIDDEN = {"desk_agent.py", "origin_agent.py", "local_bridge.py", "review_bridge.py",
             "receiver.py", "receiver_endpoint.py", "receiver_import.py", "_receiver_lookup.py"}
ESSENTIAL = {"m1.py", "__init__.py", "__main__.py", "workflow.py", "assistant.py",
             "pi_runtime/lookup.mjs", "origin_runtime.py", "pi_receiver.py", "review.py",
             "receiver_agent.py", "_receiver_search.py", "access/server.py", "access/mailbox.py",
             "permissions.py", "_loopback_search.py", "access/mail.py"}


def manifest(*, preview=False):
    spec = tomllib.loads(plain(HERE, "package.toml").decode())
    need(spec["name"] == "swarmtrail" and spec["version"] == VERSION and spec["scripts"] == SCRIPTS
         and spec["requires_python"] == ">=3.11" and spec["dependencies"] == ["aiohttp>=3.14.5,<4"],
         "package metadata")
    names = spec["files"]
    need(len(names) == len(set(names)) and ESSENTIAL <= set(names), "required runtime members")
    for name in names:
        need((re.fullmatch(r"(?:[a-z_][a-z_0-9]*/)*[a-z_][a-z_0-9]*\.py", name)
              or name == "pi_runtime/lookup.mjs")
             and not {"tests", "examples", "ci"}.intersection(Path(name).parts)
             and not name.endswith("_lab.py") and Path(name).name not in FORBIDDEN, "invalid member")
    need(spec["finalized"] is (not preview), "wrong candidate or release mode")
    need(any("restricted" in Path(s).parts for s in names), "restricted package pending")
    return names


def archive(files):
    result = io.BytesIO()
    with ZipFile(result, "w") as wheel:
        for name, data in sorted(files.items()):
            member = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            wheel.writestr(member, data)
    return result.getvalue()


def wheel_bytes(source, names):
    files = {"swarmtrail/" + name: plain(source, "src/swarmtrail/" + name) for name in names}
    files.update({
        DIST + "/METADATA": (
            f"Metadata-Version: 2.4\nName: swarmtrail\nVersion: {VERSION}\n"
            "Summary: Internal offline validation candidate\n"
            "License-Expression: MIT\nLicense-File: LICENSE\nRequires-Python: >=3.11\n"
            "Requires-Dist: aiohttp>=3.14.5,<4\n\n").encode(),
        DIST + "/licenses/LICENSE": plain(source, "LICENSE"),
        DIST + "/WHEEL": (b"Wheel-Version: 1.0\nGenerator: swarmtrail-offline\n"
                          b"Root-Is-Purelib: true\nTag: py3-none-any\n"),
        DIST + "/entry_points.txt": ("[console_scripts]\n" + "".join(
            f"{k} = {v}\n" for k, v in sorted(SCRIPTS.items()))).encode(),
        DIST + "/top_level.txt": b"swarmtrail\n",
    })
    record = io.StringIO()
    writer = csv.writer(record, lineterminator="\n")
    for name, data in sorted(files.items()):
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        writer.writerow([name, "sha256=" + digest, len(data)])
    writer.writerow([DIST + "/RECORD", "", ""])
    files[DIST + "/RECORD"] = record.getvalue().encode()
    return archive(files)


def inputs(commit, *, preview=False):
    names = manifest(preview=preview)
    tracked = set(git("ls-tree", "-r", "--name-only", commit, "src", "LICENSE").splitlines())
    need({"src/swarmtrail/" + n for n in names} <= tracked, "untracked member")
    need(git("rev-parse", commit + ":LICENSE") == "e852587e036bdd20c0b8cab1835d2b7494ee1e66",
         "MIT license")
    return wheel_bytes(ROOT, names)


def contents(commit, data):
    # This digest only identifies bytes in transit. Approval comes from a separate reviewer.
    meta = dict(source_commit=commit, version=VERSION, wheel=WHEEL, sha256=sha(data),
                scope="internal-offline", members_sha256=sha(plain(HERE, "package.toml")))
    return {WHEEL: data, "manifest.json": (json.dumps(meta, sort_keys=True) + "\n").encode(),
            "SHA256SUMS": f"{sha(data)}  {WHEEL}\n".encode(),
            "NOTES.txt": plain(HERE, "NOTES.txt")}


def verify(folder, expected):
    need(not folder.is_symlink() and {p.name for p in folder.iterdir()} == expected.keys(),
         "candidate directory")
    for name, data in expected.items():
        need(plain(folder, name) == data, "candidate mismatch")


def approved(folder, commit, pin, *, preview=False):
    need(pin and re.fullmatch("[0-9a-f]{64}", pin), "independent digest required")
    data = inputs(commit, preview=preview)
    need(sha(data) == pin, "review digest mismatch")
    verify(folder, contents(commit, data))


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("build", "verify"))
    p.add_argument("folder", type=Path)
    p.add_argument("--review-sha256")
    p.add_argument("--commit")
    p.add_argument("--preview", action="store_true", help="unreleased, local development build only")
    args = p.parse_args()
    commit = clean(preview=args.preview)
    folder = args.folder.absolute()
    need(not folder.resolve().is_relative_to(ROOT), "output must be outside checkout")
    if args.mode == "verify":
        need(args.commit == commit, "independent source pin")
        approved(folder, commit, args.review_sha256, preview=args.preview)
        print("CHECK pinned commit and exact wheel bytes only")
        return
    data = inputs(commit, preview=args.preview)
    files = contents(commit, data)
    folder.mkdir(mode=0o700)
    try:
        for name, value in files.items():
            with (folder / name).open("xb") as stream:
                stream.write(value)
        verify(folder, files)
    except BaseException:
        for name in files:
            (folder / name).unlink(missing_ok=True)
        folder.rmdir()
        raise
    print("UNREVIEWED transport digest", sha(data), commit)


if __name__ == "__main__":
    main(cli)
