import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest

from app import avisos as avisos_module
from app import calendario, gmail
from app.avisos import Avisos, distance_m, message_for, plan_for
from app.calendario import Evento
from app.llegada import Margen, MargenModelo, clamp, fallback
from app.storage import LocalStore

ZONE = ZoneInfo("America/Monterrey")
AIRPORTS = {"MTY": "Monterrey", "MEX": "Ciudad de México"}
HOME = (25.6500, -100.4000)


def at(hour, minute=0):
    return datetime(2026, 11, 28, hour, minute, tzinfo=ZONE)


def event(title="Cita", start="2026-11-28 12:00", place="Hospital Zambrano", all_day=False):
    return Evento("0:e1", title, start, start, all_day, place, 0)


def test_flights_arrive_two_or_three_hours_before():
    national = plan_for(event("Vuelo MTY → MEX (VB 1151)", place=None), at(10), AIRPORTS)
    assert national.llegada == at(8) and national.destino == "Aeropuerto de Monterrey"
    assert national.frase == "al aeropuerto para tomar su vuelo"
    international = plan_for(event("Vuelo MTY → IAH (UA 1234)", place=None), at(10), AIRPORTS)
    assert international.llegada == at(7)
    normal = plan_for(event("Junta de residentes"), at(12), AIRPORTS)
    assert normal.llegada == at(12) and normal.frase == "para su junta de residentes"
    # Siglas al inicio se respetan.
    assert plan_for(event("IMSS guardia"), at(12), AIRPORTS).frase == "para su IMSS guardia"


def test_messages_are_short():
    flight = plan_for(event("Vuelo MTY → MIA", place=None), at(15), AIRPORTS)
    assert message_for("aviso_15", flight) == (
        "Doctor, le recuerdo salir en 15 minutos al aeropuerto para tomar su vuelo."
    )
    plan = plan_for(event(), at(12), AIRPORTS)
    assert message_for("aviso_hora", plan) == "Doctor, ya es hora de salir para su cita."
    assert message_for("aviso_tarde", plan) == "Doctor, ya va tarde: salga ya para su cita."


def test_distance():
    assert distance_m(HOME, HOME) == 0
    assert 1000 < distance_m(HOME, (25.66, -100.4)) < 1200


class FakeCalendar:
    def __init__(self, events):
        self.events = events

    async def list_events(self, first_day, last_day, zone_name, text=None):
        return self.events


class FakeGmail:
    def __init__(self):
        self.sent = []

    async def own_address(self):
        return "dr@example.com"

    async def send(self, to, subject, body):
        self.sent.append((to, subject, body))


class FakeRoutes:
    def __init__(self, minutes, free=None):
        self.minutes = list(minutes)
        # Minutos con la calle libre (staticDuration); None = Google no lo manda.
        self.free = free
        self.calls = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Goog-User-Project"] == "proyecto"
        body = json.loads(request.content)
        assert body["routingPreference"] == "TRAFFIC_AWARE"
        self.calls.append(body)
        minutes = self.minutes.pop(0) if len(self.minutes) > 1 else self.minutes[0]
        assert "routes.staticDuration" in request.headers["X-Goog-FieldMask"]
        route = {"duration": f"{minutes * 60}s"}
        if self.free is not None:
            route["staticDuration"] = f"{self.free * 60}s"
        return httpx.Response(200, json={"routes": [route]})


class Clock(datetime):
    current = at(8)

    @classmethod
    def now(cls, tz=None):
        return cls.current.astimezone(tz) if tz else cls.current


@pytest.fixture
def world(tmp_path, monkeypatch):
    fake_gmail = FakeGmail()
    gmail.set_gmail(fake_gmail)
    calendario.set_calendar(FakeCalendar([event()]))
    monkeypatch.setattr(avisos_module, "datetime", Clock)
    store = LocalStore("principal", tmp_path / "estado.json")

    def build(minutes, free=None):
        routes = FakeRoutes(minutes, free)
        service = Avisos(
            AIRPORTS,
            credentials=SimpleNamespace(valid=True, token="acceso"),
            project="proyecto",
            transport=httpx.MockTransport(routes.handler),
        )
        return service, routes

    yield store, fake_gmail, build
    gmail.set_gmail(None)
    calendario.set_calendar(None)


