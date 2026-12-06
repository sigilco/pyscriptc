import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { m } from "../../i18n";
import { decodeSharedSource, playgroundHrefForSource } from "../../lib/playground-share";
import type { PlaygroundExample } from "../../lib/playground-data";

type WorkerState = "idle" | "consent" | "loading" | "ready" | "error";
type RunState = "idle" | "compiling" | "running" | "done" | "error";
type LoadPhase = "download" | "start";

const RECEIPT_LABELS: Record<string, () => string> = {
  activationMs: m.pg_activation,
  frontendMs: m.pg_frontend,
  linkMs: m.pg_link,
  roundTripMs: m.pg_round_trip,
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

interface PlaygroundAppProps {
  version: string;
  activationMiB: number;
  downloadBytes: number;
  examples: PlaygroundExample[];
}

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

function formatMiB(bytes: number): string {
  return (bytes / 1024 / 1024).toFixed(1);
}

const INSTALL_COMMAND = "uv tool install pyscriptc";
const BUILD_COMMAND = "pyscriptc compile main.py --emit bin -o main";
const INSTALL_DOCS_HREF = "/docs/getting-started/";

export default function PlaygroundApp({
  version,
  activationMiB,
  downloadBytes,
  examples,
}: PlaygroundAppProps) {
  const [source, setSource] = useState(EXAMPLE);
  const [exampleId, setExampleId] = useState("");
  const [workerState, setWorkerState] = useState<WorkerState>("idle");
  const [runState, setRunState] = useState<RunState>("idle");
  const [loadPhase, setLoadPhase] = useState<LoadPhase>("start");
  const [status, setStatus] = useState<string>(m.pg_status_initial());
  const [diagnostics, setDiagnostics] = useState("");
  const [stdout, setStdout] = useState("");
  const [stderr, setStderr] = useState("");
  const [exitCode, setExitCode] = useState<number | null>(null);
  const [receipt, setReceipt] = useState<Record<string, number>>({});
  const [assetProgress, setAssetProgress] = useState<Record<string, { bytes: number; cache: string }>>({});
  const [livePreview, setLivePreview] = useState(true);
  const [shareState, setShareState] = useState<"idle" | "copied">("idle");
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const workers = useRef<{ frontend?: Worker; toolchain?: Worker; execution?: Worker }>({});
  const sourceRef = useRef(EXAMPLE);
  const livePreviewRef = useRef(true);
  const liveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const compileBusy = useRef(false);
  const pendingCompile = useRef<string | null>(null);
  const shareTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const copyTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const wanted = params.get("example");
    const example = wanted ? examples.find((entry) => entry.id === wanted) : undefined;
    if (example) {
      sourceRef.current = example.code;
      setSource(example.code);
      setExampleId(example.id);
      return;
    }
    const code = params.get("code");
    if (code) {
      void decodeSharedSource(code).then((text) => {
        if (text !== null) {
          sourceRef.current = text;
          setSource(text);
        }
      });
    }
  }, [examples]);

  useEffect(
    () => () => {
      for (const worker of Object.values(workers.current)) worker?.terminate();
      if (liveTimer.current) clearTimeout(liveTimer.current);
      if (shareTimer.current) clearTimeout(shareTimer.current);
      if (copyTimer.current) clearTimeout(copyTimer.current);
    },
    [],
  );

  const terminateWorkers = () => {
    for (const worker of Object.values(workers.current)) worker?.terminate();
    workers.current = {};
  };

  const loadCompiler = async () => {
    if (workerState === "loading" || workerState === "ready") return;
    terminateWorkers();
    setWorkerState("loading");
    setLoadPhase("start");
    setStatus(m.pg_status_initial());
    const started = performance.now();
    try {
      const frontend = createWorker("/compiler-workers/frontend-worker.js", (event) => {
        if (event.data?.type === "progress") {
          const stage = event.data.stage;
          if (stage === "loading-compiler") setLoadPhase("download");
          setStatus(event.data.detail || event.data.stage);
        }
      });
      const toolchain = createWorker("/compiler-workers/toolchain-worker.js", (event) => {
        if (event.data?.type === "asset-progress") {
          setLoadPhase("download");
          setAssetProgress((old) => ({
            ...old,
            [event.data.name]: { bytes: event.data.compressedBytes || 0, cache: event.data.cache || "unknown" },
          }));
          setStatus(m.pg_status_asset({ name: String(event.data.name) }));
        }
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
      setStatus(m.pg_status_ready());
      if (livePreviewRef.current) void compileAndRun(sourceRef.current);
    } catch (error) {
      terminateWorkers();
      setWorkerState("error");
      setStatus(error instanceof Error ? error.message : String(error));
    }
  };

  const compileAndRunNow = async (sourceText = sourceRef.current) => {
    const { frontend, toolchain, execution } = workers.current;
    if (!frontend || !toolchain || !execution) return;
    setRunState("compiling");
    setDiagnostics("");
    setStdout("");
    setStderr("");
    setExitCode(null);
    const compileStarted = performance.now();
    try {
      setStatus(m.pg_status_frontend());
      const frontendResult = await request(frontend, { type: "compile", source: sourceText, filename: "main.py" });
      const result = frontendResult.result;
      if (!result.success) {
        setDiagnostics(result.diagnostics || result.error?.message || m.pg_compile_failed());
        setRunState("error");
        setStatus(result.error?.message || m.pg_compile_failed());
        return;
      }
      const frontendMs = performance.now() - compileStarted;
      const linkStarted = performance.now();
      setStatus(m.pg_status_link());
      const linked = await request(toolchain, { type: "compile", llvm: result.llvm });
      const linkMs = performance.now() - linkStarted;
      setRunState("running");
      setStatus(m.pg_status_running());
      const executionListener = (event: MessageEvent) => {
        const data = event.data;
        if (data?.type !== "stream") return;
        if (data.stream === "stdout") setStdout((old) => (old + data.text).slice(0, 1024 * 1024));
        if (data.stream === "stderr") setStderr((old) => (old + data.text).slice(0, 1024 * 1024));
      };
      execution.addEventListener("message", executionListener);
      let executed;
      const timeout = new Promise((_, reject) =>
        setTimeout(() => reject(new Error(m.pg_status_timeout())), 10_000),
      );
      try {
        executed = (await Promise.race([
          request(execution, { type: "run", wasm: linked.wasm, stdin: "" }),
          timeout,
        ])) as any;
      } catch (error) {
        execution.terminate();
        workers.current.execution = createWorker("/compiler-workers/execution-worker.js", () => {});
        throw error;
      } finally {
        execution.removeEventListener("message", executionListener);
      }
      const totalMs = performance.now() - compileStarted;
      setExitCode(executed.exitCode);
      setReceipt((old) => ({
        ...old,
        frontendMs: Math.round(frontendMs),
        linkMs: Math.round(linkMs),
        roundTripMs: Math.round(totalMs),
      }));
      setRunState("done");
      setStatus(
        executed.exitCode === 0
          ? m.pg_status_success()
          : m.pg_status_exit({ code: String(executed.exitCode) }),
      );
    } catch (error) {
      setRunState("error");
      setStatus(error instanceof Error ? error.message : String(error));
    }
  };

  const compileAndRun = async (sourceText = sourceRef.current) => {
    if (compileBusy.current) {
      pendingCompile.current = sourceText;
      return;
    }
    compileBusy.current = true;
    try {
      await compileAndRunNow(sourceText);
    } finally {
      compileBusy.current = false;
      const next = pendingCompile.current;
      pendingCompile.current = null;
      if (next !== null) void compileAndRun(next);
    }
  };

  const scheduleLiveCompile = (sourceText: string, delay = 700) => {
    if (liveTimer.current) clearTimeout(liveTimer.current);
    liveTimer.current = setTimeout(() => {
      liveTimer.current = null;
      void compileAndRun(sourceText);
    }, delay);
  };

  const toggleLivePreview = () => {
    const next = !livePreview;
    livePreviewRef.current = next;
    setLivePreview(next);
    if (!next) {
      if (liveTimer.current) clearTimeout(liveTimer.current);
      liveTimer.current = null;
      pendingCompile.current = null;
      return;
    }
    if (workerState === "ready") scheduleLiveCompile(sourceRef.current, 0);
  };

  const handleSourceChange = (event: ChangeEvent<HTMLTextAreaElement>) => {
    const value = event.target.value;
    sourceRef.current = value;
    setSource(value);
    setExampleId("");
    if (workerState === "ready" && livePreviewRef.current) scheduleLiveCompile(value);
  };

  const handleExampleChange = (event: ChangeEvent<HTMLSelectElement>) => {
    const id = event.target.value;
    const example = examples.find((entry) => entry.id === id);
    if (!example) {
      setExampleId("");
      return;
    }
    sourceRef.current = example.code;
    setSource(example.code);
    setExampleId(example.id);
    setDiagnostics("");
    setStdout("");
    setStderr("");
    setExitCode(null);
    if (workerState === "ready" && livePreviewRef.current) scheduleLiveCompile(example.code, 0);
  };

  const handleRun = () => {
    if (workerState === "idle" || workerState === "consent") {
      setWorkerState("consent");
      setStatus(m.pg_status_initial());
      return;
    }
    if (workerState === "ready") void compileAndRun();
  };

  const handleShare = () => {
    void playgroundHrefForSource(sourceRef.current).then((href) => {
      const url = `${window.location.origin}${href}`;
      void navigator.clipboard
        ?.writeText(url)
        .then(() => {
          setShareState("copied");
          if (shareTimer.current) clearTimeout(shareTimer.current);
          shareTimer.current = setTimeout(() => setShareState("idle"), 2000);
        })
        .catch(() => {});
    });
  };

  const copyCommand = (key: string, text: string) => {
    void navigator.clipboard
      ?.writeText(text)
      .then(() => {
        setCopiedKey(key);
        if (copyTimer.current) clearTimeout(copyTimer.current);
        copyTimer.current = setTimeout(() => setCopiedKey(null), 2000);
      })
      .catch(() => {});
  };

  const ready = workerState === "ready";
  const busy = workerState === "loading" || runState === "compiling" || runState === "running";
  const downloadedBytes = Object.values(assetProgress).reduce((sum, item) => sum + item.bytes, 0);
  const downloadPercent = Math.min(100, Math.round((downloadedBytes / downloadBytes) * 100));
  const phaseLabel =
    workerState === "loading"
      ? loadPhase === "download"
        ? m.pg_phase_download()
        : m.pg_phase_start()
      : runState === "compiling"
        ? m.pg_phase_compile()
        : runState === "running"
          ? m.pg_phase_run()
          : ready
            ? m.pg_phase_ready()
            : "";
  const statusDot = busy ? "pg-status-dot--busy" : ready ? "pg-status-dot--ready" : "";

  return (
    <div>
      <header className="pg-head">
        <div className="pg-head-titles">
          <h1 className="pg-title">{m.pg_title()}</h1>
          <p className="pg-subtitle">{m.pg_subtitle()}</p>
        </div>
        <div className="pg-toolbar">
          <select
            id="pg-example"
            className="pg-select"
            value={exampleId}
            onChange={handleExampleChange}
            aria-label={m.pg_example_label()}
          >
            <option value="">{m.pg_example_custom()}</option>
            {examples.map((entry) => (
              <option key={entry.id} value={entry.id}>
                {entry.title}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="pg-btn"
            onClick={handleShare}
            data-ph-event="playground_action"
            data-ph-label="share_link"
          >
            {shareState === "copied" ? m.pg_share_copied() : m.pg_share()}
          </button>
          <span className="pg-status-line">
            <span className={`pg-status-dot ${statusDot}`} aria-hidden="true" />
            <span>{m.pg_build_info({ version })}</span>
            {phaseLabel && <span>{phaseLabel}</span>}
          </span>
          <button
            type="button"
            className="pg-btn pg-btn--primary"
            onClick={handleRun}
            disabled={workerState === "loading" || workerState === "error" || runState === "compiling" || runState === "running"}
            data-ph-event="playground_action"
            data-ph-label="run"
          >
            {runState === "compiling" ? m.pg_compiling() : runState === "running" ? m.pg_running() : m.pg_run()}
          </button>
        </div>
      </header>

      <div className="pg-grid">
        <section className="pg-pane" aria-label="main.py">
          <div className="pg-pane-bar">
            <span>main.py</span>
            <span className="pg-spacer" />
            <button
              type="button"
              className="pg-btn"
              onClick={toggleLivePreview}
              disabled={!ready}
              aria-pressed={livePreview}
            >
              {livePreview ? m.pg_live_on() : m.pg_live_off()}
            </button>
          </div>
          <textarea
            value={source}
            onChange={handleSourceChange}
            spellCheck={false}
            className="pg-editor"
            aria-label="main.py"
          />
        </section>

        <div className="pg-side">
          <section className="pg-pane pg-out" aria-label={m.pg_output()}>
            <div className="pg-pane-bar">
              <span>{m.pg_output()}</span>
              <span className="pg-wasm-tag">{m.pg_wasm_label()}</span>
            </div>
            <div className="pg-out-body">
              {workerState === "consent" && (
                <div className="pg-card" role="group" aria-label={m.pg_consent_title()}>
                  <h2>{m.pg_consent_title()}</h2>
                  <p>{m.pg_consent_desc({ size: String(activationMiB) })}</p>
                  <div className="pg-consent-actions">
                    <button
                      type="button"
                      className="pg-btn pg-btn--primary"
                      onClick={() => void loadCompiler()}
                      data-ph-event="playground_action"
                      data-ph-label="load_compiler"
                    >
                      {m.pg_load_button()}
                    </button>
                    <button
                      type="button"
                      className="pg-btn"
                      onClick={() => {
                        setWorkerState("idle");
                        setStatus(m.pg_status_initial());
                      }}
                    >
                      {m.pg_consent_dismiss()}
                    </button>
                  </div>
                </div>
              )}

              {workerState === "loading" && (
                <div>
                  <p className="pg-muted" style={{ fontSize: "0.8125rem" }}>
                    {loadPhase === "download"
                      ? `${m.pg_phase_download()}… ${formatMiB(downloadedBytes)} of about ${formatMiB(downloadBytes)} MiB`
                      : `${m.pg_phase_start()}…`}
                  </p>
                  <div
                    className="pg-progress"
                    role="progressbar"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={downloadPercent}
                    aria-label={m.pg_status_heading()}
                  >
                    <div style={{ width: `${downloadPercent}%` }} />
                  </div>
                  {Object.keys(assetProgress).length > 0 && (
                    <div className="pg-assets">
                      {Object.entries(assetProgress).map(([name, item]) => (
                        <div key={name}>
                          {name} · {(item.bytes / 1024 / 1024).toFixed(1)} MiB · {item.cache}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {workerState === "error" && (
                <div className="pg-error">
                  <h2>{m.pg_error_title()}</h2>
                  <p>{status}</p>
                  <div className="pg-consent-actions">
                    <button
                      type="button"
                      className="pg-btn pg-btn--primary"
                      onClick={() => void loadCompiler()}
                    >
                      {m.pg_error_retry()}
                    </button>
                  </div>
                </div>
              )}

              {diagnostics && <pre className="pg-diagnostics">{diagnostics}</pre>}

              {(stdout || stderr || runState === "done") && (
                <>
                  <pre className="pg-out-pre pg-out-stdout">{stdout || <span className="pg-muted">{m.pg_stdout_placeholder()}</span>}</pre>
                  {stderr && <pre className="pg-out-pre pg-out-stderr">{stderr}</pre>}
                  {exitCode !== null && (
                    <p className="pg-muted" style={{ fontSize: "0.75rem", marginTop: "0.5rem" }}>
                      {m.pg_exit_code({ code: String(exitCode) })}
                    </p>
                  )}
                </>
              )}

              {runState === "done" && exitCode === 0 && (
                <div className="pg-card pg-install">
                  <p>{m.pg_install_desc()}</p>
                  <div className="pg-install-cmds">
                    <div className="pg-install-cmd">
                      <code className="pg-install-code">{INSTALL_COMMAND}</code>
                      <button
                        type="button"
                        className="pg-btn"
                        onClick={() => copyCommand("install", INSTALL_COMMAND)}
                      >
                        {copiedKey === "install" ? m.pg_copied() : m.pg_copy()}
                      </button>
                    </div>
                    <div className="pg-install-cmd">
                      <code className="pg-install-code">{BUILD_COMMAND}</code>
                      <button
                        type="button"
                        className="pg-btn"
                        onClick={() => copyCommand("build", BUILD_COMMAND)}
                      >
                        {copiedKey === "build" ? m.pg_copied() : m.pg_copy()}
                      </button>
                    </div>
                  </div>
                  <a className="pg-install-docs" href={INSTALL_DOCS_HREF}>
                    {m.pg_install_docs()}
                  </a>
                  <span className="sr-only" aria-live="polite">
                    {copiedKey ? m.pg_copied_announce() : ""}
                  </span>
                </div>
              )}

              {workerState === "idle" && runState === "idle" && !diagnostics && (
                <>
                  <p className="pg-muted" style={{ fontSize: "0.8125rem" }}>
                    {m.pg_status_initial()}
                  </p>
                  <a className="pg-idle-install" href={INSTALL_DOCS_HREF}>
                    {m.pg_idle_install()}
                  </a>
                </>
              )}
            </div>
          </section>

          <div className="pg-card">
            <h2>{m.pg_status_heading()}</h2>
            <p>{status}</p>
            {Object.keys(receipt).length > 0 && (
              <dl className="pg-receipt">
                {Object.entries(receipt).map(([key, value]) => (
                  <div key={key} style={{ display: "contents" }}>
                    <dt>{RECEIPT_LABELS[key]?.() ?? key}</dt>
                    <dd>{value} ms</dd>
                  </div>
                ))}
              </dl>
            )}
            <p className="pg-muted" style={{ fontSize: "0.6875rem", marginTop: "0.5rem" }}>
              {m.pg_build_info({ version })}
            </p>
          </div>

          <div className="pg-notes">
            <span>{m.pg_wasm_note()}</span>
          </div>
        </div>
      </div>
    </div>
  );
}
