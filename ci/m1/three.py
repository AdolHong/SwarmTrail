"""One offline pre-review build. No approval, installation or role execution."""
import argparse
from pathlib import Path
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build
import reviewkit
import cases
from common import HERE, ROOT, clean, git, main, need, obj, plain, sha
from probes.first import FILES, MODES

MERGED = "dc3af5b23a55bb7c07dd71f73d2f365e3497b6d3"
BASELINE = "9f8ed5bbd8aee26beaf328b407debfef48f95279"
WIRE = "5080d777c03e9896fa67d9555c7294b6a116e7caf99bad10848c49a7a094272b"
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
    proposed = pinned(tree, "ci/m1/wire.sha256", WIRE)
    changes = {"swarmtrail/"+n for n in (
        "_receiver_search.py", "m1.py", "origin_runtime.py", "pi_runtime/runner.py")}
    need(proposed.keys() == current.keys() and
         {n for n in current if current[n] != proposed[n]} == changes, "wire runtime delta")
    need(set(git("diff", "--name-only", BASELINE, MERGED, cwd=tree).splitlines())
         == {"src/"+n for n in changes}, "wire paths")
    current = proposed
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
         git("rev-parse", MERGED+"^{tree}", cwd=tree) == "1219b132cd3b7676175a0af46ec988d8853f4b72"
         and not git("remote", cwd=tree), "exact integrated parent, no remote")
    delta = git("diff", "--name-only", MERGED, "HEAD", cwd=tree).splitlines()
    added = {"ci/m1/three.py", "ci/m1/wire.sha256"}
    need(set(delta) == added and git("show", "-s", "--format=%P", MERGED, cwd=tree)
         == BASELINE, "unexpected CI or parent")
    need(sha(plain(tree, "ci/m1/reviewkit.py")) ==
         "c27c10deafa68b3baab655e4d5f1bf8f7a9b0f22720271f134d85614984b4f4b", "original validator")
    need(not git("status", "--porcelain", "--ignored", "--untracked-files=all", cwd=tree),
         "dirty or extra files")
    paths = pinned(tree, "ci/m1/first/inputs.sha256", CONTROL)
    tracked = git("ls-tree", "-r", "--name-only", "HEAD", "--", "tests", "front", "ci",
                  "protocol", "examples", ".github", "LICENSE", "pyproject.toml", cwd=tree)
    need(set(tracked.splitlines()) == paths.keys() | added | {"ci/m1/first/inputs.sha256",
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


def outputs(commit):
    need(clean() == commit, "build identity")
    files = guard(ROOT)
    raw = build.wheel_bytes(ROOT, files)
    reviewkit.verify_wheel(raw, files, ROOT)
    product = build.contents(commit, raw)
    checks = {n: plain(ROOT,"tests/pi_bridge/"+n) for n in FILES}
    need("withdraw_roles.py" not in checks and len(checks) == 11, "sealed material")
    return {"preview/"+k: v for k,v in product.items()} | {
        KIT: build.archive(checks),
        "front.zip": build.archive({n: plain(ROOT,"front/"+n) for n in FRONT}),
        "front-checks.zip": build.archive({"checks/"+n: plain(ROOT,"front/checks/"+n)
                                          for n in CHECKS})}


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
    reviewkit.verify(folder,files)
    print("PRE-REVIEW ONLY", args.commit, sha(files["preview/"+build.WHEEL]), "RECORD 50/50")


if __name__ == "__main__":
    main(cli)
