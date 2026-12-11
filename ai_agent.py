from __future__ import annotations

import logging
from collections import deque
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types

from calendar_service import CalendarService

logger = logging.getLogger(__name__)

DIAS_ES = [
    "lunes",
    "martes",
    "miercoles",
    "jueves",
    "viernes",
    "sabado",
    "domingo",
]


def _format_dt_human(dt: datetime) -> str:
    dia = DIAS_ES[dt.weekday()]
    return f"{dia} {dt.strftime('%d/%m/%Y %H:%M')}"


class CalendarAIAgent:
    """Agente conversacional con Gemini que administra Google Calendar por texto o audio."""

    def __init__(
        self,
        api_key: str,
        model_name: str,
        calendar: CalendarService,
        timezone_name: str,
        tz: ZoneInfo,
        default_lead_minutes: int = 10,
    ) -> None:
        self.client = genai.Client(api_key=api_key)
        self.model_name = model_name
        self.calendar = calendar
        self.timezone_name = timezone_name
        self.tz = tz
        self.default_lead_minutes = default_lead_minutes
        # Historial corto de texto por usuario para entender seguimientos ("cambialo a las 5pm")
        self._history: dict[int, deque[types.Content]] = {}
        self._tools = self._build_tools()

    def clear_history(self, user_id: int) -> None:
        self._history.pop(user_id, None)

    def _build_system_instruction(self) -> str:
        now = datetime.now(self.tz)
        dia = DIAS_ES[now.weekday()]
        return (
            "Eres un asistente personal conciso, amigable y practico en Telegram que ayuda al usuario "
            "a no olvidar sus tareas, recordatorios cortos, reuniones y eventos usando Google Calendar "
            "como unica base de datos.\n\n"
            f"Fecha y hora actual del usuario: {dia} {now.strftime('%Y-%m-%d %H:%M:%S')} "
            f"(Zona horaria: {self.timezone_name}).\n\n"
            "Reglas importantes:\n"
            "1. Cuando el usuario pida un recordatorio en tiempo relativo (ej. 'en 15 minutos...', "
            "'en 2 horas...', 'en 3 dias...'), USA SIEMPRE la herramienta `agendar_en_tiempo_relativo` "
            "para que el calculo sea exacto.\n"
            "2. Cuando el usuario indique una fecha u hora concreta (ej. 'hoy a las 8pm', 'manana a las 4pm', "
            "'el viernes a las 10am'), USA `agendar_en_fecha_hora` con formato ISO `YYYY-MM-DDTHH:MM:SS`.\n"
            "   - Si es un recordatorio puntual corto ('recuerdame a las 8pm tomar la pastilla'), pon "
            "`minutos_aviso_previo=0` y `duracion_minutos=15`.\n"
            "   - Si es una reunion, clase o cita, pon `minutos_aviso_previo` segun pida el usuario "
            f"(o {self.default_lead_minutes} por defecto) y `duracion_minutos=60` si no especifica.\n"
            "3. Cuando pregunte que tiene pendiente, hoy, manana o esta semana, usa `consultar_agenda` "
            "o `buscar_eventos`.\n"
            "4. Si pide reprogramar, completar o eliminar un evento y no tienes el `event_id`, buscalo "
            "primero con `buscar_eventos` o `consultar_agenda`.\n"
            "5. Responde siempre en espanol, de forma breve y clara, confirmando titulo, dia y hora exacta.\n"
            "6. Si el mensaje es una nota de voz, responde directamente a lo que pidio el usuario."
        )

    def _build_tools(self) -> list[Any]:
        calendar = self.calendar
        tz = self.tz

        def _simplify_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
            simplified = []
            for ev in events:
                simplified.append(
                    {
                        "event_id": ev["id"],
                        "titulo": ev["title"],
                        "inicio": ev["start"],
                        "fin": ev["end"],
                        "todo_el_dia": ev["is_all_day"],
                        "completado": ev["done"],
                        "descripcion": ev["description"],
                    }
                )
            return simplified

        def agendar_en_tiempo_relativo(
            titulo: str,
            minutos: int = 0,
            horas: int = 0,
            dias: int = 0,
            duracion_minutos: int = 15,
            descripcion: str = "",
        ) -> dict[str, Any]:
            """Agenda un recordatorio o tarea en Google Calendar a partir de ahora (en X min, horas o dias)."""
            now = datetime.now(tz)
            delta = timedelta(days=dias, hours=horas, minutes=minutos)
            if delta.total_seconds() <= 0:
                return {
                    "ok": False,
                    "error": "El tiempo relativo debe ser mayor a 0.",
                }
            target = now + delta
            ev = calendar.create_event(
                title=titulo,
                start_dt=target,
                duration_minutes=duracion_minutos,
                description=descripcion,
                notify_before_minutes=0,
            )
            return {
                "ok": True,
                "event_id": ev["id"],
                "titulo": ev["title"],
                "hora_programada": _format_dt_human(target),
                "inicio_iso": ev["start"],
                "aviso_telegram": "Justo a la hora programada",
            }

        def agendar_en_fecha_hora(
            titulo: str,
            fecha_hora_inicio: str,
            duracion_minutos: int = 30,
            descripcion: str = "",
            minutos_aviso_previo: int = 10,
        ) -> dict[str, Any]:
            """Agenda un evento, reunion o tarea en Google Calendar en una fecha y hora especifica (YYYY-MM-DDTHH:MM:SS)."""
            start = calendar.normalize_dt(fecha_hora_inicio)
            ev = calendar.create_event(
                title=titulo,
                start_dt=start,
                duration_minutes=duracion_minutos,
                description=descripcion,
                notify_before_minutes=minutos_aviso_previo,
            )
            return {
                "ok": True,
                "event_id": ev["id"],
                "titulo": ev["title"],
                "hora_programada": _format_dt_human(start),
                "inicio_iso": ev["start"],
                "minutos_aviso_previo": minutos_aviso_previo,
            }

        def consultar_agenda(fecha_inicio: str, fecha_fin: str) -> dict[str, Any]:
            """Consulta los eventos y tareas de Google Calendar entre fecha_inicio y fecha_fin (formato YYYY-MM-DD o YYYY-MM-DDTHH:MM:SS)."""
            if len(fecha_inicio.strip()) == 10:
                fecha_inicio = f"{fecha_inicio.strip()}T00:00:00"
            if len(fecha_fin.strip()) == 10:
                fecha_fin = f"{fecha_fin.strip()}T23:59:59"
            events = calendar.list_events(fecha_inicio, fecha_fin)
            return {
                "ok": True,
                "total": len(events),
                "eventos": _simplify_events(events),
            }

        def buscar_eventos(texto: str) -> dict[str, Any]:
            """Busca eventos en Google Calendar que coincidan con una palabra clave."""
            events = calendar.search_events(texto)
            return {
                "ok": True,
                "total": len(events),
                "eventos": _simplify_events(events),
            }

        def reprogramar_evento(
            event_id: str, nueva_fecha_hora_inicio: str
        ) -> dict[str, Any]:
            """Cambia la fecha y hora de un evento existente en Google Calendar usando su event_id."""
            ev = calendar.reschedule_event(event_id, nueva_fecha_hora_inicio)
            start = calendar.normalize_dt(ev["start"]) if ev["start"] else None
            return {
                "ok": True,
                "event_id": ev["id"],
                "titulo": ev["title"],
                "nueva_hora": _format_dt_human(start) if start else ev["start"],
            }

        def marcar_completado(event_id: str) -> dict[str, Any]:
            """Marca un evento o tarea en Google Calendar como completado."""
            ev = calendar.mark_event_done(event_id)
            return {
                "ok": True,
                "event_id": ev["id"],
                "titulo": ev["title"],
            }

        def eliminar_evento(event_id: str) -> dict[str, Any]:
            """Elimina un evento de Google Calendar usando su event_id."""
            calendar.delete_event(event_id)
            return {"ok": True, "eliminado": event_id}

        return [
            agendar_en_tiempo_relativo,
            agendar_en_fecha_hora,
            consultar_agenda,
            buscar_eventos,
            reprogramar_evento,
            marcar_completado,
            eliminar_evento,
        ]

    def _get_user_history(self, user_id: int) -> deque[types.Content]:
        if user_id not in self._history:
            self._history[user_id] = deque(maxlen=10)
        return self._history[user_id]

    def process_text(self, user_id: int, text: str) -> str:
        history = self._get_user_history(user_id)
        user_content = types.Content(
            role="user", parts=[types.Part.from_text(text=text)]
        )
        reply = self._run_model(list(history) + [user_content])
        history.append(user_content)
        history.append(
            types.Content(role="model", parts=[types.Part.from_text(text=reply)])
        )
        return reply

    def process_audio(self, user_id: int, audio_bytes: bytes, mime_type: str = "audio/ogg") -> str:
        history = self._get_user_history(user_id)
        audio_content = types.Content(
            role="user",
            parts=[
                types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                types.Part.from_text(
                    text="Escucha esta nota de voz del usuario y ejecuta lo que pide en Google Calendar."
                ),
            ],
        )
        reply = self._run_model(list(history) + [audio_content])
        # Guardamos solo referencia textual en memoria para no acumular bytes de audio
        history.append(
            types.Content(
                role="user",
                parts=[types.Part.from_text(text="[El usuario envio una nota de voz]")],
            )
        )
        history.append(
            types.Content(role="model", parts=[types.Part.from_text(text=reply)])
        )
        return reply

    def _run_model(self, contents: list[types.Content]) -> str:
        config = types.GenerateContentConfig(
            system_instruction=self._build_system_instruction(),
            tools=self._tools,
            temperature=0.2,
        )
        response = self.client.models.generate_content(
            model=self.model_name,
            contents=contents,
            config=config,
        )
        text = (response.text or "").strip()
        return text or "Listo, procesado."