def place(store, where, when):
    store.write_ubicacion({"lat": where[0], "lon": where[1], "en": when.isoformat()})


async def tick(service, store, when, where=HOME):
    Clock.current = when
    place(store, where, when)
    return await service.run(store, "America/Monterrey")


async def test_three_spoken_alerts_when_he_does_not_leave(world):
    store, fake_gmail, build = world
    service, routes = build([30])
    # Cita a las 12:00, 30 min de camino: salida real 11:30.
    assert (await tick(service, store, at(7, 50)))["hablados"] == []  # Falta más de 4 h.
    assert routes.calls == []
    await tick(service, store, at(8))  # Primer cálculo.
    assert len(routes.calls) == 1 and "departureTime" not in routes.calls[0]
    await tick(service, store, at(8, 30))  # Lejos: no recalcula hasta 1 h después.
    assert len(routes.calls) == 1
    await tick(service, store, at(10, 40))  # Ya vigila: recalcula con la hora de salida.
    assert len(routes.calls) == 2 and routes.calls[1]["departureTime"].startswith(
        "2026-11-28T11:30"
    )
    await tick(service, store, at(10, 50))  # Menos de 15 min desde el último cálculo.
    assert len(routes.calls) == 2 and fake_gmail.sent == []

    await tick(service, store, at(11, 10))
    await tick(service, store, at(11, 20))  # Nada nuevo entre avisos.
    await tick(service, store, at(11, 25))
    await tick(service, store, at(11, 30))
    await tick(service, store, at(11, 40))  # No repite.
    bodies = [body for _, _, body in fake_gmail.sent]
    assert bodies == [
        "Doctor, le recuerdo salir en 15 minutos para su cita.",
        "Doctor, ya es hora de salir para su cita.",
        "Doctor, ya va tarde: salga ya para su cita.",
    ]
    assert all(
        to == ["dr@example.com"] and subject == "Aviso de JARVIS"
        for to, subject, _ in fake_gmail.sent
    )


async def test_no_late_alert_if_he_already_left(world):
    store, fake_gmail, build = world
    service, _ = build([30])
    await tick(service, store, at(11, 10))
    await tick(service, store, at(11, 25))
    await tick(service, store, at(11, 30), where=(25.70, -100.35))  # Ya va en camino.
    assert len(fake_gmail.sent) == 2


async def test_heavier_traffic_moves_the_alert_earlier(world):
    store, fake_gmail, build = world
    service, routes = build([30, 50])
    await tick(service, store, at(10, 20))  # 30 min: salir 11:30.
    await tick(service, store, at(10, 40))  # Ahora 50 min: salir 11:10 → aviso de 15 a las 10:50.
    assert fake_gmail.sent == []
    await tick(service, store, at(10, 50))
    assert len(fake_gmail.sent) == 1 and "15 minutos" in fake_gmail.sent[0][2]


async def test_late_start_skips_to_the_current_alert(world):
    store, fake_gmail, build = world
    service, _ = build([30])
    await tick(service, store, at(11, 27))  # Ya pasó el de 15: solo el de «ya es hora».
    assert [body for _, _, body in fake_gmail.sent] == ["Doctor, ya es hora de salir para su cita."]


async def test_without_place_one_simple_alert(world):
    store, fake_gmail, build = world
    calendario.set_calendar(FakeCalendar([event(place=None)]))
    service, routes = build([30])
    await tick(service, store, at(11, 20))
    await tick(service, store, at(11, 35))
    await tick(service, store, at(11, 45))
    assert routes.calls == []
    assert [body for _, _, body in fake_gmail.sent] == ["Doctor, ya es hora de salir para su cita."]


def test_location_is_remembered_and_endpoint_needs_token(client):
    from tests.conftest import AUTH

    assert client.post("/tareas/avisos").status_code == 401
    client.post("/ask", json={"texto": "hola", "lat": 25.65, "lon": -100.4}, headers=AUTH)
    saved = client.app.state.resolver.store.read_ubicacion()
    assert (saved["lat"], saved["lon"]) == (25.65, -100.4)


