// Regenerates src/data/editorPresets.json for the landing editor (slice 3,
// issue #1530). Each preset's source is compiled and run with the real
// pyscriptc CLI from the repo venv, and the transcripts are stored next to
// the shiki-highlighted source so the page ships real compiler output, not
// hand-written samples.
//
//   node scripts/editor-presets.mts
//
// Requires `uv sync` at the repo root (the script calls .venv/bin/pyscriptc).
import { spawnSync } from "node:child_process";
import { mkdtempSync, realpathSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { codeToHtml } from "shiki";

const here = dirname(fileURLToPath(import.meta.url));
const webRoot = resolve(here, "..");
const repoRoot = resolve(webRoot, "..", "..");
const compiler = join(repoRoot, ".venv", "bin", "pyscriptc");

type Tone = "cmd" | "hl" | "bad" | "warn" | "muted";
interface Line {
  text: string;
  tone?: Tone;
}
interface Preset {
  id: string;
  file: string;
  code: string;
  command: string;
  output: Line[];
  build: Line[];
  why: string;
}

const SOURCES: Record<string, { file: string; code: string }> = {
  classify: {
    file: "classify.py",
    code: `def classify(tag: str) -> str:
    match tag:
        case "stream":
            return "streaming"
        case "ping" | "pong":
            return "keepalive"
    return "unknown"

print(classify("pong"))
`,
  },
  transform: {
    file: "transform.py",
    code: `def transform(records: list[tuple[int, float]]) -> float:
    total = 0.0
    for idx, weight in records:
        total += (idx * 1.414213) * weight
    return total

records: list[tuple[int, float]] = []
i = 0
while i < 1_000_000:
    records.append((i, i * 0.001))
    i += 1
print(transform(records))
`,
  },
  fetch: {
    file: "fetch.py",
    code: `import http.client

def fetch(host: str, path: str) -> int:
    conn = http.client.HTTPConnection(host)
    conn.request("GET", path)
    return conn.getresponse().status
`,
  },
  flask: {
    file: "flask_app.py",
    code: `from flask import Flask

app = Flask(__name__)

@app.get("/health")
def health() -> str:
    return "ok"

app.run()
`,
  },
};

function run(args: string[], cwd: string): { status: number; text: string } {
  const r = spawnSync(compiler, args, { cwd, encoding: "utf8" });
  if (r.error) throw r.error;
  return { status: r.status ?? 1, text: `${r.stdout ?? ""}${r.stderr ?? ""}` };
}

function shell(cmd: string, cwd: string): { status: number; text: string } {
  const r = spawnSync("/bin/sh", ["-c", cmd], { cwd, encoding: "utf8" });
  if (r.error) throw r.error;
  return { status: r.status ?? 1, text: `${r.stdout ?? ""}${r.stderr ?? ""}` };
}

function transcriptLines(text: string, cwd: string, tone: Tone = "muted"): Line[] {
  const real = realpathSync(cwd);
  return text
    .split("\n")
    .filter((l) => l.length > 0)
    .map((l) => ({
      text: l
        .split(real)
        .join(".")
        .split(cwd)
        .join(".")
        .replace(/\((?:\/|~\/|[A-Za-z]:\\)[^)]*\)/g, "(host path)")
        .trimEnd(),
      tone,
    }));
}

function cmdLine(cmd: string): Line {
  return { text: `$ ${cmd}`, tone: "cmd" };
}

