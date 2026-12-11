export async function hmacBytes(secret, msg) {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]
  );
  const sig = await crypto.subtle.sign("HMAC", key, enc.encode(msg));
  return new Uint8Array(sig);
}
export function toB64Url(bytes) {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
export async function signToken(secret, payload) {
  const sig = toB64Url(await hmacBytes(secret, payload));
  return `${payload}.${sig}`;
}
export async function verifyToken(secret, tok) {
  if (!tok || !tok.includes(".")) return null;
  const idx = tok.lastIndexOf(".");
  const payload = tok.slice(0, idx);
  const sig = tok.slice(idx + 1);
  const expSig = toB64Url(await hmacBytes(secret, payload));
  if (sig !== expSig) return null;
  return payload;
}
export async function otpForWindow(secret, emailLower, win) {
  const bytes = await hmacBytes(secret, `${emailLower}:${win}`);
  const num = ((bytes[0] << 24) | (bytes[1] << 16) | (bytes[2] << 8) | bytes[3]) >>> 0;
  return String(num % 1000000).padStart(6, "0");
}
export function getCookie(req, name) {
  const hdr = req.headers.get("Cookie") || "";
  for (const part of hdr.split(";")) {
    const [k, ...v] = part.trim().split("=");
    if (k === name) return decodeURIComponent(v.join("="));
  }
  return "";
}
