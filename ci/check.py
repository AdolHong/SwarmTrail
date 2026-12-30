"""Offline checks. Invoke from a checkout with python3 -I ci/check.py MODE."""

import argparse
import json
import os
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UV = ("uv", "--offline", "--no-config", "--no-python-downloads")
CASES = ("roundtrip", "impersonation", "forbidden-read", "revoke")
# Per-file floors prevent an empty or truncated suite from hiding in a larger run.
REQUIRED = {
    "protocol/check_schema.py": 3,
    "protocol/test_contract.py": 6,
    "acceptance/test_runner.py": 10,
    "acceptance/test_gateway.py": 8,
    "acceptance/test_identity.py": 5,
    "acceptance/test_managed.py": 1,
    "acceptance/test_grants.py": 4,
    "acceptance/test_policy.py": 5,
    "acceptance/test_delivery.py": 8,
    "acceptance/test_history.py": 6,
    "storage/test_storage.py": 11,
    "cli/test_cli.py": 13,
}


def require(condition, reason):
    if not condition:
        raise SystemExit(f"FAIL {reason}")


def account(output):
    try:
        failed = json.loads(output.decode().splitlines()[-1])["failed"]
        return [line for line in failed if isinstance(line, str)]
    except (ValueError, LookupError, TypeError):
        return ["no account of the failure"]


def run(label, *args, env, cwd):
    # Keep raw diagnostics (including unittest assertion values) out of shared logs.
    # A failed suite hands over its own redacted account, see ci/suite.py. Nothing else of its output is shown.
    with subprocess.Popen(
        args, cwd=cwd, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    ) as process:
        try:
            output, _ = process.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            raise SystemExit(f"FAIL {label} (timeout)") from None
    if process.returncode and "ci/suite.py" in args:
        for line in account(output):
            print(line, flush=True)
    require(process.returncode == 0, f"{label} (exit {process.returncode})")
    return output.decode().strip()


def prepare(work, version):
    # Resolve only the local interpreter and cache before switching to a fresh HOME.
    env = {key: os.environ[key] for key in (
        "PATH", "HOME", "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR", "XDG_CACHE_HOME",
    ) if key in os.environ}
    interpreter = run("find Python", *UV, "python", "find", "--system", version,
                      env=env, cwd=work)
    cache = run("find uv cache", *UV, "cache", "dir", env=env, cwd=work)
    env = {
        "HOME": str(work), "TMPDIR": str(work), "PATH": os.environ["PATH"],
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "UV_CACHE_DIR": cache,
        "UV_OFFLINE": "1", "PIP_NO_INDEX": "1",
    }
    venv = work / "venv"
    python = venv / "bin/python"
    run("create venv", *UV, "venv", "--python", interpreter, venv, env=env, cwd=work)
    env["PATH"] = f"{venv}/bin:{env['PATH']}"
    env["VIRTUAL_ENV"] = str(venv)
    run("offline dependencies (check uv cache)", *UV, "pip", "install", "--python",
        python, "--only-binary", ":all:", "--link-mode", "copy", "-r",
        ROOT / "ci/requirements.txt", env=env, cwd=work)
    return python, env


def snapshot(tree):
    tree.mkdir()
    for name in ("pyproject.toml", "LICENSE"):
        shutil.copyfile(ROOT / name, tree / name)
    for folder in ("src", "protocol", "tests", "ci"):
        for source in (ROOT / folder).rglob("*"):
            if source.suffix not in {".py", ".json"}:
                continue
            require(not source.is_symlink(), "unexpected input symlink")
            target = tree / source.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            if target.suffix == ".py":
                lines = target.read_text(encoding="utf-8").splitlines()
                require(all(line.rstrip() == line for line in lines),
                        f"trailing whitespace in {target.relative_to(tree)}")
    for name in ("protocol/m0.schema.json", "protocol/probe.py", "tests/acceptance/run.py",
                 "tests/acceptance/replay.py", "tests/acceptance/scenarios.py", "ci/suite.py",
                 "ci/required.json"):
        require((tree / name).is_file() and (tree / name).stat().st_size, f"missing {name}")
    for name in CASES:
        require((tree / f"protocol/fixtures/{name}.json").is_file(), f"missing fixture {name}")
    required = json.loads((tree / "ci/required.json").read_text(encoding="utf-8"))
    require(required.keys() == REQUIRED.keys(), "required suite manifest mismatch")
    for name, minimum in REQUIRED.items():
        require((tree / "tests" / name).is_file(), f"missing tests/{name}")
        require(len(required[name]) >= minimum, f"incomplete required cases for {name}")
    return required


