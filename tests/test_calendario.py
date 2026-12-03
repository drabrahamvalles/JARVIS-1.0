import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from app import calendario
from app.calendario import (
    CalendarioNoConfigurado,
    GoogleCalendar,
    calendar_ids_from_env,
    decode_event_id,
)
from app.confirmacion import es_confirmacion
from app.context import ToolContext
from app.storage import LocalStore
from app.tools.borrar_evento import borrar_evento
from app.tools.consultar_agenda import consultar_agenda

CALENDARS = ("principal@example.com", "otro@example.com")
FLIGHT = {
    "id": "vuelo123",
    "status": "confirmed",
    "summary": "Vuelo MZT → MTY (VB 1151 / VB 1126)",
    "location": "Aeropuerto de Mazatlán",
    "start": {"dateTime": "2026-10-25T12:13:00-07:00"},
    "end": {"dateTime": "2026-10-25T17:35:00-07:00"},
}
CONGRESS = {
    "id": "congreso9",
    "summary": "Congreso de Psiquiatría",
    "start": {"date": "2026-11-05"},
    "end": {"date": "2026-11-07"},
}


class FakeGoogle:
    def __init__(self, items_by_calendar):
        self.items = items_by_calendar
        self.requests = []
        self.deleted = []
        self.created = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["Authorization"] == "Bearer token-de-prueba"
        parts = request.url.path.split("/")
        calendar = httpx.URL(f"https://x/{parts[4]}").path[1:]
        calendar = calendar.replace("%40", "@")
        items = self.items.get(calendar)
        if items is None:
            return httpx.Response(404)
        if request.method == "GET" and parts[-1] == "events":
            return httpx.Response(200, json={"items": items})
        if request.method == "POST" and parts[-1] == "events":
            assert request.url.params["sendUpdates"] == "none"
            body = json.loads(request.content)
            created = {"id": f"nuevo{len(self.requests)}", **body}
            self.created.append(body)
            items.append(created)
            return httpx.Response(200, json=created)
        event = next((item for item in items if item["id"] == parts[-1]), None)
        if event is None:
            return httpx.Response(404)
        if request.method == "DELETE":
            assert request.url.params["sendUpdates"] == "none"
            self.deleted.append(event["id"])
            items.remove(event)
            return httpx.Response(204)
        return httpx.Response(200, json=event)


@pytest.fixture
def google(monkeypatch):
    fake = FakeGoogle(
        {CALENDARS[0]: [FLIGHT.copy(), CONGRESS.copy()], CALENDARS[1]: [FLIGHT.copy()]}
    )
    client = GoogleCalendar(
        CALENDARS,
        credentials=SimpleNamespace(valid=True, token="token-de-prueba"),
        transport=httpx.MockTransport(fake.handler),
    )
    calendario.set_calendar(client)
    yield fake
    calendario.set_calendar(None)


def context_for(tmp_path, *, request_id="peticion-1", text="", zone="America/Mazatlan"):
    store = LocalStore("principal", tmp_path / "estado.json")
    return ToolContext(
        zone, "coordenadas", "Monterrey", store=store, solicitud_id=request_id, texto_usuario=text
    )


def test_calendar_ids_come_from_environment():
    assert calendar_ids_from_env({"JARVIS_CALENDARIOS": " a@x.com, ,b@y.com "}) == (
        "a@x.com",
        "b@y.com",
    )
    assert calendar_ids_from_env({}) == ()
    with pytest.raises(ValueError):
        calendar_ids_from_env({"JARVIS_CALENDARIOS": "a/../b"})
    with pytest.raises(CalendarioNoConfigurado):
        GoogleCalendar(())


def test_event_ids_are_validated():
    assert decode_event_id("1:abc_123") == (1, "abc_123")
    for value in ("abc", "x:abc", "1:", "1:a/b"):
        with pytest.raises(ValueError):
            decode_event_id(value)


async def test_agenda_lists_local_times_dedupes_and_handles_all_day(google, tmp_path):
    result = await consultar_agenda(
        "2026-10-20", "2026-11-10", None, context=context_for(tmp_path, zone="America/Monterrey")
    )
    assert result["ok"] is True
    assert result["eventos"] == [
        {
            "id": "0:vuelo123",
            "titulo": "Vuelo MZT → MTY (VB 1151 / VB 1126)",
            # 12:13 en Mazatlán son las 13:13 en Monterrey.
            "inicio": "2026-10-25 13:13",
            "fin": "2026-10-25 18:35",
            "todo_el_dia": False,
            "lugar": "Aeropuerto de Mazatlán",
        },
        {
            "id": "0:congreso9",
            "titulo": "Congreso de Psiquiatría",
            "inicio": "2026-11-05",
            "fin": "2026-11-06",
            "todo_el_dia": True,
            "lugar": None,
        },
    ]
    params = google.requests[0].url.params
    assert params["singleEvents"] == "true"
    assert params["timeZone"] == "America/Monterrey"
    assert params["timeMin"] == "2026-10-20T00:00:00-06:00"
    assert "q" not in params


