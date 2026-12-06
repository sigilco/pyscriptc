import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, join } from 'node:path';
import test from 'node:test';
import { chromium } from 'playwright-core';

const root = new URL('../dist/', import.meta.url).pathname;
const chromeCandidates = ['/usr/bin/google-chrome', '/opt/google/chrome/chrome', '/home/ubuntu/.local/bin/google-chrome'];
const executablePath = chromeCandidates.find((path) => existsSync(path));
const types: Record<string, string> = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.wasm': 'application/wasm', '.gz': 'application/gzip', '.json': 'application/json', '.png': 'image/png' };

async function serve(): Promise<{ server: Server; url: string }> {
  const server = createServer(async (req, res) => {
    try {
      const path = decodeURIComponent(new URL(req.url || '/', 'http://x').pathname);
      const file = join(root, path.endsWith('/') ? `${path}index.html` : path);
      const body = await readFile(file);
      res.writeHead(200, { 'content-type': types[extname(file)] || 'application/octet-stream' });
      res.end(body);
    } catch {
      res.writeHead(404); res.end();
    }
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  return { server, url: `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}` };
}

test('browser compiler compiles and runs in Chromium', { timeout: 180_000, skip: !executablePath || !existsSync(join(root, 'playground', 'index.html')) }, async () => {
  const { server, url } = await serve();
  const browser = await chromium.launch({ executablePath, headless: true, args: ['--no-sandbox'] });
  try {
    const page = await browser.newPage();
    const consoleMessages: string[] = [];
    page.on('console', (message) => consoleMessages.push(message.text()));
    await page.goto(`${url}/playground/`);
    await page.getByRole('button', { name: 'Run', exact: true }).click();
    await page.getByRole('button', { name: /load compiler/i }).click();
    await page.getByText('Program exited successfully.').waitFor({ timeout: 120_000 });
    assert.match(await page.locator('body').innerText(), /sum 6 sqrt 4 sha ba7816bf/);

    await page.locator('textarea').fill(`def main() -> int:
    print("live", 42)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
`);
    await page.getByText('live 42').waitFor({ timeout: 30_000 });
    assert.deepEqual(consoleMessages.filter((message) => message.includes('Assertion failed:')), []);
  } finally {
    await browser.close();
    await new Promise((resolve) => server.close(resolve));
  }
});
