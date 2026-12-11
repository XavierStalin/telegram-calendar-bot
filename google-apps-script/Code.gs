/**
 * Bot de Recordatorios en Telegram + Gemini + Google Calendar (24/7 en Google Apps Script)
 *
 * Funciones:
 * - Recibe texto y notas de voz en Telegram (via webhook).
 * - Usa Gemini con Function Calling para agendar en tiempo relativo ("en 15 min...", "en 2 horas...",
 *   "en 3 dias...") o fecha/hora exacta, consultar agenda, buscar, reprogramar, completar o eliminar.
 * - Usa tu Google Calendar nativo como unica base de datos (sin credentials.json ni token.json).
 * - Revisa tu Google Calendar cada minuto y te envia recordatorios por Telegram con botones:
 *   [✅ Listo] [⏰ +10 min] [⏰ +15 min] [⏰ +30 min].
 * - Envia resumen matutino diario opcional.
 */

// ============================================================================
// 1. CONFIGURACION (completa tus 3 datos aqui antes de desplegar)
// ============================================================================
const CONFIG = {
  TELEGRAM_BOT_TOKEN: 'PEGA_AQUI_TU_TELEGRAM_BOT_TOKEN',
  ALLOWED_TELEGRAM_USER_ID: 'PEGA_AQUI_TU_ID_NUMERICO_DE_TELEGRAM',
  GEMINI_API_KEY: 'PEGA_AQUI_TU_GEMINI_API_KEY',

  // Modelo de Gemini (gratis en Google AI Studio)
  GEMINI_MODEL: 'gemini-3.5-flash-lite',

  // Zona horaria (ejemplos: America/Guayaquil, America/Bogota, America/Lima, America/Mexico_City)
  TIMEZONE: 'America/Guayaquil',

  // Minutos de anticipacion para avisarte de eventos creados MANUALMENTE en Google Calendar
  DEFAULT_LEAD_MINUTES: 10,

  // Hora del resumen diario matutino (0-23). Pon null para desactivarlo.
  MORNING_SUMMARY_HOUR: 7,

  // Pega aqui la URL de tu Cloudflare Worker (https://...workers.dev/) antes de ejecutar configurarTodo()
  WEBAPP_URL: 'PEGA_AQUI_LA_URL_DE_TU_CLOUDFLARE_WORKER',
};

const DIAS_ES = ['domingo', 'lunes', 'martes', 'miercoles', 'jueves', 'viernes', 'sabado'];

// ============================================================================
// 2. CONFIGURACION INICIAL CON UN CLIC (ejecuta esta funcion en el editor)
// ============================================================================

/**
 * Ejecuta esta funcion UNA VEZ despues de implementar como Aplicacion Web
 * y pegar WEBAPP_URL en CONFIG.
 * Registra el webhook de Telegram y activa los disparadores 24/7.
 */
function configurarTodo() {
  if (!CONFIG.TELEGRAM_BOT_TOKEN || CONFIG.TELEGRAM_BOT_TOKEN.indexOf('PEGA_AQUI') !== -1) {
    throw new Error('Completa TELEGRAM_BOT_TOKEN en CONFIG.');
  }
  if (!CONFIG.WEBAPP_URL || CONFIG.WEBAPP_URL.indexOf('https://') !== 0) {
    throw new Error('Pega primero tu WEBAPP_URL (https://...) en CONFIG.');
  }

  // 1. Verificar permiso de Google Calendar (esto pide permiso de Google una sola vez)
  const cal = CalendarApp.getDefaultCalendar();
  Logger.log('Google Calendar conectado: ' + cal.getName());

  // 2. Configurar webhook en Telegram
  const webhookResp = telegramApi('setWebhook', {
    url: CONFIG.WEBAPP_URL,
    allowed_updates: ['message', 'callback_query'],
    drop_pending_updates: true,
  });
  Logger.log('Telegram setWebhook: ' + JSON.stringify(webhookResp));

  // 3. Limpiar triggers previos del mismo proyecto para evitar duplicados
  const triggers = ScriptApp.getProjectTriggers();
  for (let i = 0; i < triggers.length; i++) {
    const fn = triggers[i].getHandlerFunction();
    if (fn === 'revisarRecordatorios' || fn === 'resumenMatutino') {
      ScriptApp.deleteTrigger(triggers[i]);
    }
  }

  // 4. Crear disparador cada 1 minuto para recordatorios
  ScriptApp.newTrigger('revisarRecordatorios')
    .timeBased()
    .everyMinutes(1)
    .create();
  Logger.log('Trigger revisarRecordatorios creado (cada 1 minuto).');

  // 5. Crear disparador diario para resumen matutino (opcional)
  if (typeof CONFIG.MORNING_SUMMARY_HOUR === 'number') {
    ScriptApp.newTrigger('resumenMatutino')
      .timeBased()
      .atHour(CONFIG.MORNING_SUMMARY_HOUR)
      .everyDays(1)
      .inTimezone(CONFIG.TIMEZONE)
      .create();
    Logger.log('Trigger resumenMatutino creado (hora: ' + CONFIG.MORNING_SUMMARY_HOUR + ':00).');
  }

  // 6. Enviar mensaje de confirmacion a tu Telegram
  if (CONFIG.ALLOWED_TELEGRAM_USER_ID && CONFIG.ALLOWED_TELEGRAM_USER_ID.indexOf('PEGA_AQUI') === -1) {
    sendTelegramMessage(
      CONFIG.ALLOWED_TELEGRAM_USER_ID,
      '✅ <b>Bot 24/7 activado en Google Apps Script!</b>\n\nYa puedes apagar tu PC: te recordare tus tareas y eventos directo desde Google Calendar.'
    );
  }
}

