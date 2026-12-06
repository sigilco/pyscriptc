import { loadPyodide } from '/compiler-assets/pyodide/pyodide.mjs';

let pyodidePromise = null;
let ready = false;

async function boot() {
  if (!pyodidePromise) {
    pyodidePromise = (async () => {
      postMessage({ type: 'progress', stage: 'loading-python', detail: 'Loading the Python compiler runtime' });
      const pyodide = await loadPyodide({ indexURL: '/compiler-assets/pyodide/' });
      postMessage({ type: 'progress', stage: 'loading-compiler', detail: 'Loading the pyscriptc compiler payload' });
      const response = await fetch('/compiler-assets/pyscriptc-web.tar.gz');
      if (!response.ok) throw new Error(`compiler payload HTTP ${response.status}`);
      pyodide.FS.writeFile('/pyscriptc-web.tar.gz', new Uint8Array(await response.arrayBuffer()));
      const status = pyodide.runPython(`
import sys, tarfile
with tarfile.open('/pyscriptc-web.tar.gz', 'r:gz') as tf:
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
