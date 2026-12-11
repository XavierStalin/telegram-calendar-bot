# Guia rapida: Google Apps Script + Cloudflare Worker

Sigue la guia completa paso a paso en el [`README.md`](../README.md) de la raiz del proyecto.

Resumen rapido del orden:
1. Pegar `Code.gs` en https://script.google.com/ y llenar `TELEGRAM_BOT_TOKEN`, `ALLOWED_TELEGRAM_USER_ID` y `GEMINI_API_KEY`.
2. **Implementar → Nueva implementación → Aplicación web** (`Ejecutar como: Yo`, `Quién tiene acceso: Cualquier persona`) y copiar la URL `/exec`.
3. Pegar [`../cloudflare-worker/worker.js`](../cloudflare-worker/worker.js) en Cloudflare Workers con tu URL `/exec`, desplegar y copiar la URL `https://...workers.dev/`.
4. Pegar la URL `https://...workers.dev/` en `WEBAPP_URL` dentro de `Code.gs`, guardar y ejecutar la funcion **`configurarTodo`**.
