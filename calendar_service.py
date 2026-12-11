from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/calendar"]


class CalendarAuthError(RuntimeError):
    """Error cuando faltan credenciales de Google Calendar."""


class CalendarService:
    """Cliente seguro (thread-safe) para usar Google Calendar como base de datos."""

    def __init__(
        self,
        credentials_file: Path,
        token_file: Path,
        calendar_id: str,
        timezone_name: str,
        tz: ZoneInfo,
    ) -> None:
        self.credentials_file = credentials_file
        self.token_file = token_file
        self.calendar_id = calendar_id
        self.timezone_name = timezone_name
        self.tz = tz
        self._lock = threading.Lock()
        self._creds: Credentials | None = None
        self._service: Any = None
        # Respaldo en memoria para evitar notificaciones duplicadas incluso en eventos de solo lectura
        self._notified_cache: set[tuple[str, str]] = set()

    def ensure_authenticated(self, interactive: bool = False) -> None:
        with self._lock:
            self._get_service_unlocked(interactive=interactive)

    def _get_service_unlocked(self, interactive: bool = False) -> Any:
        creds = self._creds

        if creds is None and self.token_file.exists():
            creds = Credentials.from_authorized_user_file(str(self.token_file), SCOPES)

        if creds and creds.expired and creds.refresh_token:
            logger.info("Refrescando token de Google Calendar...")
            creds.refresh(Request())
            self._save_token(creds)

        if not creds or not creds.valid:
            if not interactive:
                raise CalendarAuthError(
                    f"No existe una sesion activa de Google Calendar ({self.token_file.name}). "
                    "Ejecuta primero: python auth_google.py"
                )
            if not self.credentials_file.exists():
                raise CalendarAuthError(
                    f"No se encontro {self.credentials_file}. Descarga tus credenciales OAuth "
                    "de Google Cloud Console siguiendo el README.md."
                )
            flow = InstalledAppFlow.from_client_secrets_file(
                str(self.credentials_file), SCOPES
            )
            creds = flow.run_local_server(port=0)
            self._save_token(creds)

        if creds is not self._creds or self._service is None:
            self._creds = creds
            self._service = build(
                "calendar", "v3", credentials=creds, cache_discovery=False
            )

        return self._service

    def _save_token(self, creds: Credentials) -> None:
        self.token_file.write_text(creds.to_json(), encoding="utf-8")

    def normalize_dt(self, dt_or_iso: datetime | str) -> datetime:
        if isinstance(dt_or_iso, str):
            dt = datetime.fromisoformat(dt_or_iso.replace("Z", "+00:00"))
        else:
            dt = dt_or_iso

        if dt.tzinfo is None:
            return dt.replace(tzinfo=self.tz)
        return dt.astimezone(self.tz)

    def _format_event(self, raw: dict[str, Any]) -> dict[str, Any]:
        start_obj = raw.get("start", {})
        end_obj = raw.get("end", {})
        is_all_day = "date" in start_obj and "dateTime" not in start_obj
        private_props = raw.get("extendedProperties", {}).get("private", {})

        start_str = start_obj.get("dateTime") or start_obj.get("date", "")
        end_str = end_obj.get("dateTime") or end_obj.get("date", "")

        start_dt = None
        if not is_all_day and start_str:
            start_dt = self.normalize_dt(start_str)

        return {
            "id": raw.get("id", ""),
            "title": raw.get("summary", "(Sin titulo)"),
            "description": raw.get("description", ""),
            "start": start_str,
            "end": end_str,
            "start_dt": start_dt,
            "is_all_day": is_all_day,
            "html_link": raw.get("htmlLink", ""),
            "private_props": private_props,
            "done": private_props.get("tg_done") == "true"
            or raw.get("summary", "").startswith("✅"),
            "notified": private_props.get("tg_notified") == "true",
        }

    def create_event(
        self,
        title: str,
        start_dt: datetime | str,
        duration_minutes: int = 15,
        description: str = "",
        notify_before_minutes: int = 0,
    ) -> dict[str, Any]:
        start = self.normalize_dt(start_dt)
        duration = max(5, int(duration_minutes))
        end = start + timedelta(minutes=duration)
        lead = max(0, int(notify_before_minutes))

        body: dict[str, Any] = {
            "summary": title.strip(),
            "description": description.strip(),
            "start": {
                "dateTime": start.isoformat(),
                "timeZone": self.timezone_name,
            },
            "end": {
                "dateTime": end.isoformat(),
                "timeZone": self.timezone_name,
            },
            "reminders": {
                "useDefault": False,
                "overrides": [{"method": "popup", "minutes": lead}],
            },
            "extendedProperties": {
                "private": {
                    "created_by": "telegram_bot",
                    "tg_notified": "false",
                    "tg_done": "false",
                    "tg_notify_before": str(lead),
                }
            },
        }

        with self._lock:
            service = self._get_service_unlocked()
            created = (
                service.events()
                .insert(calendarId=self.calendar_id, body=body)
                .execute()
            )
        return self._format_event(created)

    def list_events(
        self,
        start_dt: datetime | str,
        end_dt: datetime | str,
        max_results: int = 40,
    ) -> list[dict[str, Any]]:
        start = self.normalize_dt(start_dt)
        end = self.normalize_dt(end_dt)

        with self._lock:
            service = self._get_service_unlocked()
            result = (
                service.events()
                .list(
                    calendarId=self.calendar_id,
                    timeMin=start.isoformat(),
                    timeMax=end.isoformat(),
                    maxResults=max_results,
                    singleEvents=True,
                    orderBy="startTime",
                )
                .execute()
            )

        items = result.get("items", [])
        return [
            self._format_event(ev)
            for ev in items
            if ev.get("status") != "cancelled"
        ]

    def search_events(
        self,
        query: str,
        days_back: int = 1,
        days_ahead: int = 60,
        max_results: int = 20,
    ) -> list[dict[str, Any]]:
        now = datetime.now(self.tz)
        time_min = now - timedelta(days=days_back)
        time_max = now + timedelta(days=days_ahead)

        with self._lock:
            service = self._get_service_unlocked()
            result = (
                service.events()
                .list(
                    calendarId=self.calendar_id,
                    q=query.strip(),
                    timeMin=time_min.isoformat(),
                    timeMax=time_max.isoformat(),
                    maxResults=max_results,
                    singleEvents=True,
                    orderBy="startTime",
                )
                .execute()
            )

        items = result.get("items", [])
        return [
            self._format_event(ev)
            for ev in items
            if ev.get("status") != "cancelled"
        ]

    def get_event(self, event_id: str) -> dict[str, Any]:
        with self._lock:
            service = self._get_service_unlocked()
            raw = (
                service.events()
                .get(calendarId=self.calendar_id, eventId=event_id)
                .execute()
            )
        return self._format_event(raw)

    def mark_event_notified(self, event_id: str, start_key: str = "") -> None:
        if start_key:
            self._notified_cache.add((event_id, start_key))
        try:
            with self._lock:
                service = self._get_service_unlocked()
                raw = (
                    service.events()
                    .get(calendarId=self.calendar_id, eventId=event_id)
                    .execute()
                )
                private = dict(raw.get("extendedProperties", {}).get("private", {}))
                private["tg_notified"] = "true"
                service.events().patch(
                    calendarId=self.calendar_id,
                    eventId=event_id,
                    body={"extendedProperties": {"private": private}},
                ).execute()
        except HttpError as exc:
            logger.warning(
                "No se pudo marcar tg_notified en Calendar para %s (puede ser solo lectura): %s",
                event_id,
                exc,
            )

    def mark_event_done(self, event_id: str) -> dict[str, Any]:
        with self._lock:
            service = self._get_service_unlocked()
            raw = (
                service.events()
                .get(calendarId=self.calendar_id, eventId=event_id)
                .execute()
            )
            title = raw.get("summary", "(Sin titulo)")
            if not title.startswith("✅"):
                title = f"✅ {title}"
            private = dict(raw.get("extendedProperties", {}).get("private", {}))
            private["tg_done"] = "true"
            private["tg_notified"] = "true"

            updated = (
                service.events()
                .patch(
                    calendarId=self.calendar_id,
                    eventId=event_id,
                    body={
                        "summary": title,
                        "extendedProperties": {"private": private},
                    },
                )
                .execute()
            )
        return self._format_event(updated)

    def snooze_event(self, event_id: str, minutes: int = 15) -> dict[str, Any]:
        now = datetime.now(self.tz)
        new_start = now + timedelta(minutes=max(1, int(minutes)))

        with self._lock:
            service = self._get_service_unlocked()
            raw = (
                service.events()
                .get(calendarId=self.calendar_id, eventId=event_id)
                .execute()
            )
            duration = timedelta(minutes=15)
            start_str = raw.get("start", {}).get("dateTime")
            end_str = raw.get("end", {}).get("dateTime")
            if start_str and end_str:
                old_start = self.normalize_dt(start_str)
                old_end = self.normalize_dt(end_str)
                if old_end > old_start:
                    duration = old_end - old_start

            new_end = new_start + duration
            title = raw.get("summary", "(Sin titulo)").removeprefix("✅ ").strip()
            private = dict(raw.get("extendedProperties", {}).get("private", {}))
            private["tg_notified"] = "false"
            private["tg_done"] = "false"
            private["tg_notify_before"] = "0"

            updated = (
                service.events()
                .patch(
                    calendarId=self.calendar_id,
                    eventId=event_id,
                    body={
                        "summary": title,
                        "start": {
                            "dateTime": new_start.isoformat(),
                            "timeZone": self.timezone_name,
                        },
                        "end": {
                            "dateTime": new_end.isoformat(),
                            "timeZone": self.timezone_name,
                        },
                        "extendedProperties": {"private": private},
                    },
                )
                .execute()
            )

        self._notified_cache.discard((event_id, start_str or ""))
        return self._format_event(updated)

    def reschedule_event(
        self,
        event_id: str,
        new_start_dt: datetime | str,
        duration_minutes: int | None = None,
    ) -> dict[str, Any]:
        new_start = self.normalize_dt(new_start_dt)

        with self._lock:
            service = self._get_service_unlocked()
            raw = (
                service.events()
                .get(calendarId=self.calendar_id, eventId=event_id)
                .execute()
            )
            if duration_minutes is not None:
                duration = timedelta(minutes=max(5, int(duration_minutes)))
            else:
                duration = timedelta(minutes=15)
                start_str = raw.get("start", {}).get("dateTime")
                end_str = raw.get("end", {}).get("dateTime")
                if start_str and end_str:
                    old_start = self.normalize_dt(start_str)
                    old_end = self.normalize_dt(end_str)
                    if old_end > old_start:
                        duration = old_end - old_start

            new_end = new_start + duration
            private = dict(raw.get("extendedProperties", {}).get("private", {}))
            private["tg_notified"] = "false"
            private["tg_done"] = "false"

            updated = (
                service.events()
                .patch(
                    calendarId=self.calendar_id,
                    eventId=event_id,
                    body={
                        "start": {
                            "dateTime": new_start.isoformat(),
                            "timeZone": self.timezone_name,
                        },
                        "end": {
                            "dateTime": new_end.isoformat(),
                            "timeZone": self.timezone_name,
                        },
                        "extendedProperties": {"private": private},
                    },
                )
                .execute()
            )
        return self._format_event(updated)

    def delete_event(self, event_id: str) -> None:
        with self._lock:
            service = self._get_service_unlocked()
            service.events().delete(
                calendarId=self.calendar_id, eventId=event_id
            ).execute()

    def get_due_events(
        self,
        now_dt: datetime | None = None,
        default_lead_minutes: int = 10,
    ) -> list[dict[str, Any]]:
        """Devuelve eventos con hora que ya deben recordarse por Telegram."""
        now = self.normalize_dt(now_dt or datetime.now(self.tz))
        lookback = now - timedelta(minutes=15)
        lookahead = now + timedelta(hours=24)

        events = self.list_events(lookback, lookahead, max_results=100)
        due: list[dict[str, Any]] = []

        for ev in events:
            if ev["is_all_day"] or ev["start_dt"] is None:
                continue
            if ev["done"] or ev["notified"]:
                continue
            if (ev["id"], ev["start"]) in self._notified_cache:
                continue

            raw_lead = ev["private_props"].get("tg_notify_before")
            if raw_lead is not None and raw_lead.isdigit():
                lead_minutes = int(raw_lead)
            else:
                lead_minutes = default_lead_minutes

            trigger_time = ev["start_dt"] - timedelta(minutes=lead_minutes)
            # Evitar recordar eventos muy viejos si el bot estuvo apagado horas
            if trigger_time <= now and ev["start_dt"] >= lookback:
                due.append(ev)

        return due
