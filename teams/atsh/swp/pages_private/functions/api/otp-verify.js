import { getCookie, otpForWindow, signToken, verifyToken } from "../_shared.js";

export async function onRequestPost(context) {
  const { request, env } = context;
  let body = {};
  try { body = await request.json(); } catch {}
  const email = String(body.email || "").trim().toLowerCase();
  const code = String(body.code || "").trim();
  const adminEmail = String(env.ADMIN_EMAIL || "Yknohub@gmail.com").trim().toLowerCase();
  if (!email || email !== adminEmail) {
    return new Response(JSON.stringify({ ok: false, error: "unauthorized_email" }), {
      status: 403, headers: { "Content-Type": "application/json" }
    });
  }

  const nonceTok = getCookie(request, "ccil_otp_nonce");
  const payload = await verifyToken(env.COOKIE_SECRET || "", nonceTok);
  if (!payload) {
    return new Response(JSON.stringify({ ok: false, error: "missing_or_invalid_nonce" }), {
      status: 403, headers: { "Content-Type": "application/json" }
    });
  }
  const [nEmail, attStr, expStr] = payload.split("|");
  const attempts = Number(attStr || 0);
  if (nEmail !== email || Number(expStr) < Date.now()) {
    return new Response(JSON.stringify({ ok: false, error: "expired_nonce" }), {
      status: 403, headers: { "Content-Type": "application/json" }
    });
  }
  if (attempts >= 3) {
    return new Response(JSON.stringify({ ok: false, error: "too_many_attempts" }), {
      status: 403, headers: { "Content-Type": "application/json" }
    });
  }

  const win = Math.floor(Date.now() / 300000);
  const c0 = await otpForWindow(env.COOKIE_SECRET || "", email, win);
  const c1 = await otpForWindow(env.COOKIE_SECRET || "", email, win - 1);
  if (code !== c0 && code !== c1) {
    const nextNonce = await signToken(env.COOKIE_SECRET || "", `${email}|${attempts + 1}|${expStr}`);
    return new Response(JSON.stringify({ ok: false, error: "invalid_code", attempts: attempts + 1 }), {
      status: 403,
      headers: {
        "Content-Type": "application/json",
        "Set-Cookie": `ccil_otp_nonce=${encodeURIComponent(nextNonce)}; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=600`
      }
    });
  }

  const sessExp = Date.now() + 30 * 86400 * 1000;
  const sessTok = await signToken(env.COOKIE_SECRET || "", `${email}|${sessExp}`);
  return new Response(JSON.stringify({ ok: true }), {
    status: 200,
    headers: [
      ["Content-Type", "application/json"],
      ["Set-Cookie", `ccil_session=${encodeURIComponent(sessTok)}; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=2592000`],
      ["Set-Cookie", "ccil_otp_nonce=; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=0"]
    ]
  });
}
