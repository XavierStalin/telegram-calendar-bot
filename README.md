# Bot Inteligente de Recordatorios: Telegram + Gemini + Google Calendar (24/7 Gratis)

Asistente personal en Telegram impulsado por **Gemini** que usa tu **Google Calendar como unica base de datos** y funciona **24/7 gratis** (sin tarjeta de credito y sin dejar tu PC encendida).

## Que puede hacer
- **Agendar en lenguaje natural (texto o notas de voz):**
  - *"En 15 minutos apaga la estufa"*
  - *"En 2 horas enviar el correo"*
  - *"En 3 dias pagar el internet"*
  - *"Manana a las 4pm reunion de proyecto, avisame 1 hora antes"*
- **Consultar y modificar tu agenda:**
  - *"/hoy"*, *"/semana"*, *"Que tengo pendiente manana?"*, *"Mueve la reunion a las 6pm"*, *"Elimina ese recordatorio"*.
- **Recordatorios automaticos 24/7 con botones:**
  - Revisa tu Google Calendar cada minuto (tanto eventos creados por el bot como eventos que agregaste a mano desde tu celular) y te envia avisos con botones interactivos: **`[✅ Listo]`**, **`[⏰ +10 min]`**, **`[⏰ +15 min]`**, **`[⏰ +30 min]`**.
- **Resumen matutino diario:** opcionalmente te envia tu agenda del dia cada manana.

---

## Arquitectura (Modo 24/7 Gratis)

```mermaid
flowchart LR
    TG["Telegram Bot<br/>Texto, Voz y Botones"] -->|POST Webhook| CF["Cloudflare Worker<br/>200 OK en 50 ms + follow 302"]
    CF -->|Reenvio async| GAS["Google Apps Script<br/>Code.gs (Orquestador 24/7)"]
    GAS <-->|REST + Function Calling| GEM["Gemini API<br/>gemini-3.5-flash-lite"]
    GAS <-->|CalendarApp nativo + Tags| CAL["Google Calendar<br/>Unica Base de Datos"]
    GAS -->|sendMessage / Avisos cada 1 min| TG
```

- **Por que Cloudflare Worker?** Google Apps Script siempre devuelve un `302 Found` al responder a un webhook, lo que hace que Telegram retrase mensajes. El Worker (20 lineas, plan gratis sin tarjeta) devuelve `200 OK` al instante y reenvia el mensaje a Apps Script.
- **Costo total:** **\$0/mes** (Telegram, Cloudflare Workers Free, Google Apps Script y Gemini Free Tier no requieren tarjeta).

---

## Instalacion paso a paso — Modo 24/7 (Recomendado, 5 minutos)

No necesitas instalar Python ni correr nada en tu PC. Solo sigue estos 5 pasos:

### Paso 1: Conseguir tus 3 credenciales gratuitas
1. **Token de Telegram (`TELEGRAM_BOT_TOKEN`):**
   - Abre Telegram, busca a **`@BotFather`**, envia `/newbot`, elige un nombre y un usuario terminado en `bot`, y copia el token.
2. **Tu ID numerico de Telegram (`ALLOWED_TELEGRAM_USER_ID`):**
   - Busca a **`@userinfobot`** en Telegram y enviale `/start` (o cualquier mensaje). Copia el numero que aparece en `Id` (esto asegura que nadie mas pueda usar tu bot ni ver tu calendario).
3. **API Key de Gemini (`GEMINI_API_KEY`):**
   - Entra a https://aistudio.google.com/apikey y crea una API Key gratuita (*Free Tier*, sin activar facturacion).

### Paso 2: Subir `Code.gs` a Google Apps Script
1. Abre https://script.google.com/ con la **misma cuenta de Gmail** de tu Google Calendar.
2. Haz clic en **Nuevo proyecto**, borra el codigo por defecto y pega todo el contenido de [`google-apps-script/Code.gs`](google-apps-script/Code.gs).
3. En la seccion `CONFIG` (arriba del archivo) pega tus 3 datos:
   - `TELEGRAM_BOT_TOKEN`
   - `ALLOWED_TELEGRAM_USER_ID`
   - `GEMINI_API_KEY`
   - Ajusta `TIMEZONE` si no estas en Ecuador (ej. `America/Bogota`, `America/Lima`, `America/Mexico_City`).
