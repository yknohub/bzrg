import { getCookie, verifyToken } from "./_shared.js";

export async function onRequest(context) {
  const { request, env, next } = context;
  const url = new URL(request.url);
  const p = url.pathname;
  if (p === "/login" || p.startsWith("/login/") || p.startsWith("/api/otp-")) {
    return await next();
  }
  const sess = getCookie(request, "ccil_session");
  const payload = await verifyToken(env.COOKIE_SECRET || "", sess);
  if (payload) {
    const [email, expStr] = payload.split("|");
    if (email && Number(expStr) > Date.now()) {
      return await next();
    }
  }
  return Response.redirect(new URL("/login/", url).toString(), 302);
}
