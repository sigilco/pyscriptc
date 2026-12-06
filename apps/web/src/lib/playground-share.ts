// Share-link codec for the playground: `?code=` carries the editor source as
// gzip + base64url so links stay short, and `?example=` names a repository
// example shipped with the page. Browser-only: it relies on
// CompressionStream/DecompressionStream, so every entry point falls back to
// the plain /playground/ URL when the API is missing.

function bytesToBase64Url(bytes: Uint8Array<ArrayBuffer>): string {
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
}

function base64UrlToBytes(payload: string): Uint8Array<ArrayBuffer> {
  const base64 = payload.replaceAll("-", "+").replaceAll("_", "/");
  const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

export async function encodeSourceForShare(source: string): Promise<string | null> {
  try {
    if (typeof CompressionStream === "undefined") return null;
    const stream = new Blob([source]).stream().pipeThrough(new CompressionStream("gzip"));
    const compressed = new Uint8Array(await new Response(stream).arrayBuffer());
    return bytesToBase64Url(compressed);
  } catch {
    return null;
  }
}

export async function decodeSharedSource(payload: string): Promise<string | null> {
  try {
    if (typeof DecompressionStream === "undefined") return null;
    const stream = new Blob([base64UrlToBytes(payload)])
      .stream()
      .pipeThrough(new DecompressionStream("gzip"));
    const text = await new Response(stream).text();
    return text.length > 0 ? text : null;
  } catch {
    return null;
  }
}

export async function playgroundHrefForSource(source: string): Promise<string> {
  const payload = await encodeSourceForShare(source);
  return payload === null ? "/playground/" : `/playground/?code=${payload}`;
}