/**
 * Opcional: prueba rapida del estado del webhook en Telegram.
 */
function verEstadoWebhook() {
  Logger.log(JSON.stringify(telegramApi('getWebhookInfo', {})));
}

// ============================================================================
// 3. WEBHOOK DE TELEGRAM (entrada de mensajes, notas de voz y botones)
// ============================================================================

function doGet() {
  return ContentService.createTextOutput('Telegram Calendar Bot 24/7 activo.');
}

function doPost(e) {
  try {
    if (!e || !e.postData || !e.postData.contents) {
      return ContentService.createTextOutput('OK');
    }

    const update = JSON.parse(e.postData.contents);

    // Evitar procesar dos veces el mismo update si Telegram reintenta
    const cache = CacheService.getScriptCache();
    const dedupKey = 'upd_' + update.update_id;
    if (cache.get(dedupKey)) {
      return ContentService.createTextOutput('OK');
    }
    cache.put(dedupKey, '1', 600);

    if (update.callback_query) {
      handleCallbackQuery(update.callback_query);
    } else if (update.message) {
      handleMessage(update.message);
    }
  } catch (err) {
    Logger.log('Error en doPost: ' + err + '\n' + (err.stack || ''));
  }

  return ContentService.createTextOutput('OK');
}

function isAuthorizedUser(userId) {
  const allowed = String(CONFIG.ALLOWED_TELEGRAM_USER_ID || '').trim();
  return allowed !== '' && String(userId) === allowed;
}

function handleMessage(msg) {
  const chatId = msg.chat.id;
  const userId = msg.from ? msg.from.id : chatId;

  if (!isAuthorizedUser(userId)) {
    const allowed = String(CONFIG.ALLOWED_TELEGRAM_USER_ID || '').trim();
    if (!allowed || allowed.indexOf('PEGA_AQUI') !== -1) {
      sendTelegramMessage(
        chatId,
        'Aun no configuraste ALLOWED_TELEGRAM_USER_ID.\nTu ID es: <code>' + userId + '</code>'
      );
    } else {
      sendTelegramMessage(chatId, 'Este bot es privado y solo responde a su propietario.');
    }
    return;
  }

  // Comandos rapidos
  if (msg.text) {
    const text = msg.text.trim();
    if (text === '/start' || text === '/ayuda') {
      sendTelegramMessage(
        chatId,
        'Hola! Soy tu asistente <b>24/7</b> conectado a <b>Google Calendar</b>.\n\n' +
          'Escribeme o mandame una <b>nota de voz</b>:\n' +
          '• <i>En 15 minutos apaga la estufa</i>\n' +
          '• <i>En 2 horas enviar el correo</i>\n' +
          '• <i>En 3 dias pagar el internet</i>\n' +
          '• <i>Manana a las 4pm reunion de proyecto</i>\n' +
          '• <i>Que tengo hoy?</i> / <i>Que tengo esta semana?</i>\n\n' +
          'Comandos rapidos:\n' +
          '/hoy — Agenda de hoy\n' +
          '/semana — Proximos 7 dias\n' +
          '/limpiar — Reiniciar memoria de conversacion'
      );
      return;
    }

    if (text === '/hoy') {
      sendTodayAgenda(chatId, 'Agenda de hoy');
      return;
    }

    if (text === '/semana') {
      sendWeekAgenda(chatId);
      return;
    }

    if (text === '/limpiar') {
      clearUserHistory(userId);
      sendTelegramMessage(chatId, 'Memoria de conversacion limpiada. Tu Google Calendar sigue intacto.');
      return;
    }

    // Texto libre -> Gemini
    sendChatAction(chatId, 'typing');
    const reply = runGeminiAgent(userId, [{ text: text }], text);
    sendTelegramMessage(chatId, escapeHtml(reply));
    return;
  }

  // Nota de voz -> Gemini multimodal
  if (msg.voice) {
    sendChatAction(chatId, 'typing');
    const audioInfo = downloadTelegramFileAsBase64(msg.voice.file_id);
    const mimeType = msg.voice.mime_type || 'audio/ogg';
    const parts = [
      { inlineData: { mimeType: mimeType, data: audioInfo.base64 } },
      { text: 'Escucha esta nota de voz del usuario y ejecuta lo que pide en Google Calendar.' },
    ];
    const reply = runGeminiAgent(userId, parts, '[Nota de voz del usuario]');
    sendTelegramMessage(chatId, escapeHtml(reply));
  }
}

