"""One offline pre-review build. No approval, installation or role execution."""
import argparse
import ast
import base64
import csv
import io
import json
from pathlib import Path
import sys
import tomllib
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build
import cases
from common import HERE, ROOT, clean, git, main, need, obj, plain, sha
from probes.first import FILES, MODES

MERGED = "ce18014327a5bd6693cd8a6415e577cb1aec0c53"
RUNTIME = "7e30ac27c4773e26064485c41bb1b84d9c87bb1540a17524b2d66b48e8a08fce"
PREVIOUS = "2fde514191663506b05a6d21ec93512d7627a2e248be2dd02fac7a7b79e2b807"
CONTROL = "20694346caf04df0d9a7688c59890b48e4854ffc45289e33c761f40796f5a5f4"
SUITES = {"tests/pi_bridge/test_foreground.py": 5, "tests/address/test_address.py": 8,
          "tests/test_codex_history.py": 10, "tests/origin/test_m1_entry.py": 7,
          "tests/origin/test_review_poll.py": 5, "tests/pi_bridge/test_serial.py": 5,
          "tests/pi_bridge/test_first_stage.py": 11}
FRONT = ("assistant_front.py", "snapshot_front.py", "ORIGIN.md", "OPERATE.md")
CHECKS = ("check_front.py", "check_snapshot.py", "verify.py")
KIT = "mac-checks.zip"
ADDED = {"restricted/series.py", "restricted/_series_gateway.py"}


def pinned(tree, path, digest):
    raw = plain(tree, path)
    need(sha(raw) == digest, "lock mismatch")
    lines = [line.split("  ") for line in raw.decode().splitlines()]
    result = {n: h for h, n in lines}
    need(len(lines) == len(result) and list(result) == sorted(result), "ambiguous lock")
    return result


def approved_paths(tree):
    current = pinned(tree, "ci/m1/first/runtime.sha256", RUNTIME)
    previous = pinned(tree, "ci/m1/static-runtime.sha256", PREVIOUS)
    need(len(previous) == 42 and len(current) == 44 and previous.keys() < current.keys()
         and {n[11:] for n in current.keys()-previous.keys()} == ADDED
         and {n[11:] for n in previous if current[n] != previous[n]} ==
         {"m1.py", "workflow.py", "restricted/gateway.py"}, "source delta")
    spec = tomllib.loads(plain(tree, "ci/m1/package.toml").decode())
    names = spec.pop("files")
    need(spec == dict(name="swarmtrail", version=build.VERSION, requires_python=">=3.11",
                      dependencies=["aiohttp>=3.14.5,<4"], scripts=build.SCRIPTS, finalized=False)
         and spec["finalized"] is False, "review metadata")
    need(len(names) == 44 and {"swarmtrail/"+n for n in names} == current.keys()
         and build.ESSENTIAL <= set(names), "package members")
    for n, h in current.items():
        need(sha(plain(tree, "src/"+n)) == h, "runtime hash")
    return names


def guard(tree):
    need(git("show", "-s", "--format=%P", "HEAD", cwd=tree) == MERGED and
         git("rev-parse", MERGED+"^{tree}", cwd=tree) == "fede259a78c16beeed703375dae43fc983c5f5c6"
         and not git("remote", cwd=tree), "exact integrated parent, no remote")
    delta = git("diff", "--name-only", MERGED, "HEAD", cwd=tree).splitlines()
    need(delta and all(p.startswith("ci/m1/") for p in delta), "non-CI change")
    need(not git("status", "--porcelain", "--ignored", "--untracked-files=all", cwd=tree),
         "dirty or extra files")
    paths = pinned(tree, "ci/m1/first/inputs.sha256", CONTROL)
    tracked = git("ls-tree", "-r", "--name-only", "HEAD", "--", "tests", "front", "ci",
                  "protocol", "examples", ".github", "LICENSE", "pyproject.toml", cwd=tree)
    need(set(tracked.splitlines()) == paths.keys() | {"ci/m1/first/inputs.sha256",
         "ci/m1/reviewkit.py"}, "unexpected validation member")
    for n, h in paths.items():
        need(sha(plain(tree, n)) == h, "unexpected validation bytes")
    names = approved_paths(tree)
    source = git("ls-tree", "-r", "--name-only", "HEAD", "--", "src", cwd=tree)
    need(set(source.splitlines()) == {"src/swarmtrail/"+n for n in
         set(names) | build.FORBIDDEN | {"_review_lab.py"}}, "untracked scope")
    need(git("rev-parse", "HEAD:LICENSE", cwd=tree) == "e852587e036bdd20c0b8cab1835d2b7494ee1e66",
         "MIT license")
    required = cases.inventory()
    cases.preflight(tree, required)
    need((len(required), sum(map(len, required.values()))) == (34, 299), "suite scope")
    for n, count in SUITES.items():
        need(len(required[n]) == count, "missing suite")
    checks = obj(plain(tree, "ci/m1/first/front.json"))
    for n, count in zip(CHECKS, (38, 11)):
        need(len(checks[n]) == count and sorted(cases.names(plain(tree,"front/checks/"+n)))
             == checks[n], "front methods")
    catalog = obj(plain(tree,"ci/m1/extra.json"))["suites"]
    need(catalog == {n:required[n] for n in SUITES}, "catalog mismatch")
    spec = obj(plain(tree, "ci/m1/extra.json"))["installed"]["darwin"]
    need(spec == dict(sha256=sha(plain(tree,"ci/m1/probes/first.py")),
                      stages=list(MODES), enabled=False), "probe or stages")
    return names