async def test_agenda_search_text_and_limits(google, tmp_path):
    context = context_for(tmp_path)
    await consultar_agenda("2026-10-25", "2026-10-25", " vuelo ", context=context)
    assert google.requests[-1].url.params["q"] == "vuelo"
    too_long = await consultar_agenda("2026-01-01", "2026-03-01", None, context=context)
    assert too_long["ok"] is False
    invalid = await consultar_agenda("mañana", "2026-03-01", None, context=context)
    assert invalid["ok"] is False


async def test_unshared_calendar_is_skipped(tmp_path, monkeypatch):
    fake = FakeGoogle({CALENDARS[0]: [CONGRESS.copy()]})
    calendario.set_calendar(
        GoogleCalendar(
            CALENDARS,
            credentials=SimpleNamespace(valid=True, token="token-de-prueba"),
            transport=httpx.MockTransport(fake.handler),
        )
    )
    try:
        result = await consultar_agenda(
            "2026-11-01", "2026-11-30", None, context=context_for(tmp_path)
        )
    finally:
        calendario.set_calendar(None)
    assert [event["titulo"] for event in result["eventos"]] == ["Congreso de Psiquiatría"]


async def test_agenda_without_configuration_says_so(tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_CALENDARIOS", raising=False)
    calendario.set_calendar(None)
    result = await consultar_agenda("2026-11-01", "2026-11-02", None, context=context_for(tmp_path))
    assert result == {"ok": False, "mensaje": "El calendario todavía no está conectado a JARVIS."}


async def test_delete_right_away_without_confirmation(google, tmp_path):
    context = context_for(tmp_path, text="borra la misa de mañana")
    result = await borrar_evento(["0:vuelo123"], context=context)
    assert result == {
        "ok": True,
        "borrados": [
            {"titulo": "Vuelo MZT → MTY (VB 1151 / VB 1126)", "inicio": "2026-10-25 12:13"}
        ],
    }
    assert google.deleted == ["vuelo123"]


async def test_several_events_are_deleted_at_once(google, tmp_path):
    result = await borrar_evento(
        ["0:vuelo123", "0:congreso9", "0:vuelo123"], context=context_for(tmp_path)
    )
    assert [event["titulo"] for event in result["borrados"]] == [
        "Vuelo MZT → MTY (VB 1151 / VB 1126)",
        "Congreso de Psiquiatría",
    ]
    assert google.deleted == ["vuelo123", "congreso9"]


async def test_too_many_events_at_once(google, tmp_path):
    ids = [f"0:evento{number}" for number in range(11)]
    result = await borrar_evento(ids, context=context_for(tmp_path))
    assert result["ok"] is False and google.requests == []


async def test_missing_or_invalid_event_deletes_nothing(google, tmp_path):
    context = context_for(tmp_path)
    assert (await borrar_evento(["0:noexiste"], context=context))["ok"] is False
    assert (await borrar_evento(["basura"], context=context))["ok"] is False
    assert (await borrar_evento(["7:vuelo123"], context=context))["ok"] is False
    assert (await borrar_evento([], context=context))["ok"] is False
    # Si uno de varios no existe, no se borra ninguno.
    mixed = await borrar_evento(["0:vuelo123", "0:noexiste"], context=context)
    assert mixed["ok"] is False
    assert google.deleted == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Sí, bórralo", True),
        ("adelante", True),
        ("confirmo", True),
        ("no", False),
        ("mejor no, gracias", False),
        ("¿cuál vuelo?", False),
        ("sí... no, espera", False),
    ],
)
def test_confirmation_phrases(text, expected):
    assert es_confirmacion(text) is expected


def test_calendar_day_bounds_are_inclusive():
    assert calendario.parse_local_day("2026-11-05") == date(2026, 11, 5)