function handleCallbackQuery(query) {
  const userId = query.from ? query.from.id : '';
  const chatId = query.message.chat.id;
  const messageId = query.message.message_id;

  if (!isAuthorizedUser(userId)) {
    telegramApi('answerCallbackQuery', {
      callback_query_id: query.id,
      text: 'No autorizado',
      show_alert: true,
    });
    return;
  }

  telegramApi('answerCallbackQuery', { callback_query_id: query.id });

  const data = query.data || '';
  try {
    if (data.indexOf('dn:') === 0) {
      const ref = data.substring(3);
      const eventId = decodeEventRef(ref);
      if (!eventId) {
        editTelegramMessage(chatId, messageId, 'Este boton expiro. Pidemelo por texto.');
        return;
      }
      const ev = markEventDone(eventId);
      editTelegramMessage(
        chatId,
        messageId,
        '✅ Marcado como completado en Google Calendar:\n<b>' + escapeHtml(ev.title) + '</b>'
      );
      return;
    }

    if (data.indexOf('sn:') === 0) {
      const firstColon = data.indexOf(':');
      const secondColon = data.indexOf(':', firstColon + 1);
      const minutes = parseInt(data.substring(firstColon + 1, secondColon), 10) || 15;
      const ref = data.substring(secondColon + 1);
      const eventId = decodeEventRef(ref);
      if (!eventId) {
        editTelegramMessage(chatId, messageId, 'Este boton expiro. Pidemelo por texto.');
        return;
      }
      const ev = snoozeEvent(eventId, minutes);
      const hora = formatHour(ev.startDate);
      editTelegramMessage(
        chatId,
        messageId,
        '⏰ Pospuesto <b>' +
          minutes +
          ' min</b> en Google Calendar.\n<b>' +
          escapeHtml(ev.title) +
          '</b>\nTe vuelvo a avisar a las <b>' +
          escapeHtml(hora) +
          '</b>.'
      );
    }
  } catch (err) {
    Logger.log('Error en callback: ' + err);
    editTelegramMessage(chatId, messageId, 'No se pudo actualizar el evento: ' + escapeHtml(String(err.message || err)));
  }
}

// ============================================================================
// 4. DISPARADORES AUTOMATICOS (recordatorios cada minuto + resumen matutino)
// ============================================================================

function revisarRecordatorios() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(5000)) {
    return;
  }

  try {
    const chatId = String(CONFIG.ALLOWED_TELEGRAM_USER_ID || '').trim();
    if (!chatId || chatId.indexOf('PEGA_AQUI') !== -1) {
      return;
    }

    const now = new Date();
    const lookback = new Date(now.getTime() - 15 * 60 * 1000);
    const lookahead = new Date(now.getTime() + 24 * 60 * 60 * 1000);

    const cal = CalendarApp.getDefaultCalendar();
    const events = cal.getEvents(lookback, lookahead);
    const cache = CacheService.getScriptCache();

    for (let i = 0; i < events.length; i++) {
      const ev = events[i];
      if (ev.isAllDayEvent()) continue;

      const title = ev.getTitle() || '(Sin titulo)';
      if (title.indexOf('✅') === 0) continue;
      if (ev.getTag('tg_done') === 'true') continue;
      if (ev.getTag('tg_notified') === 'true') continue;

      const start = ev.getStartTime();
      const eventId = ev.getId();
      const cacheKey = 'ntf_' + Utilities.base64EncodeWebSafe(eventId + '_' + start.getTime()).substring(0, 80);
      if (cache.get(cacheKey)) continue;

      const rawLead = ev.getTag('tg_notify_before');
      const leadMinutes =
        rawLead !== null && rawLead !== '' && !isNaN(parseInt(rawLead, 10))
          ? parseInt(rawLead, 10)
          : CONFIG.DEFAULT_LEAD_MINUTES;

      const triggerTime = new Date(start.getTime() - leadMinutes * 60 * 1000);

      if (triggerTime.getTime() <= now.getTime() && start.getTime() >= lookback.getTime()) {
        const desc = (ev.getDescription() || '').trim();
        const extra = desc ? '\n📝 ' + escapeHtml(desc) : '';
        const text =
          '🔔 <b>Recordatorio</b>\n\n' +
          '<b>' +
          escapeHtml(title) +
          '</b>\n' +
          '🕒 Hora: <b>' +
          escapeHtml(formatHour(start)) +
          '</b>' +
          extra;

        sendTelegramMessage(chatId, text, buildReminderKeyboard(eventId));

        cache.put(cacheKey, '1', 21600); // 6 horas de respaldo
        try {
          ev.setTag('tg_notified', 'true');
        } catch (tagErr) {
          Logger.log('No se pudo escribir tag en evento (puede ser solo lectura): ' + tagErr);
        }
      }
    }
  } finally {
    lock.releaseLock();
  }
}

