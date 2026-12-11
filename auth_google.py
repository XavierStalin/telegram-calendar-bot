"""Script de autenticacion inicial para Google Calendar.

Ejecutalo una sola vez despues de guardar credentials.json en esta carpeta:
    python auth_google.py
"""

from datetime import datetime, timedelta

from calendar_service import CalendarAuthError, CalendarService
from config import load_settings


def main() -> None:
    settings = load_settings()
    calendar = CalendarService(
        credentials_file=settings.google_credentials_file,
        token_file=settings.google_token_file,
        calendar_id=settings.google_calendar_id,
        timezone_name=settings.timezone_name,
        tz=settings.tz,
    )

    try:
        print("Iniciando autenticacion con Google Calendar...")
        calendar.ensure_authenticated(interactive=True)
        print(f"Listo! Token guardado en: {settings.google_token_file}")

        now = datetime.now(settings.tz)
        events = calendar.list_events(now, now + timedelta(days=3), max_results=10)
        print(f"\nProximos eventos encontrados (3 dias): {len(events)}")
        for ev in events:
            print(f" - {ev['start']} | {ev['title']}")
    except CalendarAuthError as exc:
        print(f"\nError: {exc}")


if __name__ == "__main__":
    main()