async function main() {
  const dir = mkdtempSync(join(tmpdir(), "pysc-editor-"));
  const presets: Preset[] = [];

  for (const [id, src] of Object.entries(SOURCES)) {
    writeFileSync(join(dir, src.file), src.code);
  }

  // classify: compile to a native binary, then run it.
  {
    const src = SOURCES.classify;
    const compile = run(["compile", src.file, "--emit", "bin", "-o", "classify"], dir);
    const runOut = shell("./classify", dir);
    presets.push({
      id: "classify",
      file: src.file,
      code: src.code,
      command: "pyscriptc compile classify.py --emit bin -o classify",
      output: [
        cmdLine("pyscriptc compile classify.py --emit bin -o classify"),
        ...transcriptLines(compile.text, dir),
        cmdLine("./classify"),
        ...transcriptLines(runOut.text, dir).map((l) => ({ ...l, tone: "hl" as Tone })),
      ],
      build: [cmdLine("pyscriptc compile classify.py --emit bin -o classify"), ...transcriptLines(compile.text, dir)],
      why: "Compiled to machine code. The binary runs with no Python installed.",
    });
  }

  // transform: pyscriptc verify diffs the native run against the Python oracle.
  {
    const src = SOURCES.transform;
    const verify = run(["verify", src.file], dir);
    const lines = transcriptLines(verify.text, dir).map((l) => {
      if (l.text.includes("oracle:")) return { ...l, text: l.text.replace(/oracle: .*/, "oracle: Python 3.14") };
      if (l.text.includes("native:")) {
        const bytes = l.text.match(/, (\d+) bytes/)?.[1];
        return { ...l, text: `  native: transform${bytes ? `, ${bytes} bytes` : ""}` };
      }
      return l;
    });
    presets.push({
      id: "transform",
      file: src.file,
      code: src.code,
      command: "pyscriptc verify transform.py",
      output: [cmdLine("pyscriptc verify transform.py"), ...lines],
      build: lines,
      why: "pyscriptc verify runs the same source under Python and natively, then diffs stdout, stderr and the exit code.",
    });
  }

  // fetch: the import leaves the compiled subset and the build refuses.
  {
    const src = SOURCES.fetch;
    const compile = run(["compile", src.file, "--emit", "bin"], dir);
    const lines = transcriptLines(compile.text, dir).map((l) => ({
      ...l,
      tone: l.text.includes("PS4304") || l.text.includes("error") ? ("bad" as Tone) : l.tone,
    }));
    presets.push({
      id: "fetch",
      file: src.file,
      code: src.code,
      command: "pyscriptc compile fetch.py --emit bin",
      output: [cmdLine("pyscriptc compile fetch.py --emit bin"), ...lines],
      build: lines,
      why: "http.client sits outside the compiled subset, so the build stops and names the line and a code.",
    });
  }

  // flask: island build succeeds; the program starts a server, so it is not
  // run here. The output says so instead of inventing a transcript.
  {
    const src = SOURCES.flask;
    const compile = run(["compile", src.file, "--island", "--embed-python", "bundle", "--emit", "bin"], dir);
    const buildLines = transcriptLines(compile.text, dir).map((l) => ({
      ...l,
      tone: l.text.startsWith("warning:") ? ("warn" as Tone) : l.tone,
    }));
    presets.push({
      id: "flask",
      file: src.file,
      code: src.code,
      command: "pyscriptc compile flask_app.py --island --embed-python bundle --emit bin",
      output: [
        cmdLine("pyscriptc compile flask_app.py --island --embed-python bundle --emit bin"),
        ...buildLines,
        cmdLine("./flask_app/bin/flask_app"),
        { text: "not run here: app.run() starts a server and waits", tone: "muted" },
      ],
      build: [cmdLine("pyscriptc compile flask_app.py --island --embed-python bundle --emit bin"), ...buildLines],
      why: "flask routes to the island lane: the program runs on Python inside your file, with the pinned runtime bundled next to it. The target still needs Flask.",
    });
  }

  const highlighted: Record<string, string> = {};
  for (const p of presets) {
    highlighted[p.id] = await codeToHtml(p.code, { lang: "python", theme: "github-dark" });
  }

  const out = presets.map((p) => ({ ...p, highlighted: highlighted[p.id] }));
  const json = `${JSON.stringify(out, null, 2)}\n`;
  writeFileSync(join(webRoot, "src", "data", "editorPresets.json"), json);
  console.log(`editor-presets: wrote ${out.length} presets to src/data/editorPresets.json`);
}

await main();