function resumenMatutino() {
  const chatId = String(CONFIG.ALLOWED_TELEGRAM_USER_ID || '').trim();
  if (!chatId || chatId.indexOf('PEGA_AQUI') !== -1) {
    return;
  }
  sendTodayAgenda(chatId, '☀️ Buenos dias! Tu agenda de hoy');
}

function sendTodayAgenda(chatId, heading) {
  const now = new Date();
  const todayStr = Utilities.formatDate(now, CONFIG.TIMEZONE, 'yyyy-MM-dd');
  const start = parseLocalIso(todayStr + 'T00:00:00');
  const end = parseLocalIso(todayStr + 'T23:59:59');
  const events = listCalendarEvents(start, end);
  const label = heading + ' (' + Utilities.formatDate(now, CONFIG.TIMEZONE, 'dd/MM/yyyy') + ')';
  sendTelegramMessage(chatId, formatEventListHtml(events, label));
}

function sendWeekAgenda(chatId) {
  const now = new Date();
  const todayStr = Utilities.formatDate(now, CONFIG.TIMEZONE, 'yyyy-MM-dd');
  const start = parseLocalIso(todayStr + 'T00:00:00');
  const end = new Date(start.getTime() + 7 * 24 * 60 * 60 * 1000);
  const events = listCalendarEvents(start, end);
  sendTelegramMessage(chatId, formatEventListHtml(events, 'Proximos 7 dias'));
}

// ============================================================================
// 5. AGENTE IA CON GEMINI (REST API + Function Calling)
// ============================================================================

function getSystemInstruction() {
  const now = new Date();
  const dia = getSpanishDayName(now);
  const fechaHora = Utilities.formatDate(now, CONFIG.TIMEZONE, 'yyyy-MM-dd HH:mm:ss');
  return (
    'Eres un asistente personal conciso, amigable y practico en Telegram que ayuda al usuario ' +
    'a no olvidar sus tareas, recordatorios cortos, reuniones y eventos usando Google Calendar ' +
    'como unica base de datos.\n\n' +
    'Fecha y hora actual del usuario: ' +
    dia +
    ' ' +
    fechaHora +
    ' (Zona horaria: ' +
    CONFIG.TIMEZONE +
    ').\n\n' +
    'Reglas importantes:\n' +
    '1. Cuando el usuario pida un recordatorio en tiempo relativo (ej. "en 15 minutos...", ' +
    '"en 2 horas...", "en 3 dias..."), USA SIEMPRE `agendar_en_tiempo_relativo` para que el calculo sea exacto.\n' +
    '2. Cuando indique fecha u hora concreta (ej. "hoy a las 8pm", "manana a las 4pm", ' +
    '"el viernes a las 10am"), USA `agendar_en_fecha_hora` con formato `YYYY-MM-DDTHH:MM:SS`.\n' +
    '   - Si es un recordatorio puntual corto, pon `minutos_aviso_previo=0` y `duracion_minutos=15`.\n' +
    '   - Si es una reunion, clase o cita, pon `minutos_aviso_previo` segun pida el usuario ' +
    '(o ' +
    CONFIG.DEFAULT_LEAD_MINUTES +
    ' por defecto) y `duracion_minutos=60` si no especifica.\n' +
    '3. Cuando pregunte que tiene pendiente, hoy, manana o esta semana, usa `consultar_agenda` o `buscar_eventos`.\n' +
    '4. Si pide reprogramar, completar o eliminar un evento y no tienes el `event_id`, buscalo primero.\n' +
    '5. Responde siempre en espanol, de forma breve y clara, confirmando titulo, dia y hora exacta.\n' +
    '6. Si recibes una nota de voz, responde directamente a lo que pidio el usuario.'
  );
}

