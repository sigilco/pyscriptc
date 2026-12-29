import '/compiler-workers/wasm-clang-shared.js';
import { ZSTDDecoder } from './zstddec.mjs';

const ASSETS = {
  ir2obj22: { file: 'ir2obj22.zst', sha256: 'db99b61293834529b68bdfb96eb98c6f929f376f18e3e5bb58f9812d2c097701', size: 19829472 },
  lld22: { file: 'lld22.zst', sha256: '4d88d4faa2bbe22dfb099bf28d8c5884fb3e90462acca4057dbb96746ce99ac4', size: 19142147 },
  'sysroot22.tar': { file: 'sysroot22.tar.zst', sha256: 'f078515b94bda0fce54d0d353d3f38cfd452dccf7e31388badd44b4c73c2a754', size: 3584000 },
  memfs: { file: 'memfs.zst', sha256: '2c72ee42bd9430029dda8c6bafc9f37143f6fe88d5f1ea950a70259ab748bcfe', size: 345442 },
  'runtime.tar': { file: 'pyscriptc-runtime-wasm32-wasi.tar.zst', sha256: 'b65ca1a75a3f62aa48e9f542c98d2c97ccdd4a73ba90d23758a6376f3d534e83', size: 4526080 },
};
const RT_OBJECTS = [
  'rt/ps_archive.o','rt/ps_argparse.o','rt/ps_argv.o','rt/ps_async.o','rt/ps_b64.o','rt/ps_binascii.o','rt/ps_case.o','rt/ps_codec.o','rt/ps_compat.o','rt/ps_csv.o','rt/ps_dataroot.o','rt/ps_dotenv.o','rt/ps_dt.o','rt/ps_dtparse.o','rt/ps_dyn.o','rt/ps_email.o','rt/ps_fmt.o','rt/ps_hash.o','rt/ps_help.o','rt/ps_hmac.o','rt/ps_html.o','rt/ps_http.o','rt/ps_http_curl.o','rt/ps_http_server.o','rt/ps_httpstream.o','rt/ps_init.o','rt/ps_io.o','rt/ps_json.o','rt/ps_jwt.o','rt/ps_libmshim.o','rt/ps_log.o','rt/ps_loop.o','rt/ps_ndarray.o','rt/ps_osfd.o','rt/ps_osmore.o','rt/ps_path.o','rt/ps_perm.o','rt/ps_poller.o','rt/ps_queue.o','rt/ps_rand.o','rt/ps_re.o','rt/ps_rt.o','rt/ps_secrets.o','rt/ps_select.o','rt/ps_shlex.o','rt/ps_signal.o','rt/ps_struct.o','rt/ps_thread.o','rt/ps_time.o','rt/ps_toml.o','rt/ps_try.o','rt/ps_tui.o','rt/ps_tupkey.o','rt/ps_unicode.o','rt/ps_unicode_data.o','rt/ps_url.o','rt/ps_uuid.o','rt/ps_wrap.o','rt/ps_xid.o','rt/ps_xid_data.o','rt/ps_yaml.o','rt/rt_wasm.o','rt/ps_alloc.o','rt/ps_coll.o','rt/ps_copy.o','rt/ps_exc.o','rt/ps_mapcore.o','rt/ps_more.o','rt/ps_objcore.o','rt/ps_seqcore.o'
];

const zstdDecoder = new ZSTDDecoder();
const zstdReady = zstdDecoder.init();
const memoryAssets = new Map();
const modulePromises = new Map();
let apiPromise = null;
let ready = false;

async function sha256Hex(buffer) {
  const digest = await crypto.subtle.digest('SHA-256', buffer.slice(0));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

async function decompressAsset(buffer, asset) {
  if (asset.file.endsWith('.zst')) {
    await zstdReady;
    const decoded = zstdDecoder.decode(new Uint8Array(buffer), asset.size);
    return decoded.buffer;
  }
  const stream = new Blob([buffer]).stream().pipeThrough(new DecompressionStream('gzip'));
  const reader = stream.getReader();
  const chunks = [];
  let got = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    got += value.byteLength;
  }
  const out = new Uint8Array(got);
  let offset = 0;
  for (const chunk of chunks) { out.set(chunk, offset); offset += chunk.byteLength; }
  return out.buffer;
}

