const APPS_SCRIPT_URL =
  "PEGA_AQUI_LA_URL_EXEC_DE_TU_GOOGLE_APPS_SCRIPT";

export default {
  async fetch(request, env, ctx) {
    if (request.method !== "POST") {
      return new Response("Telegram Webhook Bridge OK", { status: 200 });
    }

    const body = await request.text();

    ctx.waitUntil(
      fetch(APPS_SCRIPT_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body,
        redirect: "follow",
      })
    );

    return new Response("OK", { status: 200 });
  },
};
