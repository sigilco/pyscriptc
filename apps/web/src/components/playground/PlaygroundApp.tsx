import { useRef, useState } from "react";

type WorkerState = "idle" | "loading" | "ready" | "error";
type RunState = "idle" | "compiling" | "running" | "done" | "error";

const RECEIPT_LABELS: Record<string, string> = {
  activationMs: "activation",
  frontendMs: "frontend",
  linkMs: "link",
  roundTripMs: "compile + run",
};

const EXAMPLE = `import math
import hashlib


def main() -> int:
    total: int = sum([1, 2, 3])
    root: int = int(math.sqrt(16))
    digest: str = hashlib.sha256(b"abc").hexdigest()[:8]
    print("sum", total, "sqrt", root, "sha", digest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
`;

function createWorker(path: string, onEvent: (event: MessageEvent) => void) {
  const worker = new Worker(path, { type: "module" });
  worker.onmessage = onEvent;
  return worker;
}

function waitForReady(worker: Worker, label: string) {
  return new Promise<void>((resolve, reject) => {
    const listener = (event: MessageEvent) => {
      if (event.data?.type === "ready") {
        worker.removeEventListener("message", listener);
        resolve();
      }
      if (event.data?.type === "error") {
        worker.removeEventListener("message", listener);
        reject(new Error(`${label}: ${event.data.error?.message || "failed"}`));
      }
    };
    worker.addEventListener("message", listener);
  });
}

function request(worker: Worker, message: Record<string, unknown>) {
  const id = crypto.randomUUID();
  return new Promise<any>((resolve, reject) => {
    const listener = (event: MessageEvent) => {
      const data = event.data;
      if (data?.id !== id) return;
      if (data.type === "result") {
        worker.removeEventListener("message", listener);
        resolve(data);
      }
      if (data.type === "error") {
        worker.removeEventListener("message", listener);
        reject(new Error(data.error?.message || "worker failed"));
      }
    };
    worker.addEventListener("message", listener);
    worker.postMessage({ ...message, id });
  });
}