async def test_failure_on_one_event_does_not_repeat_the_other(world):
    from app.gmail import GmailError

    store, fake_gmail, build = world
    calendario.set_calendar(
        FakeCalendar(
            [
                Evento("0:a", "Cita", "2026-11-28 12:00", "2026-11-28 13:00", False, None, 0),
                Evento("0:b", "Junta", "2026-11-28 12:00", "2026-11-28 13:00", False, None, 0),
            ]
        )
    )
    service, _ = build([30])
    sent = []

    async def flaky(text):
        if "junta" in text and not sent:
            sent.append("fallo")
            raise GmailError("HTTP 500")
        fake_gmail.sent.append((["dr@example.com"], "Aviso de JARVIS", text))

    service.speak = flaky
    Clock.current = at(11, 35)
    place(store, HOME, Clock.current)
    with pytest.raises(GmailError):
        await service.run(store, "America/Monterrey")
    assert [body for _, _, body in fake_gmail.sent] == ["Doctor, ya es hora de salir para su cita."]
    # Siguiente corrida: la cita ya se dijo (no se repite) y la junta sí sale.
    Clock.current = at(11, 45)
    await service.run(store, "America/Monterrey")
    assert [body for _, _, body in fake_gmail.sent] == [
        "Doctor, ya es hora de salir para su cita.",
        "Doctor, ya es hora de salir para su junta.",
    ]


async def test_no_late_alert_without_recent_location(world):
    store, fake_gmail, build = world
    service, _ = build([30])
    await tick(service, store, at(11, 10))
    await tick(service, store, at(11, 25))
    # La última ubicación es de antes del primer aviso: no se sabe si ya salió.
    Clock.current = at(11, 30)
    place(store, HOME, at(11, 0))
    await service.run(store, "America/Monterrey")
    assert len(fake_gmail.sent) == 2


async def test_no_late_alert_after_connecting_to_the_car(world, client):
    from app.main import mark_departure

    store, fake_gmail, build = world
    service, _ = build([30])
    await tick(service, store, at(11, 10))
    await tick(service, store, at(11, 25))
    mark_departure(store)  # Se conectó al carro (la hora real es «ahora» en UTC).
    state = store.read_avisos_salida()
    state["salida_en"] = at(11, 27).astimezone(ZoneInfo("UTC")).isoformat()
    store.write_avisos_salida({k: v for k, v in state.items() if k != "usuario_id"})
    await tick(service, store, at(11, 30))
    assert len(fake_gmail.sent) == 2


async def test_location_saved_in_utc_still_counts_as_recent(world):
    store, fake_gmail, build = world
    service, _ = build([30])
    await tick(service, store, at(11, 10))
    await tick(service, store, at(11, 25))
    Clock.current = at(11, 30)
    # El iPhone la guardó en UTC (17:29 UTC = 11:29 en Monterrey), después del primer aviso.
    store.write_ubicacion(
        {"lat": HOME[0], "lon": HOME[1], "en": at(11, 29).astimezone(ZoneInfo("UTC")).isoformat()}
    )
    await service.run(store, "America/Monterrey")
    assert fake_gmail.sent[-1][2] == "Doctor, ya va tarde: salga ya para su cita."


def test_car_signal_endpoint(client):
    from tests.conftest import AUTH

    assert client.post("/ubicacion", json={"motivo": "carro"}, headers=AUTH).json() == {"ok": True}
    assert "salida_en" in client.app.state.resolver.store.read_avisos_salida()
    assert client.post("/ubicacion", json={"motivo": "periodica"}, headers=AUTH).status_code == 422


# --- Tiempo extra al llegar y «ya llegó» -------------------------------------------------