async function readBuffer(name) {
  if (memoryAssets.has(name)) return memoryAssets.get(name);
  const asset = ASSETS[name];
  if (!asset) throw new Error(`unknown compiler asset ${name}`);
  const url = `/compiler-assets/${asset.file}`;
  let cache = null;
  try { cache = await caches.open('pyscriptc-compiler-v3'); } catch { cache = null; }
  let response = cache ? await cache.match(url) : null;
  let cacheState = 'hit';
  if (!response) {
    cacheState = 'miss';
    response = await fetch(url);
    if (!response.ok) throw new Error(`${name} HTTP ${response.status}`);
    if (cache) await cache.put(url, response.clone());
  }
  const compressed = await response.arrayBuffer();
  postMessage({ type: 'asset-progress', name, compressedBytes: compressed.byteLength, cache: cacheState });
  const raw = await decompressAsset(compressed, asset);
  if (raw.byteLength !== asset.size) throw new Error(`${name} size mismatch`);
  const digest = await sha256Hex(raw);
  if (digest !== asset.sha256) {
    if (cache) await cache.delete(url);
    throw new Error(`${name} sha256 mismatch`);
  }
  memoryAssets.set(name, raw);
  return raw;
}

async function compileStreaming(name) {
  return WebAssembly.compile(await readBuffer(name));
}

function getToolModule(api, name) {
  if (!modulePromises.has(name)) {
    const promise = api.getModule(name);
    modulePromises.set(name, promise);
    promise.catch(() => modulePromises.delete(name));
  }
  return modulePromises.get(name);
}

function warmCompilerModules(api) {
  void Promise.all([getToolModule(api, 'ir2obj22'), getToolModule(api, 'lld22')])
    .then(() => postMessage({ type: 'toolchain-warm' }))
    .catch(() => {});
}

async function boot() {
  if (!apiPromise) {
    apiPromise = (async () => {
      const api = new self.PyscriptcClangAPI({
        readBuffer,
        compileStreaming,
        hostWrite: (text) => postMessage({ type: 'tool-log', text }),
        clang: 'ir2obj22',
        lld: 'lld22',
        sysroot: 'sysroot22.tar',
        clangExtraArgs: [],
        lldLibdir: 'lib/wasm32-wasip1',
        lldFlags: ['--export-dynamic'],
        lldLibs: ['-lc', '-lm', '-lclang_rt.builtins'],
        showTiming: false,
      });
      await api.ready;
      await api.untar(api.memfs, 'runtime.tar');
      return api;
    })();
  }
  return apiPromise;
}

self.onmessage = async (event) => {
  const { id, type } = event.data;
  try {
    const api = await boot();
    if (!ready) {
      ready = true;
      postMessage({ type: 'ready' });
      warmCompilerModules(api);
    }
    if (type !== 'compile') return;
    postMessage({ id, type: 'progress', stage: 'ir2obj', detail: 'Optimizing LLVM and emitting the wasm object' });
    await api.ready;
    api.memfs.addFile('input.ll', event.data.llvm);
    const ir2obj = await getToolModule(api, 'ir2obj22');
    await api.run(ir2obj, 'pysc-ir2obj', 'input.ll', 'input.o');
    postMessage({ id, type: 'progress', stage: 'lld', detail: 'Linking the WASI executable' });
    const lld = await getToolModule(api, 'lld22');
    await api.run(lld, 'wasm-ld', '--export-dynamic', '-z', 'stack-size=1048576', '--max-memory=268435456', '-Llib/wasm32-wasip1', 'lib/wasm32-wasip1/crt1.o', 'input.o', ...RT_OBJECTS, '-lc', '-lm', '-lclang_rt.builtins', '-o', 'out.wasm');
    const bytes = api.memfs.getFileContents('out.wasm');
    postMessage({ id, type: 'result', wasm: bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) });
  } catch (error) {
    postMessage({ id, type: 'error', error: { message: error?.message || String(error) } });
  }
};