def check(work, options):
    tree = work / "project"
    required = snapshot(tree)
    python, env = prepare(work, options.python)

    def command(label, *args):
        return run(label, *args, cwd=tree, env=env)

    command("static checks", python, "-Werror::SyntaxWarning", "-m", "compileall", "-q", "-f",
            "ci", "protocol", "src", "tests")
    require(not command("indentation", python, "-m", "tabnanny", "ci", "protocol", "src", "tests"),
            "ambiguous indentation")
    print("PASS static checks", flush=True)

    command("wheel build", *UV, "build", "--python", python, "--no-build-isolation", "--wheel")
    wheels = list((tree / "dist").glob("swarmtrail-*.whl"))
    require(len(wheels) == 1, "expected one wheel")
    command("wheel install", *UV, "pip", "install", "--python", python, "--no-index",
            "--no-deps", wheels[0])
    command("dependencies", *UV, "pip", "check", "--python", python)
    cli = python.with_name("swarmtrail")
    require("gateway" in command("installed CLI", cli, "--help"), "installed CLI help")
    print("PASS wheel build, install and CLI", flush=True)

    probe = json.loads(command("protocol probe", python, "protocol/probe.py"))
    require(probe["passed"] == ["socket_mode_0600", "duplicate_bind_refused", "unix_http",
                                "sqlite_reopen"], "incomplete protocol probe")
    print(f"PASS Unix HTTP and SQLite probe ({probe['os']}, Python {probe['python']}, "
          f"SQLite {probe['sqlite']}, aiohttp {probe['aiohttp']})", flush=True)
    tests = tree / "tests"
    suites = {p.relative_to(tests).as_posix() for p in tests.rglob("*.py")
              if p.name.startswith("test") or p.name.endswith("_test.py")}
    total = 0
    for name in [*REQUIRED, *sorted(suites.difference(REQUIRED))]:
        cases = required.get(name, {})
        output = command(name, python, "-I", "ci/suite.py", tests / name, *cases)
        require(output, f"{name} missing results")
        passed = json.loads(output)
        require(isinstance(passed, dict) and passed, f"{name} empty suite")
        for case, checks in cases.items():
            require(case in passed, f"{name} missing {case}")
            require(any(key.startswith("assert") for key in passed[case]),
                    f"{name} {case} no unittest assertions")
            for check_name, minimum in checks.items():
                require(passed[case].get(check_name, 0) >= minimum,
                        f"{name} {case} incomplete {check_name}")
        total += len(passed)
        print(f"PASS {name} ({len(passed)})", flush=True)
    print(f"PASS {total} tests", flush=True)

    def scenarios(mode, *prefix):
        restart = "process" if mode == "gateway" else "simulated"
        for name in CASES:
            label = f"{mode} {name}"
            result = command(label, python, "tests/acceptance/run.py", "--case", name, mode, *prefix)
            expected = f"PASS {label}"
            if name == "roundtrip":
                expected += f" ({restart} restart)"
            require(result == expected, f"{label} missing result")
            print(expected, flush=True)

    scenarios("replay")
    if options.mode == "full":
        scenarios("gateway", "--", cli)
        print("PASS full automated checks.")
    else:
        print("PASS components only. NOT RUN: real Gateway scenarios.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("components", "full"))
    parser.add_argument("--python", default="3.11", help="local Python version for uv")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="st-ci-") as directory:
            check(Path(directory), args)
    except Exception as exc:
        raise SystemExit(f"FAIL CI setup or invalid output ({type(exc).__name__})") from None
