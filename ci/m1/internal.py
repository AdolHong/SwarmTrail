"""Mac 3.11 internal trial only. Never supplies an upstream runtime.json."""
import argparse
import base64
import csv
from email import message_from_bytes
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build
import install
import internal_probe
import reviewkit
from common import HERE, ROOT, clean, environment, main, need, obj, plain, run, sha

AUDIT = "60e5cfaa6e56a1ef888f4018641afb8d07df254152a172b79f82f105617a2c71"
LOCK = "47f1da0329afc6d77637714bb9b3508d38d5bfc33acf562c8e954fa4f75be926"
NATIVE = "cp311-cp311-macosx_11_0_arm64"


def inputs(audit):
    raw = audit.read_bytes()
    lock = plain(ROOT, "ci/requirements.txt")
    need(sha(raw) == AUDIT and sha(lock) == LOCK, "independent source evidence")
    need(sys.version_info[:3] == (3, 11, 11) and sys.implementation.name == "cpython"
         and sys.platform == "darwin" and sysconfig.get_platform() == "macosx-11.0-arm64"
         and sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode,
         "isolated Mac CPython 3.11.11 -ISB")
    rows = [s.split() for s in raw.decode().splitlines()]
    tools = {r[1]: r[2] for r in rows if r and r[0] == "tool"}
    for tool in ("python", "uv", "sandbox-exec"):
        path = sys.executable if tool == "python" else shutil.which(tool)
        need(path and sha(Path(path).read_bytes()) == tools[tool], "tool identity")
    versions = dict(re.findall(r"^([a-z0-9-]+)==(\S+)", lock.decode(), re.M))
    specs = {r[1]: r[2:] for r in rows if r and r[0] == "uv-extracted"}
    need(specs.keys() == install.RUNTIME and all(versions[k] == v[0] for k, v in specs.items()),
         "runtime closure")
    return specs


def record(files, path):
    rows = list(csv.reader(files[path].decode().splitlines()))
    need(len(rows) == len(files) and {r[0] for r in rows} == files.keys(), "RECORD inventory")
    for name, digest, size in rows:
        if name == path:
            need(not digest and not size, "RECORD self")
            continue
        value = base64.urlsafe_b64encode(bytes.fromhex(sha(files[name]))).decode().rstrip("=")
        need(digest == "sha256=" + value and size == str(len(files[name])), "RECORD bytes")


def payload(cache, package, spec):
    version, tag, count, size, digest = spec
    need(tag in ("py3-none-any", NATIVE), "platform tag")
    parent = cache / "wheels-v5/pypi" / package
    need(parent.resolve() == parent, "cache parent")
    source = (parent / f"{version}-{tag}").resolve(strict=True)
    need(source.parent == cache / "archive-v0" and source.is_dir(), "cache location")
    files = {}
    for p in source.rglob("*"):
        need(not p.is_symlink(), "linked payload")
        if not p.is_dir():
            need(p.is_file(), "irregular payload")
            files[p.relative_to(source).as_posix()] = p.read_bytes()
    manifest = {k: [len(v), sha(v)] for k, v in files.items()}
    need(len(files) == int(count) and sum(map(len, files.values())) == int(size)
         and sha(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()) == digest,
         "unapproved payload")
    stem = package.replace("-", "_") + "-" + version
    dist = stem + ".dist-info/"
    record(files, dist + "RECORD")
    meta = message_from_bytes(files[dist + "METADATA"])
    wheel = message_from_bytes(files[dist + "WHEEL"])
    need(meta["Name"].lower().replace("_", "-") == package and meta["Version"] == version
         and wheel.get_all("Tag") == [tag], "distribution identity")
    licenses = meta.get_all("License-File")
    need(licenses and all(files.get(dist + "licenses/" + name) for name in licenses),
         "license or notice")
    return f"{stem}-{tag}.whl", files


def validate_zip(raw, files):
    with ZipFile(io.BytesIO(raw)) as z:
        need(z.namelist() == sorted(files) and all(
            z.read(n) == files[n] and z.getinfo(n).external_attr >> 16 == 0o100644
            for n in files), "derived archive members")


def derive(cache, specs, stash):
    stash.mkdir()
    lines = []
    sources = {}
    for package, spec in sorted(specs.items()):
        name, files = payload(cache, package, spec)
        raw = build.archive(files)
        validate_zip(raw, files)
        (stash / name).write_bytes(raw)
        lines.append(f"{sha(raw)}  {name}\n")
        sources[name] = files
    return sources, "".join(lines).encode()