async def test_cinema_counts_parking_and_popcorn(world):
    store, fake_gmail, build = world
    calendario.set_calendar(
        FakeCalendar([event("Cine: Los juegos del hambre", "2026-11-28 21:00", "Cinépolis")])
    )
    service, _ = build([20])
    asked = []

    async def margin(evento, saved, notes):
        asked.append((evento.titulo, saved))
        return Margen(22, "el estacionamiento y la fila de palomitas")

    service.margin = margin
    # 21:00 − 20 de camino − 22 extra = salir 20:18; primer aviso a las 19:58.
    await tick(service, store, at(19, 50))
    assert fake_gmail.sent == []
    await tick(service, store, at(19, 58))
    assert [body for _, _, body in fake_gmail.sent] == [
        # Se cuenta el estacionamiento y las palomitas, pero no se dice.
        "Doctor, le recuerdo salir en 15 minutos para su cine: Los juegos del hambre."
    ]
    await tick(service, store, at(20, 5))
    assert asked == [("Cine: Los juegos del hambre", False)]  # Se estima una sola vez.


async def test_no_departure_alerts_when_he_is_already_there(world):
    store, fake_gmail, build = world
    calendario.set_calendar(
        FakeCalendar([event("Cine: Los juegos del hambre", "2026-11-28 21:00", "Cinépolis")])
    )
    service, _ = build([2])
    for minute in (0, 30):
        for hour in (19, 20):
            await tick(service, store, at(hour, minute))
    await tick(service, store, at(20, 55))
    assert fake_gmail.sent == []
    info = next(iter(store.read_avisos_salida()["eventos"].values()))
    assert "ya_llego" in info


async def test_margin_failure_uses_fixed_cushion_and_flights_skip_it(world):
    store, fake_gmail, build = world
    service, _ = build([30])

    async def broken(evento, saved, notes):
        raise RuntimeError("modelo caído")

    service.margin = broken
    await tick(service, store, at(8))
    info = next(iter(store.read_avisos_salida()["eventos"].values()))
    assert info["margen"] == {"minutos": 5, "detalle": ""}

    calendario.set_calendar(FakeCalendar([event("Vuelo MTY → MEX", "2026-11-28 14:00", None)]))
    called = []

    async def margin(evento, saved, notes):
        called.append(evento.titulo)
        return Margen(30, "x")

    service.margin = margin
    await tick(service, store, at(10, 30))
    assert called == []


def test_margin_is_clamped():
    raw = MargenModelo(estacionar=90, caminar=-3, antes=40, detalle="  mucho  tráfico. ")
    assert clamp(raw) == Margen(45, "mucho tráfico")
    assert clamp(MargenModelo(estacionar=0, caminar=0, antes=0, detalle="nada")) == Margen(0, "")
    assert fallback(True) == Margen(0, "") and fallback(False) == Margen(5, "")


async def test_estimator_sends_event_and_notes_and_clamps():
    from unittest.mock import AsyncMock

    from app.llegada import Estimador

    parsed = MargenModelo(estacionar=7, caminar=5, antes=10, detalle="la fila de palomitas")
    parse = AsyncMock(
        return_value=SimpleNamespace(status="completed", output_parsed=parsed, usage=None)
    )
    client = SimpleNamespace(responses=SimpleNamespace(parse=parse))
    estimate = Estimador(client, "modelo", None)
    result = await estimate(event("Cine", place="Cinépolis"), False, "- (gusto) palomitas")
    assert result == Margen(22, "la fila de palomitas")
    sent = json.loads(parse.call_args.kwargs["input"][0]["content"])
    assert sent == {
        "titulo": "Cine",
        "lugar": "Cinépolis",
        "lugar_guardado_por_el": False,
        "lo_que_pidio_recordar": "- (gusto) palomitas",
    }
    parse.side_effect = RuntimeError("sin red")
    assert await estimate(event("Corte"), True, None) == Margen(0, "")


async def test_notices_go_to_icloud_when_configured(world, monkeypatch):
    store, fake_gmail, build = world
    monkeypatch.setenv("AVISOS_CORREO", " Doctor@iCloud.com ")
    service, _ = build([30])
    await service.speak("Doctor, ya es hora de salir.")
    await service.notify("Doctor, recado urgente.")
    assert fake_gmail.sent == [
        (["doctor@icloud.com"], "Aviso de JARVIS", "Doctor, ya es hora de salir."),
        (["doctor@icloud.com"], "JARVIS urgente", "Doctor, recado urgente."),
    ]


