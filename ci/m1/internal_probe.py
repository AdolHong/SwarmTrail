"""Test-only synthetic package and isolated runtime checks. No M1 product build."""
import base64
import csv
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import tomllib

import build
import install
from common import HERE, ROOT, Rejected, need, obj, plain, run, sha

NAME = "st_internal_probe"
DIST = NAME + "-0.dist-info/"
COMMAND = "st-internal-probe"
LOOKUP = "dc185fba16d913e237f9c53768ce62a815af93bb51ad1664c66a84a72768a4dd"
PROGRAM = b"""import pathlib, subprocess, sys
def main():
    child = pathlib.Path(__file__).with_name('_receiver_search.py')
    assert child.resolve().is_relative_to(pathlib.Path(sys.prefix))
    return subprocess.call([sys.executable, '-ISB', child])
"""


def package(work):
    spec = tomllib.loads(plain(HERE, "package.toml").decode())
    need(spec["dependencies"] == ["aiohttp>=3.14.5,<4"], "trial dependency")
    child = plain(ROOT, "src/swarmtrail/_receiver_search.py")
    need(sha(child) == LOOKUP, "reviewed child")
    files = {
        NAME + "/__init__.py": PROGRAM,
        NAME + "/_receiver_search.py": child,
        DIST + "METADATA": ("Metadata-Version: 2.4\nName: st-internal-probe\nVersion: 0\n"
                            "Requires-Python: >=3.11\nRequires-Dist: "
                            + spec["dependencies"][0] + "\n\n").encode(),
        DIST + "licenses/LICENSE": plain(ROOT, "LICENSE"),
        DIST + "WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        DIST + "entry_points.txt": b"[console_scripts]\nst-internal-probe = st_internal_probe:main\n",
    }
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for name, raw in sorted(files.items()):
        digest = base64.urlsafe_b64encode(bytes.fromhex(sha(raw))).decode().rstrip("=")
        writer.writerow([name, "sha256=" + digest, len(raw)])
    writer.writerow([DIST + "RECORD", "", ""])
    files[DIST + "RECORD"] = buf.getvalue().encode()
    path = work / (NAME + "-0-py3-none-any.whl")
    path.write_bytes(build.archive(files))
    return path, NAME


def negatives(stash, manifest, verify, validate_zip, sources):
    def refuses(f, *args):
        try:
            f(*args)
        except Rejected:
            return
        raise Rejected("negative check did not fail")
    pin = sha(manifest)
    refuses(verify, stash, manifest, "0" * 64)
    extra = stash / "unapproved.whl"
    extra.write_bytes(b"extra")
    refuses(verify, stash, manifest, pin)
    extra.unlink()
    name, files = next(iter(sources.items()))
    path = stash / name
    original = path.read_bytes()
    path.write_bytes(build.archive(dict(list(files.items())[1:])))
    refuses(validate_zip, path.read_bytes(), files)
    refuses(verify, stash, manifest, pin)
    path.write_bytes(original)
    verify(stash, manifest, pin)
    print("CHECK rejected wrong pin, extra archive, removed member, changed archive")


def unpacked(cmd, sources, work, env, wheel, site):
    # A find-links directory of unpacked distributions supplies no archive candidates.
    folder = work / "unpacked"
    for name, files in sources.items():
        for path, raw in files.items():
            p = folder / name.removesuffix(".whl") / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(raw)
    result = subprocess.run([*cmd, folder, wheel], stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=30, env=env, cwd=work)
    need(result.returncode == 1 and b"aiohttp" in result.stderr and b"no solution" in result.stderr.lower()
         and not list(site.iterdir()), "unpacked resolution control")
    shutil.rmtree(folder)
    print("CHECK unpacked-only resolution refused, runtime still empty")


IMPORTS = """import sys, sysconfig, importlib, importlib.metadata as md, pathlib, json
P = pathlib.Path
site = P(sysconfig.get_path("purelib")).resolve()
assert sys.prefix != sys.base_prefix and site.is_relative_to(P.cwd() / "runtime")
expected = json.load(sys.stdin)
ds = list(md.distributions())
assert len(ds) == 11 and {d.metadata["Name"].lower().replace("_","-"): d.version for d in ds} == expected
assert all(d.locate_file("").resolve() == site for d in ds)
for n in expected:
    m = importlib.import_module(n.replace("-", "_"))
    assert P(m.__file__).resolve().is_relative_to(site)
native = list(site.rglob("*.so"))
assert len(native) == 9
for f in native:
    m = importlib.import_module(".".join((*f.relative_to(site).parts[:-1], f.name.split(".")[0])))
    assert P(m.__file__).samefile(f)
print("ok")
"""


def imports(work, env, python, versions, app, profile):
    expected = {**versions, app.replace("_", "-"): "0" if app == NAME else build.VERSION}
    output = run("isolated imports", "sandbox-exec", "-p", profile + "(deny process-fork)(deny file-write*)",
                 python, "-IBc", IMPORTS, stdin=json.dumps(expected).encode(), cwd=work, env=env)
    need(output == b"ok\n", "runtime import evidence")


def exercise(work, env, python, site, sandbox):
    data = work / "private"
    data.mkdir()
    row = dict(question="sample", scope="sample", version=1, choice="one", ref="local")
    contents = json.dumps([row]).encode()
    state = data / "records.json"
    state.write_bytes(contents)
    cli = python.with_name(COMMAND)
    need(cli.read_bytes().startswith(b"#!" + bytes(python) + b"\n"), "interpreter provenance")
    payload = json.dumps({"question": "sample", "scope": "sample"}).encode()
    lines = run("synthetic console and installed child", *sandbox, cli, cwd=data, env=env,
                stdin=payload + b"\ngo\n").splitlines()
    need(len(lines) == 2 and re.fullmatch(b"[0-9a-f]{32}", lines[0])
         and obj(lines[1]) == {"choice": "one", "ref": "local"}, "lookup evidence")
    run("remove synthetic package", *sandbox, *install.UV, "pip", "uninstall", "--python", python,
        NAME, cwd=work, env=env)
    need(not cli.exists() and not (site / NAME).exists() and not (site / DIST).exists()
         and state.read_bytes() == contents, "uninstall or data retention")
    print("CHECK synthetic console, installed lookup child, package removal, preserved fixture")
