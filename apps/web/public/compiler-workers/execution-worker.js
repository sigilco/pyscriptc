import { WASI, File, OpenFile, PreopenDirectory, ConsoleStdout } from '/wasi-shim/index.js';

const CAP = 1024 * 1024;
postMessage({ type: 'ready' });

function cappedWriter(kind) {
  return (text) => postMessage({ type: 'stream', stream: kind, text });
}

self.onmessage = async (event) => {
  const { id, type } = event.data;
  if (type !== 'run') return;
  try {
    const stdoutLines = [];
    const stderrLines = [];
    let stdoutBytes = 0;
    let stderrBytes = 0;
    const stdout = ConsoleStdout.lineBuffered((line) => {
      if (stdoutBytes < CAP) { stdoutLines.push(line); stdoutBytes += line.length + 1; postMessage({ id, type: 'stream', stream: 'stdout', text: line + '\n' }); }
    });
    const stderr = ConsoleStdout.lineBuffered((line) => {
      if (stderrBytes < CAP) { stderrLines.push(line); stderrBytes += line.length + 1; postMessage({ id, type: 'stream', stream: 'stderr', text: line + '\n' }); }
    });
    const stdinText = event.data.stdin || '';
    const fds = [new OpenFile(new File(new TextEncoder().encode(stdinText))), stdout, stderr, new PreopenDirectory('/workspace', new Map())];
    const wasi = new WASI(['program.wasm'], [], fds);
    const bytes = event.data.wasm instanceof ArrayBuffer ? event.data.wasm : event.data.wasm.buffer;
    const instance = await WebAssembly.instantiate(bytes, { wasi_snapshot_preview1: wasi.wasiImport });
    const exitCode = wasi.start(instance.instance ?? instance);
    postMessage({ id, type: 'result', exitCode, stdout: stdoutLines.join('\n'), stderr: stderrLines.join('\n') });
  } catch (error) {
    postMessage({ id, type: 'error', error: { message: error?.message || String(error), name: error?.name || 'Error' } });
  }
};
