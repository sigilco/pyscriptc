#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regenerate apps/web/src/data/examples.json for the /examples page.

Every command line, output and lane label in the data file is produced by
actually invoking the in-tree compiler (`python -m pyscriptc`, run under
`uv run` from the repository root) and running the emitted binary. Nothing
is typed in by hand: an example that fails to compile or run is written
with `output: null` and a `note` saying so, and the page renders that note
instead of inventing output.

Usage, from the repository root:

    uv run python apps/web/scripts/gen_examples_data.py

The Flask card is the one island example. Its binary needs Flask importable
at run time, so the script provisions a small venv under
~/.cache/pyscriptc/examples-flaskenv (created once, reused after that) and
probes GET / and GET /health for real.
"""

import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
OUT = REPO / "apps" / "web" / "src" / "data" / "examples.json"
FLASK_ENV = Path.home() / ".cache" / "pyscriptc" / "examples-flaskenv"


def pysc_compile(source: str, out: Path, extra: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            source,
            *extra,
            "--emit",
            "bin",
            "-o",
            str(out),
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
    )


def run_binary(binary: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(binary)],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )


def excerpt_of(path: str, start: str, end: str | None = None) -> str:
    """Slice a verbatim excerpt out of a repo file, bounded by line prefixes."""
    lines = (REPO / path).read_text().splitlines(keepends=True)
    begin = next(i for i, line in enumerate(lines) if line.lstrip().startswith(start))
    stop = len(lines)
    if end is not None:
        stop = next(i for i, line in enumerate(lines) if i > begin and line.lstrip().startswith(end))
    return "".join(lines[begin:stop]).rstrip("\n")


def base_entry(spec: dict) -> dict:
    return {
        "id": spec["id"],
        "title": spec["title"],
        "description": spec["description"],
        "category": spec["category"],
        "lane": spec["lane"],
        "source": spec["source"],
        "excerpt": excerpt_of(spec["excerpt_source"], spec["excerpt_start"], spec.get("excerpt_end")),
        "command": shlex.join(
            [
                "pyscriptc",
                "compile",
                spec["compile_source"],
                *spec["compile_args"],
                "--emit",
                "bin",
                "-o",
                spec["binary"],
            ]
        ),
        "run": spec["run"],
    }


def compile_and_run(spec: dict) -> dict:
    """Compile `spec["compile_source"]` to a temp binary and run it once."""
    entry = base_entry(spec)
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / spec["binary"]
        proc = pysc_compile(spec["compile_source"], binary, spec["compile_args"])
        if proc.returncode != 0:
            entry["output"] = None
            entry["note"] = "This example does not compile today; the compiler reports:\n" + (
                proc.stderr.strip() or proc.stdout.strip()
            )
            return entry
        ran = run_binary(binary)
        if ran.returncode != 0:
            entry["output"] = None
            entry["note"] = f"The binary exited {ran.returncode}; stderr:\n" + (ran.stderr.strip() or "(empty)")
            return entry
        entry["output"] = ran.stdout
        return entry


def flask_example(spec: dict) -> dict:
    """Compile the Flask island app and probe it over HTTP for real."""
    entry = base_entry(spec)
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / spec["binary"]
        proc = pysc_compile(spec["compile_source"], binary, spec["compile_args"])
        if proc.returncode != 0:
            entry["output"] = None
            entry["note"] = "This example does not compile today; the compiler reports:\n" + (
                proc.stderr.strip() or proc.stdout.strip()
            )
            return entry

        site_packages = ensure_flask_env()
        if site_packages is None:
            entry["output"] = None
            entry["note"] = (
                "The island binary compiled, but this machine has no Flask "
                "environment to run it against, so no output was captured."
            )
            return entry

        env = {
            "VIRTUAL_ENV": str(FLASK_ENV),
            "PYTHONPATH": site_packages,
            "PATH": "/usr/bin:/bin:/usr/local/bin",
        }
        server = subprocess.Popen(
            [str(binary)],
            cwd=tmp,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            transcript = []
            for route in ["/", "/health"]:
                body = wait_http(f"http://127.0.0.1:8080{route}")
                transcript.append(f"$ curl http://127.0.0.1:8080{route}\n{body}")
            entry["output"] = "\n".join(transcript)
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
        entry["note"] = (
            "Island lane: Flask runs inside the embedded Python runtime. The binary "
            "needs Flask importable at run time (PYTHONPATH or a venv with "
            "Flask installed)."
        )
        return entry


def ensure_flask_env() -> str | None:
    """Provision a throwaway venv with Flask; return its site-packages."""
    site_packages = FLASK_ENV / "lib" / "python3.14" / "site-packages"
    if (site_packages / "flask").is_dir():
        return str(site_packages)
    if shutil.which("uv") is None:
        return None
    FLASK_ENV.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["uv", "venv", str(FLASK_ENV), "--python", "3.14"],
        check=False,
        capture_output=True,
    )
    subprocess.run(
        ["uv", "pip", "install", "--python", str(FLASK_ENV / "bin" / "python"), "flask"],
        check=False,
        capture_output=True,
    )
    return str(site_packages) if (site_packages / "flask").is_dir() else None


def wait_http(url: str, timeout: float = 20.0) -> str:
    deadline = time.time() + timeout
    last: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                return resp.read().decode().rstrip("\n")
        except Exception as exc:  # probe loop: any failure retries until the deadline
            last = exc
            time.sleep(0.4)
    raise RuntimeError(f"GET {url} did not answer: {last}")


SPECS = [
    {
        "id": "log-pipeline",
        "title": "Access-log report",
        "description": "Parse a CSV of requests, group by status and path, and print p50 to p99 latency as JSON.",
        "category": "data-jobs",
        "lane": "native",
        "source": "examples/log_pipeline.py",
        "excerpt_source": "examples/log_pipeline.py",
        "excerpt_start": "def calc_percentile",
        "excerpt_end": "def process_pipeline",
        "compile_source": "examples/log_pipeline.py",
        "binary": "pipeline",
        "run": "./pipeline",
        "compile_args": ["--call", "pipeline", "--args", '["examples/access_logs.csv"]'],
    },
    {
        "id": "request-filter",
        "title": "Edge request filter",
        "description": "A proxy hook: admit only successful GETs under /api from one JSON record.",
        "category": "services",
        "lane": "native",
        "source": "examples/access_log.py",
        "excerpt_source": "examples/access_log.py",
        "excerpt_start": "def admit",
        "compile_source": "examples/access_log.py",
        "binary": "admit",
        "run": "./admit",
        "compile_args": [
            "--call",
            "admit",
            "--args",
            '["{\\"method\\":\\"GET\\",\\"path\\":\\"/api/health\\",\\"status\\":\\"200\\"}"]',
        ],
    },
    {
        "id": "release-stamp",
        "title": "Release window stamp",
        "description": "A CI step: add days to an ISO date, write it to a file, and print what was written.",
        "category": "ci-steps",
        "lane": "native",
        "source": "examples/release_note.py",
        "excerpt_source": "examples/release_note.py",
        "excerpt_start": "def stamp",
        "compile_source": "examples/release_note.py",
        "binary": "stamp",
        "run": "./stamp",
        "compile_args": [
            "--call",
            "stamp",
            "--args",
            '["2026-12-05", 14, "/tmp/pyscriptc-release-window.txt"]',
        ],
    },
    {
        "id": "request-id",
        "title": "Request ID from a log line",
        "description": "Pull the first integer token out of a log line.",
        "category": "command-line",
        "lane": "native",
        "source": "examples/request_id.py",
        "excerpt_source": "examples/request_id.py",
        "excerpt_start": "def request_id",
        "compile_source": "examples/request_id.py",
        "binary": "reqid",
        "run": "./reqid",
        "compile_args": [
            "--call",
            "request_id",
            "--args",
            '["id=88421 status=500"]',
        ],
    },
    {
        "id": "record-fingerprint",
        "title": "Record fingerprint",
        "description": "Hash a two-integer record after a base64 round trip.",
        "category": "data-jobs",
        "lane": "native",
        "source": "examples/blob_digest.py",
        "excerpt_source": "examples/blob_digest.py",
        "excerpt_start": "def fingerprint",
        "compile_source": "examples/blob_digest.py",
        "binary": "fp",
        "run": "./fp",
        "compile_args": ["--call", "fingerprint", "--args", "[1, 2]"],
    },
    {
        "id": "word-count",
        "title": "Word count tool",
        "description": "A two-module program built from a directory: count the words, print the most frequent.",
        "category": "command-line",
        "lane": "native",
        "source": "examples/wordcount/",
        "excerpt_source": "examples/wordcount/__main__.py",
        "excerpt_start": "import tally",
        "compile_source": "examples/wordcount",
        "binary": "wordcount",
        "run": "./wordcount",
        "compile_args": [],
    },
    {
        "id": "flask-service",
        "title": "Flask service",
        "description": "A web app behind one command; the island lane needs Python and Flask at run time.",
        "category": "services",
        "lane": "island",
        "source": "examples/web/flask_app.py",
        "excerpt_source": "examples/web/flask_app.py",
        "excerpt_start": "@app.route",
        "excerpt_end": 'if __name__ == "__main__":',
        "compile_source": "examples/web/flask_app.py",
        "binary": "flaskapp",
        "run": "./flaskapp",
        "compile_args": ["--island", "--embed-python", "host", "--allow-host-libpython"],
        "island": True,
    },
]


def main() -> int:
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout.strip()
    examples = []
    for spec in SPECS:
        if spec.get("island"):
            examples.append(flask_example(spec))
        else:
            examples.append(compile_and_run(spec))

    document = {
        "schema": "examples/1",
        "generated": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "commit": commit,
        "categories": ["data-jobs", "command-line", "ci-steps", "services"],
        "examples": examples,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(document, indent=2) + "\n")
    for entry in examples:
        status = "ok" if entry.get("output") is not None else "NO OUTPUT"
        print(f"{entry['id']}: {status}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
