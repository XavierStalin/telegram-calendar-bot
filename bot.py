from __future__ import annotations

import asyncio
import html
import logging
import secrets
from datetime import datetime, time, timedelta
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from ai_agent import CalendarAIAgent
from calendar_service import CalendarAuthError, CalendarService
from config import Settings, load_settings

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# Mapa auxiliar para IDs de eventos largos (limite de callback_data de Telegram = 64 bytes)
EVENT_ID_ALIASES: dict[str, str] = {}


def _encode_event_ref(event_id: str) -> str:
    if len(event_id.encode("utf-8")) <= 50:
        return event_id
    alias = f"~{secrets.token_hex(6)}"
    EVENT_ID_ALIASES[alias] = event_id
    if len(EVENT_ID_ALIASES) > 500:
        oldest = next(iter(EVENT_ID_ALIASES))
        EVENT_ID_ALIASES.pop(oldest, None)
    return alias


def _decode_event_ref(ref: str) -> str | None:
    if ref.startswith("~"):
        return EVENT_ID_ALIASES.get(ref)
    return ref


def _build_reminder_keyboard(event_id: str) -> InlineKeyboardMarkup:
    ref = _encode_event_ref(event_id)
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Listo", callback_data=f"dn:{ref}"),
                InlineKeyboardButton("⏰ +10 min", callback_data=f"sn:10:{ref}"),
            ],
            [
                InlineKeyboardButton("⏰ +15 min", callback_data=f"sn:15:{ref}"),
                InlineKeyboardButton("⏰ +30 min", callback_data=f"sn:30:{ref}"),
            ],
        ]
    )


def _format_event_list(events: list[dict[str, Any]], settings: Settings, heading: str) -> str:
    if not events:
        return f"<b>{html.escape(heading)}</b>\n\nNo tienes eventos ni tareas registradas."

    lines = [f"<b>{html.escape(heading)}</b>\n"]
    for ev in events:
        title = html.escape(ev["title"])
        if ev["is_all_day"]:
            when = f"{ev['start']} (Todo el dia)"
        elif ev["start_dt"] is not None:
            when = ev["start_dt"].astimezone(settings.tz).strftime("%d/%m %H:%M")
        else:
            when = ev["start"]
        status = "✅ " if ev["done"] and not ev["title"].startswith("✅") else ""
        lines.append(f"• <b>{html.escape(when)}</b> — {status}{title}")

    return "\n".join(lines)


async def _check_access(update: Update, settings: Settings) -> bool:
    user = update.effective_user
    if user is None:
        return False

    if settings.allowed_telegram_user_id is None:
        if update.effective_message:
            await update.effective_message.reply_text(
                "Aun no has configurado tu ALLOWED_TELEGRAM_USER_ID en el archivo .env.\n\n"
                f"Tu ID de Telegram es: {user.id}\n\n"
                f"Agrega esta linea en .env y reinicia el bot:\n"
                f"ALLOWED_TELEGRAM_USER_ID={user.id}"
            )
        return False

    if user.id != settings.allowed_telegram_user_id:
        logger.warning("Intento de acceso no autorizado del usuario %s", user.id)
        if update.effective_message:
            await update.effective_message.reply_text(
                "Este bot es privado y solo responde a su propietario."
            )
        return False

    return True


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not await _check_access(update, settings):
        return

    text = (
        "Hola! Soy tu asistente de recordatorios conectado a <b>Google Calendar</b>.\n\n"
        "Puedes escribirme o mandarme una <b>nota de voz</b> de forma natural:\n"
        "• <i>En 15 minutos apaga la estufa</i>\n"
        "• <i>En 2 horas enviar el correo</i>\n"
        "• <i>En 3 dias pagar el internet</i>\n"
        "• <i>Manana a las 4pm reunion de proyecto</i>\n"
        "• <i>Que tengo hoy?</i> / <i>Que tengo esta semana?</i>\n\n"
        "Comandos rapidos:\n"
        "/hoy — Ver tu agenda de hoy\n"
        "/semana — Ver los proximos 7 dias\n"
        "/limpiar — Reiniciar memoria de la conversacion\n"
        "/ayuda — Ver ejemplos"
    )
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)