async def test_brain_gives_each_request_its_own_id(config):
    from unittest.mock import AsyncMock

    from app.brain import Brain
    from app.registry import ToolRegistry
    from app.schemas import AskRequest
    from tests.test_brain import CONTEXT, response

    seen = []
    registry = ToolRegistry.discover()
    original = registry.execute

    async def spy(name, arguments, context):
        seen.append((context.solicitud_id, context.texto_usuario))
        return json.dumps({"ok": True})

    registry.execute = spy
    call = SimpleNamespace(
        type="function_call", name="obtener_hora_actual", arguments="{}", call_id="c"
    )
    create = AsyncMock(
        side_effect=[response(output=[call]), response(), response(output=[call]), response()]
    )
    brain = Brain(SimpleNamespace(responses=SimpleNamespace(create=create)), config, "P", registry)
    await brain.ask(AskRequest(texto="¿qué tengo mañana?"), CONTEXT)
    await brain.ask(AskRequest(texto="sí"), CONTEXT)
    assert seen[0][1] == "¿qué tengo mañana?" and seen[1][1] == "sí"
    assert seen[0][0] and seen[1][0] and seen[0][0] != seen[1][0]
    registry.execute = original


async def test_create_event_with_time_default_duration_and_all_day(google, tmp_path):
    from app.tools.crear_evento import crear_evento

    context = context_for(tmp_path, zone="America/Monterrey")
    future = (datetime.now(UTC) + timedelta(days=3)).date()
    timed = await crear_evento(
        "  Cita con el dentista ", f"{future} 17:00", None, "Consultorio", context=context
    )
    assert timed["ok"] is True
    assert timed["evento"]["inicio"] == f"{future} 17:00"
    assert timed["evento"]["fin"] == f"{future} 18:00"
    body = google.created[0]
    assert body["summary"] == "Cita con el dentista"
    assert body["start"]["timeZone"] == "America/Monterrey"
    assert body["location"] == "Consultorio"

    all_day = await crear_evento("Congreso", future.isoformat(), None, None, context=context)
    assert all_day["evento"]["todo_el_dia"] is True
    assert google.created[1]["end"] == {"date": (future + timedelta(days=1)).isoformat()}


async def test_create_event_rejects_bad_input(google, tmp_path):
    from app.tools.crear_evento import crear_evento

    context = context_for(tmp_path)
    future = (datetime.now(UTC) + timedelta(days=3)).date()
    assert (await crear_evento("", f"{future} 10:00", None, None, context=context))["ok"] is False
    assert (await crear_evento("X", "el martes", None, None, context=context))["ok"] is False
    assert (await crear_evento("X", "2020-01-01 10:00", None, None, context=context))["ok"] is False
    assert (await crear_evento("X", f"{future} 10:00", f"{future} 09:00", None, context=context))[
        "ok"
    ] is False
    assert (await crear_evento("X", f"{future} 10:00", str(future), None, context=context))[
        "ok"
    ] is False
    assert google.created == []


async def test_create_event_twice_does_not_duplicate(google, tmp_path):
    from app.tools.crear_evento import crear_evento

    context = context_for(tmp_path, zone="America/Monterrey")
    future = (datetime.now(UTC) + timedelta(days=3)).date()
    first = await crear_evento("Cena con la abuela", f"{future} 19:00", None, None, context=context)
    again = await crear_evento(
        "cena con la  abuela", f"{future} 19:00", None, None, context=context
    )
    assert first["ok"] is True and again == {**again, "ok": True, "ya_existia": True}
    assert len(google.created) == 1
    # Otra hora sí es otro evento.
    await crear_evento("Cena con la abuela", f"{future} 21:00", None, None, context=context)
    assert len(google.created) == 2


@pytest.mark.parametrize(
    "raw, expected",
    [
        ({"summary": "Junta de residentes", "location": "https://us02web.zoom.us/j/123"}, "Zoom"),
        ({"summary": "Clase por Zoom"}, "Zoom"),
        (
            {"summary": "Sesión", "description": "Únete: https://meet.google.com/abc-defg-hij"},
            "Google Meet",
        ),
        ({"summary": "Sesión", "hangoutLink": "https://meet.google.com/abc"}, "Google Meet"),
        (
            {"summary": "Revisión", "description": "https://teams.microsoft.com/l/meetup-join/x"},
            "Teams",
        ),
        ({"summary": "Consulta", "location": "Hospital Zambrano"}, None),
        ({"summary": "Cita con el Dr. Zoomer", "location": "Consultorio"}, None),
    ],
)
def test_detects_online_meetings(raw, expected):
    assert calendario.virtual_platform(raw) == expected