function getGeminiTools() {
  return [
    {
      functionDeclarations: [
        {
          name: 'agendar_en_tiempo_relativo',
          description: 'Agenda un recordatorio o tarea en Google Calendar a partir de ahora (en X minutos, horas o dias).',
          parameters: {
            type: 'OBJECT',
            properties: {
              titulo: { type: 'STRING', description: 'Titulo corto de la tarea o recordatorio.' },
              minutos: { type: 'INTEGER', description: 'Cantidad de minutos desde ahora (opcional, default 0).' },
              horas: { type: 'INTEGER', description: 'Cantidad de horas desde ahora (opcional, default 0).' },
              dias: { type: 'INTEGER', description: 'Cantidad de dias desde ahora (opcional, default 0).' },
              duracion_minutos: { type: 'INTEGER', description: 'Duracion del bloque en Calendar (default 15).' },
              descripcion: { type: 'STRING', description: 'Notas adicionales (opcional).' },
            },
            required: ['titulo'],
          },
        },
        {
          name: 'agendar_en_fecha_hora',
          description: 'Agenda un evento, reunion o tarea en Google Calendar en una fecha y hora especifica.',
          parameters: {
            type: 'OBJECT',
            properties: {
              titulo: { type: 'STRING', description: 'Titulo del evento o tarea.' },
              fecha_hora_inicio: { type: 'STRING', description: 'Fecha y hora local en formato YYYY-MM-DDTHH:MM:SS.' },
              duracion_minutos: { type: 'INTEGER', description: 'Duracion en minutos (default 30).' },
              descripcion: { type: 'STRING', description: 'Descripcion opcional.' },
              minutos_aviso_previo: { type: 'INTEGER', description: 'Cuantos minutos antes avisar por Telegram (0 para aviso puntual).' },
            },
            required: ['titulo', 'fecha_hora_inicio'],
          },
        },
        {
          name: 'consultar_agenda',
          description: 'Consulta los eventos y tareas en Google Calendar entre fecha_inicio y fecha_fin.',
          parameters: {
            type: 'OBJECT',
            properties: {
              fecha_inicio: { type: 'STRING', description: 'Inicio en formato YYYY-MM-DD o YYYY-MM-DDTHH:MM:SS.' },
              fecha_fin: { type: 'STRING', description: 'Fin en formato YYYY-MM-DD o YYYY-MM-DDTHH:MM:SS.' },
            },
            required: ['fecha_inicio', 'fecha_fin'],
          },
        },
        {
          name: 'buscar_eventos',
          description: 'Busca eventos proximos en Google Calendar por palabra clave.',
          parameters: {
            type: 'OBJECT',
            properties: {
              texto: { type: 'STRING', description: 'Palabra clave a buscar.' },
            },
            required: ['texto'],
          },
        },
        {
          name: 'reprogramar_evento',
          description: 'Cambia la fecha y hora de un evento existente usando su event_id.',
          parameters: {
            type: 'OBJECT',
            properties: {
              event_id: { type: 'STRING', description: 'ID del evento obtenido con consultar_agenda o buscar_eventos.' },
              nueva_fecha_hora_inicio: { type: 'STRING', description: 'Nueva fecha/hora local YYYY-MM-DDTHH:MM:SS.' },
            },
            required: ['event_id', 'nueva_fecha_hora_inicio'],
          },
        },
        {
          name: 'marcar_completado',
          description: 'Marca un evento o tarea como completado en Google Calendar.',
          parameters: {
            type: 'OBJECT',
            properties: {
              event_id: { type: 'STRING', description: 'ID del evento.' },
            },
            required: ['event_id'],
          },
        },
        {
          name: 'eliminar_evento',
          description: 'Elimina un evento de Google Calendar usando su event_id.',
          parameters: {
            type: 'OBJECT',
            properties: {
              event_id: { type: 'STRING', description: 'ID del evento.' },
            },
            required: ['event_id'],
          },
        },
      ],
    },
  ];
}

function runGeminiAgent(userId, userParts, historyUserSummary) {
  const history = getUserHistory(userId);
  const contents = history.slice();
  contents.push({ role: 'user', parts: userParts });

  const url =
    'https://generativelanguage.googleapis.com/v1beta/models/' +
    encodeURIComponent(CONFIG.GEMINI_MODEL) +
    ':generateContent?key=' +
    encodeURIComponent(CONFIG.GEMINI_API_KEY);

  let finalReply = 'Listo, procesado.';

  for (let step = 0; step < 6; step++) {
    const payload = {
      systemInstruction: { parts: [{ text: getSystemInstruction() }] },
      contents: contents,
      tools: getGeminiTools(),
      generationConfig: { temperature: 0.2 },
    };

    const res = UrlFetchApp.fetch(url, {
      method: 'post',
      contentType: 'application/json',
      payload: JSON.stringify(payload),
      muteHttpExceptions: true,
    });

    const code = res.getResponseCode();
    const bodyText = res.getContentText();
    if (code < 200 || code >= 300) {
      Logger.log('Error Gemini (' + code + '): ' + bodyText);
      return 'Ocurrio un error al conectar con Gemini (codigo ' + code + '). Intenta de nuevo en unos segundos.';
    }

    const data = JSON.parse(bodyText);
    const candidate = data.candidates && data.candidates[0];
    if (!candidate || !candidate.content || !candidate.content.parts) {
      break;
    }

    const modelContent = candidate.content;
    const parts = modelContent.parts;
    const functionCalls = [];
    const textChunks = [];

    for (let i = 0; i < parts.length; i++) {
      if (parts[i].functionCall) {
        functionCalls.push(parts[i].functionCall);
      } else if (parts[i].text) {
        textChunks.push(parts[i].text);
      }
    }

    if (functionCalls.length === 0) {
      finalReply = textChunks.join('\n').trim() || 'Listo, procesado.';
      break;
    }

    // Preservar el turno del modelo intacto (incluyendo thoughtSignature si existe)
    contents.push(modelContent);

    const responseParts = [];
    for (let i = 0; i < functionCalls.length; i++) {
      const fc = functionCalls[i];
      const result = executeTool(fc.name, fc.args || {});
      const fr = {
        name: fc.name,
        response: result,
      };
      if (fc.id) {
        fr.id = fc.id;
      }
      responseParts.push({ functionResponse: fr });
    }
    contents.push({ role: 'user', parts: responseParts });
  }

  saveUserHistoryTurn(userId, historyUserSummary, finalReply);
  return finalReply;
}