@pytest.mark.parametrize("value", ["", "no-es-correo", "a@b"])
async def test_without_valid_icloud_notices_go_to_own_gmail(world, monkeypatch, value):
    store, fake_gmail, build = world
    monkeypatch.setenv("AVISOS_CORREO", value)
    service, _ = build([30])
    await service.speak("Hola.")
    assert fake_gmail.sent == [(["dr@example.com"], "Aviso de JARVIS", "Hola.")]


def test_heavy_traffic_needs_thirty_percent_and_eight_minutes():
    from app.avisos import heavy_traffic

    assert heavy_traffic(40, 30) is True  # +33 % y +10 min.
    assert heavy_traffic(13, 8) is False  # +62 %, pero solo 5 minutos más.
    assert heavy_traffic(70, 60) is False  # +10 min, pero solo 17 %.
    assert heavy_traffic(40, None) is False
    assert heavy_traffic(None, 30) is False


@pytest.mark.parametrize(
    "minutes, free, expected",
    [
        (
            40,
            25,
            "Doctor, le recomiendo salir en 15 minutos para su cita, porque hay mucho tráfico.",
        ),
        (30, 27, "Doctor, le recuerdo salir en 15 minutos para su cita."),
        (30, None, "Doctor, le recuerdo salir en 15 minutos para su cita."),
    ],
)
async def test_traffic_is_only_mentioned_when_heavy(world, minutes, free, expected):
    store, fake_gmail, build = world
    service, _ = build([minutes], free)
    # Cita a las 12:00: sale a las 12:00 − camino; primer aviso 20 minutos antes.
    when = at(12) - timedelta(minutes=minutes + 20)
    await tick(service, store, when - timedelta(minutes=30))
    await tick(service, store, when)
    assert [body for _, _, body in fake_gmail.sent] == [expected]


async def test_missed_time_to_leave_window_still_says_it(world):
    store, fake_gmail, build = world
    service, _ = build([30])
    # Salida real 11:30. La ubicación es de antes del primer aviso y no se actualiza: no
    # hay pruebas de que siga ahí, así que no se le regaña.
    place(store, HOME, at(11))
    for when in (at(11, 10), at(11, 30), at(11, 40)):
        Clock.current = when
        await service.run(store, "America/Monterrey")
    # La revisión de las 11:30 cayó después de la ventana de «ya es hora» (11:25–11:30):
    # aun así lo dice una vez, en lugar de quedarse callado.
    assert [body for _, _, body in fake_gmail.sent] == [
        "Doctor, le recuerdo salir en 15 minutos para su cita.",
        "Doctor, ya es hora de salir para su cita.",
    ]


async def test_online_meeting_alerts_at_15_and_2_minutes(world):
    store, fake_gmail, build = world
    junta = Evento(
        "0:z",
        "Junta con el comité",
        "2026-11-28 12:00",
        "2026-11-28 13:00",
        False,
        "https://zoom.us/j/1",
        0,
        virtual="Zoom",
    )
    clase = Evento(
        "0:c",
        "Clase por Zoom",
        "2026-11-28 18:00",
        "2026-11-28 19:00",
        False,
        None,
        0,
        virtual="Zoom",
    )
    calendario.set_calendar(FakeCalendar([junta, clase]))
    service, routes = build([30])
    for minute in range(30, 60, 2):  # 11:30 … 11:58, cada 2 minutos.
        await tick(service, store, at(11, minute))
    Clock.current = at(17, 44)
    await service.run(store, "America/Monterrey")
    assert [body for _, _, body in fake_gmail.sent] == [
        "Doctor, su junta con el comité por Zoom empieza en 15 minutos.",
        "Doctor, su junta con el comité por Zoom empieza en 2 minutos.",
        # Ya dice «por Zoom» en el título: no se repite.
        "Doctor, su clase por Zoom empieza en 15 minutos.",
    ]
    assert routes.calls == []  # Sin camino que calcular.


def test_routine_and_messages_every_ten_minutes():
    from app.avisos import every_ten_minutes

    assert [m for m in range(0, 60, 2) if every_ten_minutes(at(9, m))] == [0, 10, 20, 30, 40, 50]
