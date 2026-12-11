import { otpForWindow, signToken } from "../_shared.js";

export async function onRequestPost(context) {
  const { request, env } = context;
  let body = {};
  try { body = await request.json(); } catch {}
  const email = String(body.email || "").trim().toLowerCase();
  const adminEmail = String(env.ADMIN_EMAIL || "Yknohub@gmail.com").trim().toLowerCase();
  if (!email || email !== adminEmail) {
    return new Response(JSON.stringify({ ok: false, error: "unauthorized_email" }), {
      status: 403, headers: { "Content-Type": "application/json" }
    });
  }
  const win = Math.floor(Date.now() / 300000);
  const code = await otpForWindow(env.COOKIE_SECRET || "", email, win);

  if (env.TG_BOT_TOKEN && env.TG_CHAT_ID) {
    await fetch(`https://api.telegram.org/bot${env.TG_BOT_TOKEN}/sendMessage`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chat_id: env.TG_CHAT_ID,
        text: `🔐 کد ورود Pages خصوصی:\n<code>${code}</code>\n(معتبر تا ۵ دقیقه)`,
        parse_mode: "HTML"
      })
    });
  }

  const exp = Date.now() + 600000;
  const nonce = await signToken(env.COOKIE_SECRET || "", `${email}|0|${exp}`);
  return new Response(JSON.stringify({ ok: true }), {
    status: 200,
    headers: {
      "Content-Type": "application/json",
      "Set-Cookie": `ccil_otp_nonce=${encodeURIComponent(nonce)}; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=600`
    }
  });
}