function executeTool(name, args) {
  try {
    switch (name) {
      case 'agendar_en_tiempo_relativo': {
        const mins = Number(args.minutos || 0);
        const hrs = Number(args.horas || 0);
        const days = Number(args.dias || 0);
        const totalMs = ((days * 24 + hrs) * 60 + mins) * 60 * 1000;
        if (totalMs <= 0) {
          return { ok: false, error: 'El tiempo relativo debe ser mayor a 0.' };
        }
        const target = new Date(Date.now() + totalMs);
        const ev = createCalendarEvent(
          args.titulo,
          target,
          Number(args.duracion_minutos || 15),
          args.descripcion || '',
          0
        );
        return {
          ok: true,
          event_id: ev.id,
          titulo: ev.title,
          hora_programada: formatDateHuman(ev.startDate),
          aviso_telegram: 'Justo a la hora programada',
        };
      }

      case 'agendar_en_fecha_hora': {
        const start = parseLocalIso(args.fecha_hora_inicio);
        const lead =
          args.minutos_aviso_previo !== undefined && args.minutos_aviso_previo !== null
            ? Number(args.minutos_aviso_previo)
            : CONFIG.DEFAULT_LEAD_MINUTES;
        const ev = createCalendarEvent(
          args.titulo,
          start,
          Number(args.duracion_minutos || 30),
          args.descripcion || '',
          lead
        );
        return {
          ok: true,
          event_id: ev.id,
          titulo: ev.title,
          hora_programada: formatDateHuman(ev.startDate),
          minutos_aviso_previo: lead,
        };
      }

      case 'consultar_agenda': {
        let s = String(args.fecha_inicio || '').trim();
        let f = String(args.fecha_fin || '').trim();
        if (s.length === 10) s += 'T00:00:00';
        if (f.length === 10) f += 'T23:59:59';
        const events = listCalendarEvents(parseLocalIso(s), parseLocalIso(f));
        return { ok: true, total: events.length, eventos: simplifyEventsForAI(events) };
      }

      case 'buscar_eventos': {
        const now = new Date();
        const start = new Date(now.getTime() - 24 * 60 * 60 * 1000);
        const end = new Date(now.getTime() + 60 * 24 * 60 * 60 * 1000);
        const cal = CalendarApp.getDefaultCalendar();
        const raw = cal.getEvents(start, end, { search: String(args.texto || '').trim() });
        const events = raw.slice(0, 20).map(formatCalendarEvent);
        return { ok: true, total: events.length, eventos: simplifyEventsForAI(events) };
      }

      case 'reprogramar_evento': {
        const newStart = parseLocalIso(args.nueva_fecha_hora_inicio);
        const ev = rescheduleEvent(args.event_id, newStart);
        return {
          ok: true,
          event_id: ev.id,
          titulo: ev.title,
          nueva_hora: formatDateHuman(ev.startDate),
        };
      }

      case 'marcar_completado': {
        const ev = markEventDone(args.event_id);
        return { ok: true, event_id: ev.id, titulo: ev.title };
      }

      case 'eliminar_evento': {
        const cal = CalendarApp.getDefaultCalendar();
        const ev = cal.getEventById(args.event_id);
        if (!ev) return { ok: false, error: 'Evento no encontrado.' };
        ev.deleteEvent();
        return { ok: true, eliminado: args.event_id };
      }

      default:
        return { ok: false, error: 'Herramienta desconocida: ' + name };
    }
  } catch (err) {
    Logger.log('Error en herramienta ' + name + ': ' + err);
    return { ok: false, error: String(err.message || err) };
  }
}

// ============================================================================
// 6. OPERACIONES DE GOOGLE CALENDAR (nativo, sin OAuth externo)
// ============================================================================