export default function PlaygroundApp() {
  const [source, setSource] = useState(EXAMPLE);
  const [workerState, setWorkerState] = useState<WorkerState>("idle");
  const [runState, setRunState] = useState<RunState>("idle");
  const [status, setStatus] = useState("Compiler assets are not loaded yet.");
  const [diagnostics, setDiagnostics] = useState("");
  const [stdout, setStdout] = useState("");
  const [stderr, setStderr] = useState("");
  const [exitCode, setExitCode] = useState<number | null>(null);
  const [receipt, setReceipt] = useState<Record<string, number>>({});
  const workers = useRef<{ frontend?: Worker; toolchain?: Worker; execution?: Worker }>({});

  const loadCompiler = async () => {
    if (workerState === "loading" || workerState === "ready") return;
    setWorkerState("loading");
    setStatus("Loading compiler workers…");
    const started = performance.now();
    try {
      const frontend = createWorker("/compiler-workers/frontend-worker.js", (event) => {
        if (event.data?.type === "progress") setStatus(event.data.detail || event.data.stage);
      });
      const toolchain = createWorker("/compiler-workers/toolchain-worker.js", (event) => {
        if (event.data?.type === "asset-progress") setStatus(`Downloaded ${event.data.name}`);
      });
      const execution = createWorker("/compiler-workers/execution-worker.js", () => {});
      workers.current = { frontend, toolchain, execution };
      frontend.postMessage({ type: "init" });
      toolchain.postMessage({ type: "init" });
      await Promise.all([
        waitForReady(frontend, "frontend"),
        waitForReady(toolchain, "toolchain"),
        waitForReady(execution, "execution"),
      ]);
      setReceipt((old) => ({ ...old, activationMs: Math.round(performance.now() - started) }));
      setWorkerState("ready");
      setStatus("Compiler ready. Compile and run when you are ready.");
    } catch (error) {
      setWorkerState("error");
      setStatus(error instanceof Error ? error.message : String(error));
    }
  };

  const compileAndRun = async () => {
    const { frontend, toolchain, execution } = workers.current;
    if (!frontend || !toolchain || !execution) return;
    setRunState("compiling");
    setDiagnostics("");
    setStdout("");
    setStderr("");
    setExitCode(null);
    const compileStarted = performance.now();
    try {
      setStatus("Running the pyscriptc frontend in Pyodide…");
      const frontendResult = await request(frontend, { type: "compile", source, filename: "main.py" });
      const result = frontendResult.result;
      if (!result.success) {
        setDiagnostics(result.diagnostics || result.error?.message || "Compilation failed");
        setRunState("error");
        setStatus(result.error?.message || "Compilation failed");
        return;
      }
      const frontendMs = performance.now() - compileStarted;
      const linkStarted = performance.now();
      setStatus("Compiling and linking with browser clang/lld…");
      const linked = await request(toolchain, { type: "compile", llvm: result.llvm });
      const linkMs = performance.now() - linkStarted;
      setRunState("running");
      setStatus("Running the WASI program…");
      const executionListener = (event: MessageEvent) => {
        const data = event.data;
        if (data?.type !== "stream") return;
        if (data.stream === "stdout") setStdout((old) => (old + data.text).slice(0, 1024 * 1024));
        if (data.stream === "stderr") setStderr((old) => (old + data.text).slice(0, 1024 * 1024));
      };
      execution.addEventListener("message", executionListener);
      let executed;
      const timeout = new Promise((_, reject) => setTimeout(() => reject(new Error("program timed out after 10 seconds")), 10_000));
      try {
        executed = await Promise.race([request(execution, { type: "run", wasm: linked.wasm, stdin: "" }), timeout]) as any;
      } catch (error) {
        execution.terminate();
        workers.current.execution = createWorker("/compiler-workers/execution-worker.js", () => {});
        throw error;
      } finally {
        execution.removeEventListener("message", executionListener);
      }
      const totalMs = performance.now() - compileStarted;
      setExitCode(executed.exitCode);
      setReceipt((old) => ({ ...old, frontendMs: Math.round(frontendMs), linkMs: Math.round(linkMs), roundTripMs: Math.round(totalMs) }));
      setRunState("done");
      setStatus(executed.exitCode === 0 ? "Program exited successfully." : `Program exited with status ${executed.exitCode}.`);
    } catch (error) {
      setRunState("error");
      setStatus(error instanceof Error ? error.message : String(error));
    }
  };

  const ready = workerState === "ready";
  return (
    <div className="mx-auto flex min-h-screen w-full max-w-7xl flex-col gap-6 px-4 py-6 sm:px-6 lg:px-8">
      <div className="flex flex-col gap-3 border-b border-white/10 pb-5 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="text-xs uppercase tracking-[0.24em] text-slate-500">pyscriptc playground</p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight text-slate-100">Compile Python in your browser</h1>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-400">
            A typed Python subset is compiled client-side to a WASI executable. Source and output never leave this browser.
          </p>
        </div>
        <a href="/" className="text-sm text-slate-400 underline decoration-slate-700 underline-offset-4 hover:text-slate-200">Back to pyscriptc</a>
      </div>

      {workerState !== "ready" && (
        <div className="rounded-xl border border-sky-400/20 bg-sky-400/5 p-5">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2 className="text-base font-medium text-slate-100">Load the browser compiler</h2>
              <p className="mt-1 max-w-2xl text-sm leading-6 text-slate-400">
                First activation downloads about 31 MiB of compressed compiler assets. Warm reloads reuse cached assets. Compilation and execution run in workers, not on the page thread.
              </p>
            </div>
            <button onClick={loadCompiler} disabled={workerState === "loading"} className="rounded-lg bg-sky-400 px-4 py-2 text-sm font-medium text-slate-950 transition hover:bg-sky-300 disabled:cursor-wait disabled:opacity-60">
              {workerState === "loading" ? "Loading compiler…" : "Load compiler"}
            </button>
          </div>
        </div>
      )}

      <div className="grid flex-1 gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(340px,0.8fr)]">
        <section className="flex min-h-[480px] flex-col overflow-hidden rounded-xl border border-white/10 bg-[#0b0d10]">
          <div className="flex items-center justify-between border-b border-white/10 px-4 py-3">
            <span className="text-sm font-medium text-slate-300">main.py</span>
            <button onClick={compileAndRun} disabled={!ready || runState === "compiling" || runState === "running"} className="rounded-md bg-emerald-400 px-3 py-1.5 text-sm font-medium text-slate-950 transition hover:bg-emerald-300 disabled:cursor-not-allowed disabled:opacity-40">
              {runState === "compiling" ? "Compiling…" : runState === "running" ? "Running…" : "Compile and run"}
            </button>
          </div>
          <textarea value={source} onChange={(event) => setSource(event.target.value)} spellCheck={false} className="min-h-[420px] flex-1 resize-none bg-transparent p-4 font-mono text-sm leading-6 text-slate-200 outline-none" />
        </section>

        <section className="flex min-h-[480px] flex-col gap-4">
          <div className="rounded-xl border border-white/10 bg-[#0b0d10] p-4">
            <h2 className="text-sm font-medium text-slate-200">Status</h2>
            <p className="mt-2 text-sm leading-6 text-slate-400">{status}</p>
            {Object.keys(receipt).length > 0 && (
              <dl className="mt-3 grid grid-cols-2 gap-2 text-xs text-slate-500">
                {Object.entries(receipt).map(([key, value]) => <div key={key} className="rounded bg-white/[0.03] px-2 py-1"><dt>{RECEIPT_LABELS[key] || key}</dt><dd className="text-slate-300">{value} ms</dd></div>)}
              </dl>
            )}
          </div>
          {diagnostics && <pre className="max-h-48 overflow-auto rounded-xl border border-amber-400/20 bg-amber-400/5 p-4 text-xs leading-5 text-amber-100">{diagnostics}</pre>}
          <div className="flex-1 rounded-xl border border-white/10 bg-black/30 p-4">
            <h2 className="text-sm font-medium text-slate-200">Output {exitCode !== null && <span className="ml-2 text-xs text-slate-500">exit {exitCode}</span>}</h2>
            <pre className="mt-3 min-h-24 whitespace-pre-wrap font-mono text-sm leading-6 text-slate-200">{stdout || <span className="text-slate-600">stdout appears here</span>}</pre>
            {stderr && <pre className="mt-3 whitespace-pre-wrap font-mono text-sm leading-6 text-red-300">{stderr}</pre>}
          </div>
        </section>
      </div>
    </div>
  );
}