async def cmd_ayuda(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await cmd_start(update, context)


async def cmd_hoy(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not await _check_access(update, settings):
        return

    calendar: CalendarService = context.bot_data["calendar"]
    now = datetime.now(settings.tz)
    start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_of_day = now.replace(hour=23, minute=59, second=59, microsecond=0)

    events = await asyncio.to_thread(calendar.list_events, start_of_day, end_of_day)
    msg = _format_event_list(events, settings, f"Agenda de hoy ({now.strftime('%d/%m/%Y')})")
    await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)


async def cmd_semana(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not await _check_access(update, settings):
        return

    calendar: CalendarService = context.bot_data["calendar"]
    now = datetime.now(settings.tz)
    start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_week = start_of_day + timedelta(days=7)

    events = await asyncio.to_thread(calendar.list_events, start_of_day, end_week)
    msg = _format_event_list(events, settings, "Proximos 7 dias")
    await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)


async def cmd_limpiar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not await _check_access(update, settings):
        return

    agent: CalendarAIAgent = context.bot_data["agent"]
    agent.clear_history(update.effective_user.id)
    await update.effective_message.reply_text(
        "Memoria de conversacion limpiada. Tu Google Calendar sigue intacto."
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not await _check_access(update, settings):
        return

    message = update.effective_message
    if not message or not message.text:
        return

    agent: CalendarAIAgent = context.bot_data["agent"]
    await context.bot.send_chat_action(
        chat_id=update.effective_chat.id, action=ChatAction.TYPING
    )

    try:
        reply = await asyncio.to_thread(
            agent.process_text, update.effective_user.id, message.text
        )
        await message.reply_text(reply)
    except Exception as exc:
        logger.exception("Error procesando texto")
        await message.reply_text(
            f"Ocurrio un error al procesar tu solicitud: {exc}"
        )


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if not await _check_access(update, settings):
        return

    message = update.effective_message
    if not message or not message.voice:
        return

    agent: CalendarAIAgent = context.bot_data["agent"]
    await context.bot.send_chat_action(
        chat_id=update.effective_chat.id, action=ChatAction.TYPING
    )

    try:
        voice_file = await context.bot.get_file(message.voice.file_id)
        audio_bytes = bytes(await voice_file.download_as_bytearray())
        mime_type = message.voice.mime_type or "audio/ogg"
        reply = await asyncio.to_thread(
            agent.process_audio, update.effective_user.id, audio_bytes, mime_type
        )
        await message.reply_text(reply)
    except Exception as exc:
        logger.exception("Error procesando nota de voz")
        await message.reply_text(
            f"Ocurrio un error al procesar tu nota de voz: {exc}"
        )


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    query = update.callback_query
    if query is None:
        return

    if (
        settings.allowed_telegram_user_id is None
        or update.effective_user is None
        or update.effective_user.id != settings.allowed_telegram_user_id
    ):
        await query.answer("No autorizado.", show_alert=True)
        return

    await query.answer()
    calendar: CalendarService = context.bot_data["calendar"]
    data = query.data or ""

    try:
        if data.startswith("dn:"):
            ref = data[3:]
            event_id = _decode_event_ref(ref)
            if not event_id:
                await query.edit_message_text("Este boton expiro. Pidemelo por texto.")
                return
            ev = await asyncio.to_thread(calendar.mark_event_done, event_id)
            await query.edit_message_text(
                f"✅ Marcado como completado en Google Calendar:\n<b>{html.escape(ev['title'])}</b>",
                parse_mode=ParseMode.HTML,
            )
            return

        if data.startswith("sn:"):
            _, mins_str, ref = data.split(":", 2)
            minutes = int(mins_str)
            event_id = _decode_event_ref(ref)
            if not event_id:
                await query.edit_message_text("Este boton expiro. Pidemelo por texto.")
                return
            ev = await asyncio.to_thread(calendar.snooze_event, event_id, minutes)
            when = (
                ev["start_dt"].astimezone(settings.tz).strftime("%H:%M")
                if ev["start_dt"]
                else ev["start"]
            )
            await query.edit_message_text(
                f"⏰ Pospuesto <b>{minutes} min</b> en Google Calendar.\n"
                f"<b>{html.escape(ev['title'])}</b>\n"
                f"Te vuelvo a avisar a las <b>{html.escape(when)}</b>.",
                parse_mode=ParseMode.HTML,
            )
    except Exception as exc:
        logger.exception("Error ejecutando boton interactivo")
        await query.edit_message_text(f"No se pudo actualizar el evento: {exc}")


async def job_check_upcoming_events(context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if settings.allowed_telegram_user_id is None:
        return

    calendar: CalendarService = context.bot_data["calendar"]
    now = datetime.now(settings.tz)

    try:
        due_events = await asyncio.to_thread(
            calendar.get_due_events, now, settings.default_lead_minutes
        )
    except Exception:
        logger.exception("Error consultando eventos pendientes en Google Calendar")
        return

    for ev in due_events:
        title = html.escape(ev["title"])
        when = (
            ev["start_dt"].astimezone(settings.tz).strftime("%H:%M")
            if ev["start_dt"]
            else ev["start"]
        )
        desc = (ev.get("description") or "").strip()
        extra = f"\n📝 {html.escape(desc)}" if desc else ""

        text = (
            f"🔔 <b>Recordatorio</b>\n\n"
            f"<b>{title}</b>\n"
            f"🕒 Hora: <b>{html.escape(when)}</b>"
            f"{extra}"
        )

        try:
            await context.bot.send_message(
                chat_id=settings.allowed_telegram_user_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=_build_reminder_keyboard(ev["id"]),
            )
            await asyncio.to_thread(
                calendar.mark_event_notified, ev["id"], ev["start"]
            )
            logger.info("Recordatorio enviado: %s (%s)", ev["title"], when)
        except Exception:
            logger.exception("Error enviando recordatorio de %s", ev["id"])


async def job_morning_summary(context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.bot_data["settings"]
    if settings.allowed_telegram_user_id is None:
        return

    calendar: CalendarService = context.bot_data["calendar"]
    now = datetime.now(settings.tz)
    start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_of_day = now.replace(hour=23, minute=59, second=59, microsecond=0)

    try:
        events = await asyncio.to_thread(calendar.list_events, start_of_day, end_of_day)
        msg = _format_event_list(
            events, settings, f"☀️ Buenos dias! Tu agenda de hoy ({now.strftime('%d/%m/%Y')})"
        )
        await context.bot.send_message(
            chat_id=settings.allowed_telegram_user_id,
            text=msg,
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        logger.exception("Error enviando resumen matutino")


def _schedule_jobs(app: Application, settings: Settings) -> None:
    job_queue = app.job_queue
    if job_queue is None:
        logger.warning("JobQueue no disponible; instala python-telegram-bot[job-queue].")
        return

    job_queue.run_repeating(
        job_check_upcoming_events,
        interval=settings.check_interval_seconds,
        first=10,
        name="calendar_watcher",
    )

    if settings.morning_summary_time:
        try:
            hour_str, minute_str = settings.morning_summary_time.split(":")
            summary_time = time(
                hour=int(hour_str),
                minute=int(minute_str),
                tzinfo=settings.tz,
            )
            job_queue.run_daily(
                job_morning_summary,
                time=summary_time,
                name="morning_summary",
            )
            logger.info(
                "Resumen matutino programado todos los dias a las %s (%s)",
                settings.morning_summary_time,
                settings.timezone_name,
            )
        except ValueError:
            logger.warning(
                "MORNING_SUMMARY_TIME invalido (%s). Usa formato HH:MM.",
                settings.morning_summary_time,
            )


def main() -> None:
    settings = load_settings()

    if not settings.telegram_bot_token:
        raise SystemExit(
            "Falta TELEGRAM_BOT_TOKEN en .env. Copia .env.example a .env y completalo."
        )
    if not settings.gemini_api_key:
        raise SystemExit(
            "Falta GEMINI_API_KEY en .env. Consiguela gratis en https://aistudio.google.com/apikey"
        )

    calendar = CalendarService(
        credentials_file=settings.google_credentials_file,
        token_file=settings.google_token_file,
        calendar_id=settings.google_calendar_id,
        timezone_name=settings.timezone_name,
        tz=settings.tz,
    )

    try:
        calendar.ensure_authenticated(interactive=False)
    except CalendarAuthError as exc:
        raise SystemExit(f"\n{exc}\n")

    agent = CalendarAIAgent(
        api_key=settings.gemini_api_key,
        model_name=settings.gemini_model,
        calendar=calendar,
        timezone_name=settings.timezone_name,
        tz=settings.tz,
        default_lead_minutes=settings.default_lead_minutes,
    )

    app = Application.builder().token(settings.telegram_bot_token).build()
    app.bot_data["settings"] = settings
    app.bot_data["calendar"] = calendar
    app.bot_data["agent"] = agent

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("ayuda", cmd_ayuda))
    app.add_handler(CommandHandler("hoy", cmd_hoy))
    app.add_handler(CommandHandler("semana", cmd_semana))
    app.add_handler(CommandHandler("limpiar", cmd_limpiar))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    _schedule_jobs(app, settings)

    logger.info(
        "Bot iniciado (zona horaria: %s, revision cada %ss)...",
        settings.timezone_name,
        settings.check_interval_seconds,
    )
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