def verify_stash(stash, manifest, pin):
    need(pin == sha(manifest), "independent derived set digest")
    pins = {line.split()[1]: line.split()[0] for line in manifest.decode().splitlines()}
    need(len(pins) == 10 and {p.name for p in stash.iterdir()} == pins.keys()
         and all(sha(plain(stash, n)) == d for n, d in pins.items()), "derived set changed")


def installed_files(site, archives, app, wheel):
    expected = {}
    for files in archives.values():
        need(not files.keys() & expected.keys(), "overlapping distributions")
        expected.update(files)
    paths = set()
    for p in site.rglob("*"):
        need(not p.is_symlink(), "linked installation")
        if not p.is_dir():
            need(p.is_file() and p.stat().st_nlink == 1, "irregular installation")
            paths.add(p.relative_to(site).as_posix())
    generated = set()
    for files in archives.values():
        rec, = (path for path in files if path.endswith(".dist-info/RECORD"))
        prefix = rec[:-6]
        need(plain(site, prefix + "INSTALLER") == b"uv", "installer origin")
        added = {prefix + s for s in ("INSTALLER", "REQUESTED", "uv_cache.json")}
        scripts = ["idna"] if prefix.startswith("idna-") else []
        if prefix.startswith(app + "-"):
            scripts = [internal_probe.COMMAND] if app == internal_probe.NAME else list(build.SCRIPTS)
            added.add(prefix + "direct_url.json")
            source = obj(plain(site, prefix + "direct_url.json"))
            need(source["url"] == wheel.as_uri(), "local wheel origin")
        generated.update(added)
        names = files.keys() | added
        need(names <= paths, "missing installed member")
        actual = {k: (site / k).read_bytes() for k in names}
        need(all(actual[k] == data for k, data in files.items() if k != rec),
             "installed file changed")
        for script in scripts:
            binary = plain(site.parents[2] / "bin", script)
            need(binary.startswith(b"#!" + bytes(site.parents[2] / "bin/python") + b"\n"),
                 "console interpreter")
            actual["../../../bin/" + script] = binary
        record(actual, rec)
    need(paths == expected.keys() | generated, "unexpected installed members")


