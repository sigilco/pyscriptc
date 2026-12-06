import { loadPyodide } from '/compiler-assets/pyodide/pyodide.mjs';

let pyodidePromise = null;
let ready = false;

const PAYLOAD_SHA256 = '2e4e35100fa57133f52584834eeac4a15e421cb901f7525ad167317ae34ce564';
const PAYLOAD_BYTES = 459538;

async function sha256Hex(bytes) {
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

async function boot() {
  if (!pyodidePromise) {
    pyodidePromise = (async () => {
      postMessage({ type: 'progress', stage: 'loading-python', detail: 'Loading the Python compiler runtime' });
      const payloadPromise = (async () => {
        const response = await fetch('/compiler-assets/pyscriptc-web.tar.zst');
        if (!response.ok) throw new Error(`compiler payload HTTP ${response.status}`);
        const bytes = new Uint8Array(await response.arrayBuffer());
        if (bytes.byteLength !== PAYLOAD_BYTES) throw new Error('compiler payload size mismatch');
        if (await sha256Hex(bytes) !== PAYLOAD_SHA256) throw new Error('compiler payload sha256 mismatch');
        return bytes;
      })();
      const [pyodide, bytes] = await Promise.all([loadPyodide({ indexURL: '/compiler-assets/pyodide/' }), payloadPromise]);
      postMessage({ type: 'progress', stage: 'loading-compiler', detail: 'Loading the pyscriptc compiler payload' });
      pyodide.FS.writeFile('/pyscriptc-web.tar.zst', bytes);
      const status = pyodide.runPython(`
import sys, tarfile
with tarfile.open('/pyscriptc-web.tar.zst', 'r:zst') as tf:
    tf.extractall('/pkg')
sys.path.insert(0, '/pkg')
import pyscriptc.webcompiler
'ok'
`);
      if (status !== 'ok') throw new Error('compiler payload import failed');
      return pyodide;
    })();
  }
  return pyodidePromise;
}

self.onmessage = async (event) => {
  const { id, type } = event.data;
  try {
    const pyodide = await boot();
    if (!ready) {
      ready = true;
      postMessage({ type: 'ready' });
    }
    if (type !== 'compile') return;
    postMessage({ id, type: 'progress', stage: 'frontend', detail: 'Parsing and lowering Python' });
    pyodide.globals.set('source_text', event.data.source);
    pyodide.globals.set('source_filename', event.data.filename || 'main.py');
    const json = pyodide.runPython(`
import json
import pyscriptc.webcompiler
json.dumps(pyscriptc.webcompiler.compile_source(source_text, source_filename))
`);
    postMessage({ id, type: 'result', result: JSON.parse(json) });
  } catch (error) {
    postMessage({ id, type: 'error', error: { message: error?.message || String(error) } });
  }
};