function createCalendarEvent(title, startDate, durationMinutes, description, notifyBeforeMinutes) {
  const cal = CalendarApp.getDefaultCalendar();
  const duration = Math.max(5, durationMinutes || 15);
  const endDate = new Date(startDate.getTime() + duration * 60 * 1000);
  const lead = Math.max(0, notifyBeforeMinutes || 0);

  const ev = cal.createEvent(String(title || 'Recordatorio').trim(), startDate, endDate, {
    description: String(description || '').trim(),
  });
  ev.removeAllReminders();
  ev.addPopupReminder(lead);
  ev.setTag('created_by', 'telegram_bot');
  ev.setTag('tg_notified', 'false');
  ev.setTag('tg_done', 'false');
  ev.setTag('tg_notify_before', String(lead));

  return formatCalendarEvent(ev);
}

function listCalendarEvents(startDate, endDate) {
  const cal = CalendarApp.getDefaultCalendar();
  return cal.getEvents(startDate, endDate).slice(0, 40).map(formatCalendarEvent);
}

function markEventDone(eventId) {
  const cal = CalendarApp.getDefaultCalendar();
  const ev = cal.getEventById(eventId);
  if (!ev) throw new Error('Evento no encontrado en Google Calendar.');

  let title = ev.getTitle() || '(Sin titulo)';
  if (title.indexOf('✅') !== 0) {
    title = '✅ ' + title;
    ev.setTitle(title);
  }
  ev.setTag('tg_done', 'true');
  ev.setTag('tg_notified', 'true');
  return formatCalendarEvent(ev);
}

function snoozeEvent(eventId, minutes) {
  const cal = CalendarApp.getDefaultCalendar();
  const ev = cal.getEventById(eventId);
  if (!ev) throw new Error('Evento no encontrado en Google Calendar.');

  const oldStart = ev.getStartTime();
  const oldEnd = ev.getEndTime();
  const durationMs = Math.max(5 * 60 * 1000, oldEnd.getTime() - oldStart.getTime());

  const newStart = new Date(Date.now() + Math.max(1, minutes) * 60 * 1000);
  const newEnd = new Date(newStart.getTime() + durationMs);

  let title = ev.getTitle() || '(Sin titulo)';
  if (title.indexOf('✅ ') === 0) {
    ev.setTitle(title.substring(2).trim());
  }
  ev.setTime(newStart, newEnd);
  ev.setTag('tg_notified', 'false');
  ev.setTag('tg_done', 'false');
  ev.setTag('tg_notify_before', '0');

  return formatCalendarEvent(ev);
}

function rescheduleEvent(eventId, newStartDate) {
  const cal = CalendarApp.getDefaultCalendar();
  const ev = cal.getEventById(eventId);
  if (!ev) throw new Error('Evento no encontrado en Google Calendar.');

  const oldStart = ev.getStartTime();
  const oldEnd = ev.getEndTime();
  const durationMs = Math.max(5 * 60 * 1000, oldEnd.getTime() - oldStart.getTime());
  const newEnd = new Date(newStartDate.getTime() + durationMs);

  ev.setTime(newStartDate, newEnd);
  ev.setTag('tg_notified', 'false');
  ev.setTag('tg_done', 'false');
  return formatCalendarEvent(ev);
}

function formatCalendarEvent(ev) {
  const title = ev.getTitle() || '(Sin titulo)';
  const isAllDay = ev.isAllDayEvent();
  const startDate = ev.getStartTime();
  const endDate = ev.getEndTime();
  return {
    id: ev.getId(),
    title: title,
    description: ev.getDescription() || '',
    isAllDay: isAllDay,
    startDate: startDate,
    endDate: endDate,
    done: ev.getTag('tg_done') === 'true' || title.indexOf('✅') === 0,
  };
}

function simplifyEventsForAI(events) {
  return events.map(function (ev) {
    return {
      event_id: ev.id,
      titulo: ev.title,
      inicio: ev.isAllDay
        ? Utilities.formatDate(ev.startDate, CONFIG.TIMEZONE, 'yyyy-MM-dd')
        : Utilities.formatDate(ev.startDate, CONFIG.TIMEZONE, "yyyy-MM-dd'T'HH:mm:ss"),
      todo_el_dia: ev.isAllDay,
      completado: ev.done,
      descripcion: ev.description,
    };
  });
}

// ============================================================================
// 7. UTILIDADES DE TELEGRAM, MEMORIA Y FECHAS
// ============================================================================

function telegramApi(method, payload) {
  const url = 'https://api.telegram.org/bot' + CONFIG.TELEGRAM_BOT_TOKEN + '/' + method;
  const res = UrlFetchApp.fetch(url, {
    method: 'post',
    contentType: 'application/json',
    payload: JSON.stringify(payload || {}),
    muteHttpExceptions: true,
  });
  return JSON.parse(res.getContentText() || '{}');
}

function sendTelegramMessage(chatId, htmlText, replyMarkup) {
  const payload = {
    chat_id: chatId,
    text: htmlText,
    parse_mode: 'HTML',
  };
  if (replyMarkup) {
    payload.reply_markup = replyMarkup;
  }
  return telegramApi('sendMessage', payload);
}