def trial(args, work, specs, cache):
    need(args.mode in ("derive","preflight"), "no product installation")
    env = environment(work)
    stash = work / "derived"
    sources, manifest = derive(cache, specs, stash)
    need(sha(manifest) == "9458c2b5d34b5599acdead823d24e14619f21a28c55b9f02327fe7c063fe36ab", "derived pin")
    if args.mode == "derive":
        print(manifest.decode(), end="")
        return
    application = args.mode in ("install", "rehearsal")
    if application:
        need(args.commit and args.folder and args.review_sha256 and args.derived_pin,
             "independent source, wheel and derived pins required")
        verify_stash(stash, manifest, args.derived_pin)
        need(clean() == args.commit, "source pin")
        need(args.kit and args.kit_pin, "separate validation materials required")
        if args.mode == "rehearsal":
            print("UNREVIEWED application rehearsal only")
            build.verify(args.folder, reviewkit.preview(args.commit))
        else:
            reviewkit.guard(ROOT)
            build.approved(args.folder, args.commit, args.review_sha256)
        reviewkit.stage(args.kit, work, args.kit_pin)
        spec = obj(plain(HERE, "extra.json"))["installed"].get("darwin")
        need(spec and spec["stages"] and sha(plain(HERE, "probes/darwin.py")) == spec["sha256"],
             "installed application driver pending")
        wheel = work / build.WHEEL
        wheel.write_bytes(plain(args.folder, build.WHEEL))
        need(sha(wheel.read_bytes()) == args.review_sha256, "changed wheel")
        app = "swarmtrail"
    else:
        print("PREFLIGHT ONLY synthetic application, derived archives pending independent review")
        internal_probe.negatives(stash, manifest, verify_stash, validate_zip, sources)
        wheel, app = internal_probe.package(work)
    with ZipFile(wheel) as z:
        appfiles = {n: z.read(n) for n in z.namelist()}
    record(appfiles, next(n for n in appfiles if n.endswith(".dist-info/RECORD")))
    versions = {n: s[0] for n, s in specs.items()}
    runtime = work / "runtime"
    python = runtime / "bin/python"
    site = runtime / "lib/python3.11/site-packages"
    run("empty runtime", Path(sys.executable).resolve(), "-ISB", "-m", "venv", "--without-pip", runtime,
        cwd=work, env=env)
    need(not list(site.iterdir()) and python.samefile(sys.executable), "unclean runtime")
    profile = ('(version 1)(allow default)(deny network*)(deny file-read* (subpath "/Users"))'
               '(allow file-read* (subpath ' + json.dumps(sys.base_prefix) + '))'
               '(deny file-write*)(allow file-write* (literal "/dev/null") (subpath '
               + json.dumps(str(work)) + '))')
    # uv canonicalizes this exact symlink. Permit stat only on its interpreter ancestors.
    ancestors = "".join("(literal " + json.dumps(str(p)) + ")" for p in
                        Path(sys.base_prefix).parents if p.is_relative_to("/Users"))
    sandbox = ("sandbox-exec", "-p", profile + "(allow file-read-metadata " + ancestors + ")")
    cmd = (*sandbox, *install.UV, "pip", "install", "--python", python, "--no-index",
           "--only-binary", ":all:", "--link-mode", "copy", "--find-links")
    if not application:
        internal_probe.unpacked(cmd, sources, work, env, wheel, site)
    verify_stash(stash, manifest, args.derived_pin if application else sha(manifest))
    run("isolated resolver", *cmd, stash, wheel, cwd=work, env=env)
    run("dependency check", *sandbox, *install.UV, "pip", "check", "--python", python,
        cwd=work, env=env)
    installed_files(site, {**sources, wheel.name: appfiles}, app, wheel)
    internal_probe.imports(work, env, python, versions, app, profile)
    print("CHECK empty runtime, offline resolution, installed files, licenses, 10 imports, 9 native")
    if application:
        def snapshot():
            return {p.relative_to(site): sha(p.read_bytes()) for p in site.rglob("*")
                    if p.is_file() and not p.relative_to(site).parts[0].startswith("swarmtrail")}
        before = snapshot()
        # Separate boundary test. The controller needs the validation-only
        # local_bridge fixture. Its sandboxed business child uses the wheel.
        output = run("address boundary", python, "-IB", ROOT / "tests/address/controlled.py",
                     cwd=work, env=env)
        need(output.strip() == b"substitution_forwarded=0 controlled_commits=1 intended_recipient=1 cleanup=ok",
             "address boundary evidence")
        print("CHECK source controller with installed address child", flush=True)
        if args.choose:
            from probes.darwin import verify
            # Only the receiver and its two origin input processes see their own
            # hidden input. Never copy prompts, answers or raw driver output to logs.
            raw = subprocess.check_output([python, "-ISB", "role_checks/check_role.py",
                                           "--installed", "choose"], cwd=work, env=env)
            verify(raw, "choose", True)
            print("CHECK installed choose, private terminal, fixed roles, verified pairs", flush=True)
        else:
            print("PENDING choose requires a separate private terminal run")
        install.installed(work, env, python, wheel, versions, "darwin")
        installed_files(site, sources, app, wheel)
        need(before == snapshot(), "dependency mutation after removal")
        print("CHECK retained all dependency files and records")
        print("CHECK installed Mac", *reviewkit.MODES, "Pi CLI, simulated model and origin RPC")
    else:
        internal_probe.exercise(work, env, python, site, sandbox)
    for name, spec in specs.items():
        key, files = payload(cache, name, spec)
        need(files == sources[key], "cache changed")
    print("CHECK source unchanged", args.mode, "Mac only. No upstream wheel proof.")


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["derive", "preflight", "rehearsal", "install"])
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--kit", type=Path)
    parser.add_argument("--kit-pin")
    parser.add_argument("--derived-pin")
    parser.add_argument("--review-sha256")
    parser.add_argument("--commit")
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--choose", action="store_true", help="include private terminal trial")
    args = parser.parse_args()
    need(args.mode in ("derive", "preflight"), "no application install or rehearsal")
    if args.choose:
        need(args.mode == "rehearsal" and sys.stdin.isatty() and sys.stderr.isatty(),
             "choose requires private terminal rehearsal")
    specs = inputs(args.audit)
    with tempfile.TemporaryDirectory(prefix="m1-", dir="/tmp") as folder:
        trial(args, Path(folder).resolve(), specs, args.cache.resolve(strict=True))


if __name__ == "__main__":
    main(cli)