4. Guarda con `Ctrl + S`.

### Paso 3: Publicar Google Apps Script como Aplicacion Web
1. Arriba a la derecha haz clic en **Implementar** → **Nueva implementación**.
2. En el icono de engranaje selecciona **Aplicación web**.
3. Configura exactamente asi:
   - **Ejecutar como:** `Yo`
   - **Quién tiene acceso:** `Cualquier persona` *(necesario para recibir webhooks; tu `ALLOWED_TELEGRAM_USER_ID` protege el bot)*
4. Clic en **Implementar** → **Autorizar acceso** → elige tu Gmail → **Configuración avanzada** → **Ir al proyecto (no seguro)** → **Permitir**.
5. Copia la **URL de la aplicación web** (termina en `/exec`).

### Paso 4: Crear el puente rapido en Cloudflare Workers (2 minutos)
1. Entra a https://dash.cloudflare.com/ y crea una cuenta gratuita (**Free**, sin tarjeta).
2. Ve a **Compute (Workers)** → **Workers & Pages** → **Create** → **Start with Hello World!** → dale un nombre (ej. `telegram-calendar-bridge`) → **Deploy**.
3. Haz clic en **Edit code**, borra todo y pega el contenido de [`cloudflare-worker/worker.js`](cloudflare-worker/worker.js).
4. Reemplaza `PEGA_AQUI_LA_URL_EXEC_DE_TU_GOOGLE_APPS_SCRIPT` por la URL `/exec` que copiaste en el Paso 3.
5. Haz clic en **Deploy** y copia la URL de tu Worker (`https://...workers.dev/`). *(Si tu cuenta es nueva, espera 1-2 minutos a que Cloudflare active el HTTPS de tu subdominio).*

### Paso 5: Conectar el Webhook y activar los recordatorios 24/7
1. Vuelve a tu proyecto en https://script.google.com/.
2. En `CONFIG`, pega la URL de tu Cloudflare Worker en `WEBAPP_URL` y guarda (`Ctrl + S`).
3. En la barra superior del editor, selecciona la funcion **`configurarTodo`** y haz clic en **▶ Ejecutar** (acepta los permisos si te vuelve a pedir autorizacion).
4. En segundos te llegara un mensaje a tu Telegram diciendo:
   `✅ Bot 24/7 activado en Google Apps Script!`

¡Listo! Ya puedes escribirle o mandarle notas de voz a tu bot desde el celular 24/7.

> **Nota si editas `Code.gs` en el futuro:** despues de guardar (`Ctrl + S`), debes ir a **Implementar → Administrar implementaciones → ✏️ Editar → Nueva versión → Implementar** para que el webhook use los cambios.

---

## Modo alternativo: Ejecutar localmente en Python

El repositorio tambien incluye una version completa en Python (`bot.py`, `ai_agent.py`, `calendar_service.py`, `auth_google.py`) por si prefieres correrlo en tu PC o en un servidor propio:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Completa .env y coloca credentials.json de Google Cloud Console (Google Calendar API)
python auth_google.py
python bot.py
```

---

## Estructura del proyecto
- `google-apps-script/Code.gs` — Bot completo 24/7 para Google Apps Script.
- `cloudflare-worker/worker.js` — Puente webhook HTTPS para respuestas instantaneas.
- `bot.py`, `ai_agent.py`, `calendar_service.py`, `config.py`, `auth_google.py` — Version alternativa en Python.
- `.env.example` — Plantilla de variables de entorno (sin secretos).
- `.gitignore` — Excluye `.env`, `credentials.json`, `token.json` y `.venv/`.