function editTelegramMessage(chatId, messageId, htmlText) {
  return telegramApi('editMessageText', {
    chat_id: chatId,
    message_id: messageId,
    text: htmlText,
    parse_mode: 'HTML',
  });
}

function sendChatAction(chatId, action) {
  telegramApi('sendChatAction', { chat_id: chatId, action: action });
}

function downloadTelegramFileAsBase64(fileId) {
  const info = telegramApi('getFile', { file_id: fileId });
  if (!info.ok || !info.result || !info.result.file_path) {
    throw new Error('No se pudo descargar la nota de voz de Telegram.');
  }
  const fileUrl =
    'https://api.telegram.org/file/bot' + CONFIG.TELEGRAM_BOT_TOKEN + '/' + info.result.file_path;
  const blob = UrlFetchApp.fetch(fileUrl).getBlob();
  return { base64: Utilities.base64Encode(blob.getBytes()) };
}

function encodeEventRef(eventId) {
  if (Utilities.newBlob(eventId).getBytes().length <= 50) {
    return eventId;
  }
  const alias = '~' + Utilities.getUuid().replace(/-/g, '').substring(0, 12);
  CacheService.getScriptCache().put('evref_' + alias, eventId, 21600);
  return alias;
}

function decodeEventRef(ref) {
  if (ref.indexOf('~') === 0) {
    return CacheService.getScriptCache().get('evref_' + ref);
  }
  return ref;
}

function buildReminderKeyboard(eventId) {
  const ref = encodeEventRef(eventId);
  return {
    inline_keyboard: [
      [
        { text: '✅ Listo', callback_data: 'dn:' + ref },
        { text: '⏰ +10 min', callback_data: 'sn:10:' + ref },
      ],
      [
        { text: '⏰ +15 min', callback_data: 'sn:15:' + ref },
        { text: '⏰ +30 min', callback_data: 'sn:30:' + ref },
      ],
    ],
  };
}

function formatEventListHtml(events, heading) {
  if (!events || events.length === 0) {
    return '<b>' + escapeHtml(heading) + '</b>\n\nNo tienes eventos ni tareas registradas.';
  }
  const lines = ['<b>' + escapeHtml(heading) + '</b>\n'];
  for (let i = 0; i < events.length; i++) {
    const ev = events[i];
    const when = ev.isAllDay
      ? Utilities.formatDate(ev.startDate, CONFIG.TIMEZONE, 'dd/MM') + ' (Todo el dia)'
      : Utilities.formatDate(ev.startDate, CONFIG.TIMEZONE, 'dd/MM HH:mm');
    const status = ev.done && ev.title.indexOf('✅') !== 0 ? '✅ ' : '';
    lines.push('• <b>' + escapeHtml(when) + '</b> — ' + status + escapeHtml(ev.title));
  }
  return lines.join('\n');
}

function parseLocalIso(isoStr) {
  const clean = String(isoStr || '').trim();
  // Si ya trae zona horaria (Z o +HH:MM / -HH:MM), parsear directo
  if (/[zZ]$|[+-]\d{2}:\d{2}$/.test(clean)) {
    return new Date(clean);
  }
  // Obtener offset actual de la zona horaria configurada (ej. -05:00)
  const offset = Utilities.formatDate(new Date(), CONFIG.TIMEZONE, 'XXX');
  return new Date(clean + offset);
}

function getSpanishDayName(date) {
  const isoDay = parseInt(Utilities.formatDate(date, CONFIG.TIMEZONE, 'u'), 10); // 1=lun..7=dom
  const map = { 1: 'lunes', 2: 'martes', 3: 'miercoles', 4: 'jueves', 5: 'viernes', 6: 'sabado', 7: 'domingo' };
  return map[isoDay] || '';
}

function formatDateHuman(date) {
  return getSpanishDayName(date) + ' ' + Utilities.formatDate(date, CONFIG.TIMEZONE, 'dd/MM/yyyy HH:mm');
}

function formatHour(date) {
  return Utilities.formatDate(date, CONFIG.TIMEZONE, 'HH:mm');
}

function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function getUserHistory(userId) {
  const raw = CacheService.getScriptCache().get('hist_' + userId);
  if (!raw) return [];
  try {
    return JSON.parse(raw);
  } catch (e) {
    return [];
  }
}

function saveUserHistoryTurn(userId, userText, modelText) {
  const hist = getUserHistory(userId);
  hist.push({ role: 'user', parts: [{ text: String(userText || '') }] });
  hist.push({ role: 'model', parts: [{ text: String(modelText || '') }] });
  const trimmed = hist.slice(-8);
  CacheService.getScriptCache().put('hist_' + userId, JSON.stringify(trimmed), 1800);
}

function clearUserHistory(userId) {
  CacheService.getScriptCache().remove('hist_' + userId);
}
