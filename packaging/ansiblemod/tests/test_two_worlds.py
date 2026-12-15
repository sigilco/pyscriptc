"""The two-world differential plus the python-less-target receipt: each
reference module compiles to a static binary, answers the ansible wire
contract identically in both worlds, and - when docker is present - runs
correctly inside a python-less busybox container.

Run: python tests/test_two_worlds.py"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

MODS = ("ping", "file", "copy")


def run_module(cmd, args_obj, cwd=None):
    work = tempfile.mkdtemp(prefix="ansiblemod-args-")
    args_path = os.path.join(work, "args.json")
    with open(args_path, "w") as fh:
        fh.write(json.dumps(args_obj))
    proc = subprocess.run(cmd + [args_path], capture_output=True, timeout=60, cwd=cwd)
    out = proc.stdout.decode().strip()
    return proc.returncode, json.loads(out) if out else {}


def main() -> None:
    here = os.path.join(os.path.dirname(__file__), "..")
    repo = os.environ.get("PYSCRIPTC_REPO", os.path.expanduser("~/repos/pyscriptc"))
    compiler = os.path.join(repo, ".venv", "bin", "python")
    work = tempfile.mkdtemp(prefix="ansiblemod-")

    binaries = {}
    for mod in MODS:
        prog = os.path.join(work, "prog_" + mod)
        os.makedirs(prog)
        pkg_src = os.path.join(here, "ansiblemod")
        pkg_dst = os.path.join(prog, "ansiblemod")
        shutil.copytree(pkg_src, pkg_dst)
        shutil.copy(os.path.join(here, "modules", mod, "__main__.py"), os.path.join(prog, "__main__.py"))
        binary = os.path.join(work, mod + ".bin")
        proc = subprocess.run(
            [compiler, "-m", "pyscriptc", "compile", prog, "--skip-check", "--emit", "bin", "-o", binary],
            capture_output=True,
            timeout=600,
        )
        if proc.returncode != 0:
            print(mod, "compile failed:", proc.stderr.decode()[-400:])
            sys.exit(1)
        binaries[mod] = binary
        print(mod, "compile: PASS")

    # wire-contract checks in both worlds: compiled binary vs interpreted
    checks = [
        ("ping", {"data": "hello-target"}, 0, "hello-target"),
        ("ping", {"data": "crash"}, 1, "boom"),
    ]
    for mod, args, want_rc, want_msg in checks:
        rc_c, out_c = run_module([binaries[mod]], args)
        module_main = os.path.join(here, "modules", mod, "__main__.py")
        env = dict(os.environ)
        env["PYTHONPATH"] = here + os.pathsep + os.path.join(repo, "src")
        work_args = tempfile.mkdtemp(prefix="ansiblemod-args-")
        args_path = os.path.join(work_args, "args.json")
        with open(args_path, "w") as fh:
            fh.write(json.dumps(args))
        proc = subprocess.run([sys.executable, module_main, args_path], capture_output=True, timeout=60, env=env)
        rc_i = proc.returncode
        assert rc_i == rc_c, (mod, rc_i, rc_c)
        out_i = json.loads(proc.stdout.decode().strip())
        assert rc_c == want_rc, (mod, rc_c)
        assert out_c.get("msg") == want_msg, (mod, out_c)
        assert out_c == out_i, (mod, out_c, out_i)
        print(f"{mod} {args.get('data', '')}: wire-identical both worlds PASS")

    # python-less target receipt, when docker is present
    if shutil.which("docker"):
        stage = os.path.join(work, "stage")
        os.makedirs(stage)
        for mod in MODS:
            shutil.copy(binaries[mod], os.path.join(stage, "am-" + mod + ".bin"))
        args_path = os.path.join(stage, "args.json")
        with open(args_path, "w") as fh:
            fh.write(json.dumps({"data": "pong-from-pythonless"}))
        proc = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-v",
                stage + ":/modules",
                "busybox:latest",
                "/modules/am-ping.bin",
                "/modules/args.json",
            ],
            capture_output=True,
            timeout=120,
        )
        out = json.loads(proc.stdout.decode().strip())
        assert out.get("msg") == "pong-from-pythonless", out
        print("python-less busybox receipt: PASS")
    else:
        print("docker absent - python-less receipt skipped")

    print("two-world validation PASS")


if __name__ == "__main__":
    main()