def verify_wheel(raw, files, root):
    with ZipFile(io.BytesIO(raw)) as z:
        names = z.namelist()
        record = build.DIST+"/RECORD"
        meta = {build.DIST+"/"+n for n in ("METADATA","WHEEL","entry_points.txt","licenses/LICENSE",
                                          "top_level.txt","RECORD")}
        need(len(names) == 50 and names == sorted(meta | {"swarmtrail/"+n for n in files})
             and not z.comment, "wheel inventory")
        rows = list(csv.reader(io.StringIO(z.read(record).decode())))
        need(len(rows) == 50 and [r[0] for r in rows] == sorted(set(names)-{record})+[record]
             and rows[-1] == [record,"",""], "RECORD inventory")
        for n, digest, size in rows:
            info = z.getinfo(n)
            need(info.external_attr == 0o100644 << 16 and info.date_time == (1980,1,1,0,0,0)
                 and not info.extra and not info.comment and info.compress_type == 0, "wheel header")
            data = z.read(n)
            if n != record:
                value = base64.urlsafe_b64encode(bytes.fromhex(sha(data))).decode().rstrip("=")
                need(digest == "sha256="+value and size == str(len(data)), "RECORD bytes")
            if n.startswith("swarmtrail/"):
                need(data == plain(root,"src/"+n), "runtime provenance")
            if n.endswith(".py"):
                compile(data, n, "exec")
        need(z.read(build.DIST+"/licenses/LICENSE") == plain(root,"LICENSE"), "MIT source")
    need(raw == build.wheel_bytes(root, files), "noncanonical wheel")


def outputs(commit):
    need(clean() == commit, "build identity")
    files = guard(ROOT)
    raw = build.wheel_bytes(ROOT, files)
    verify_wheel(raw, files, ROOT)
    product = build.contents(commit, raw)
    checks = {n: plain(ROOT,"tests/pi_bridge/"+n) for n in FILES}
    need("withdraw_roles.py" not in checks and len(checks) == 11, "sealed material")
    return {"preview/"+k: v for k,v in product.items()} | {
        KIT: build.archive(checks),
        "front.zip": build.archive({n: plain(ROOT,"front/"+n) for n in FRONT}),
        "front-checks.zip": build.archive({"checks/"+n: plain(ROOT,"front/checks/"+n)
                                          for n in CHECKS})}


def verify(folder, contents):
    need(not folder.is_symlink() and folder.is_dir()
         and {p.relative_to(folder).as_posix() for p in folder.rglob("*")}
         == contents.keys() | {"preview"}, "review folder")
    for name, expected in contents.items():
        need(plain(folder,name) == expected, "review artifact mismatch")


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["build", "verify"])
    p.add_argument("folder", type=Path)
    p.add_argument("--commit", required=True)
    args = p.parse_args()
    folder = args.folder.absolute()
    need(not folder.resolve().is_relative_to(ROOT.resolve()), "outside checkout required")
    files = outputs(args.commit)
    if args.mode == "build":
        folder.mkdir(mode=0o700)
        (folder/"preview").mkdir(mode=0o700)
        for name, raw in files.items():
            with (folder/name).open("xb") as f:
                f.write(raw)
    verify(folder,files)
    print("PRE-REVIEW ONLY", args.commit, sha(files["preview/"+build.WHEEL]), "RECORD 50/50")


if __name__ == "__main__":
    main(cli)
