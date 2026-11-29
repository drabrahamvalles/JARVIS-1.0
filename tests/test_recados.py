from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from app import calendario, personas, recados
from app import rutina as rutina_module
from app.calendario import Evento
from app.context import ToolContext
from app.expediente import save_place
from app.revision_correo import Extraccion, RevisorCorreo, notice_sentence
from app.revision_whatsapp import (
    ExtraccionWhatsApp,
    InvitacionExtraida,
    LoteWhatsApp,
    RevisorWhatsApp,
)
from app.rutina import Rutina
from app.settings import load_config
from app.storage import LocalStore
from app.tools.no_interrumpir import no_interrumpir
from app.tools.nombrar_familiar import nombrar_familiar
from app.tools.recado_escuchado import recado_escuchado
from tests.conftest import AUTH

ZONE = ZoneInfo("America/Monterrey")
ZONE_NAME = "America/Monterrey"
HOME = (25.58502, -100.27513)
OFFICE = (25.67, -100.31)


def at(day, hour, minute=0):
    return datetime(2026, 11, day, hour, minute, tzinfo=ZONE)


class Clock(datetime):
    current = at(28, 16)

    @classmethod
    def now(cls, tz=None):
        return cls.current.astimezone(tz) if tz else cls.current


class FakeCalendar:
    def __init__(self):
        self.events = []
        self.created = []

    async def list_events(self, first_day, last_day, zone_name, text=None):
        return self.events

    async def create_event(self, title, start, end, zone_name, location=None):
        self.created.append(title)


@pytest.fixture
def world(tmp_path, monkeypatch):
    for module in (
        "app.recados",
        "app.revision_correo",
        "app.revision_whatsapp",
        "app.tools.no_interrumpir",
    ):
        monkeypatch.setattr(f"{module}.datetime", Clock)
    monkeypatch.setattr(rutina_module, "datetime", Clock)
    Clock.current = at(28, 16)
    fake = FakeCalendar()
    calendario.set_calendar(fake)
    store = LocalStore("principal", tmp_path / "estado.json")
    spoken, silent = [], []

    async def speak(text):
        spoken.append(text)

    async def notify(text):
        silent.append(text)

    return SimpleNamespace(store=store, cal=fake, spoken=spoken, silent=silent, s=speak, n=notify)


def context_for(store, **kwargs):
    return ToolContext(ZONE_NAME, "coordenadas", "Monterrey", store=store, **kwargs)


async def deliver(w):
    return await recados.deliver(w.store, ZONE_NAME, w.s, w.n)


ABUELA = {"frase": "su mamá preguntó en el grupo Familia quién va con la abuelita"}


# --- Personas ---------------------------------------------------------------------------


def test_family_labels_only_saved_contacts(tmp_path):
    store = LocalStore("principal", tmp_path / "estado.json")
    personas.save(store, "mamá", ["Mamá Laura", "mamá laura", ""])
    family = personas.read(store)
    assert family == {"mamá": ["Mamá Laura"]}
    assert personas.label(family, "MAMÁ LAURA") == "su mamá"
    assert personas.label(family, "Ana López") == "Ana López"
    assert personas.label(family, None) is None  # Número no guardado: nunca se nombra.
    assert personas.missing(family) == ["papá", "hermana", "novia"]
    personas.save(store, "mamá", [])
    assert personas.read(store) == {}


async def test_nombrar_familiar_tool(world):
    result = await nombrar_familiar("hermana", ["Ana", "Sofía"], context=context_for(world.store))
    assert result == {"ok": True, "relacion": "hermana", "nombres": ["Ana", "Sofía"]}
    assert personas.label(personas.read(world.store), "Sofía") == "su hermana"


async def test_routine_asks_family_once_each_before_places(world):
    store = world.store
    save_place(store, "Casa", "x", *HOME)
    routine = Rutina(world.s)
    questions = []
    for day in (23, 24, 25, 26, 27):  # Lunes a viernes, en casa a las 20:00.
        Clock.current = at(day, 20)
        store.write_ubicacion({"lat": HOME[0], "lon": HOME[1], "en": Clock.current.isoformat()})
        await routine.run(store, ZONE_NAME)
        questions.append(world.spoken[-1] if world.spoken else None)
        world.spoken.clear()
        if day == 23:
            personas.save(store, "papá", ["Papá"])  # Ya lo dijo antes: no se pregunta.
    assert questions[0] == personas.PREGUNTAS["mamá"]
    assert questions[1] == personas.PREGUNTAS["hermana"]
    assert questions[2] == personas.PREGUNTAS["novia"]
    # Ya preguntó todo (aunque no contestara la de mamá): no insiste.
    assert questions[3] is None and questions[4] is None


# --- WhatsApp → recados -----------------------------------------------------------------


def batch(author=None, group=None, text="Hoy a las 9 vamos con la abuelita, ¿quién quiere ir?"):
    return LoteWhatsApp(
        mensajes=[
            {
                "id": "m1",
                "chat": "Familia Valles",
                "de_mi": False,
                "texto": text,
                "fecha": at(28, 15).isoformat(),
                "autor": author,
                "grupo": group,
            }
        ]
    )


def whatsapp_service(invitations):
    output = ExtraccionWhatsApp(eventos=[], invitaciones=invitations)
    parse = AsyncMock(
        return_value=SimpleNamespace(status="completed", output_parsed=output, usage=None)
    )
    client = SimpleNamespace(responses=SimpleNamespace(parse=parse))
    return RevisorWhatsApp(RevisorCorreo(client, load_config())), parse


async def test_whatsapp_translates_authors_and_saves_invitation(world):
    personas.save(world.store, "mamá", ["Mamá Laura"])
    invitation = InvitacionExtraida(
        correo=0, fecha="2026-11-28", hora="21:00", seguro=True, **ABUELA
    )
    service, parse = whatsapp_service([invitation])
    result = await service.revisar(batch("Mamá Laura", "Familia Valles"), context_for(world.store))
    assert result["invitaciones"] == 1
    sent = parse.call_args.kwargs["input"][0]["content"]
    assert "Su mamá: Hoy a las 9" in sent and "Mamá Laura" not in sent
    assert "Grupo «Familia Valles»" in sent
    assert parse.call_args.kwargs["text_format"] is ExtraccionWhatsApp
    saved = world.store.read_estado("recados")["recados"]
    assert [(r["frase"], r["inicio"]) for r in saved] == [(ABUELA["frase"], "2026-11-28 21:00")]


async def test_unsaved_number_never_named_and_phone_numbers_rejected(world):
    bad = InvitacionExtraida(
        correo=0,
        frase="el 81 1234 5678 invita a una fiesta",
        fecha="2026-11-29",
        hora=None,
        seguro=True,
    )
    vague = InvitacionExtraida(
        correo=0, frase="alguien invita", fecha="mañana", hora=None, seguro=True
    )
    unsure = InvitacionExtraida(correo=0, frase="algo", fecha="2026-11-29", hora=None, seguro=False)
    service, parse = whatsapp_service([bad, vague, unsure])
    result = await service.revisar(batch(None, None), context_for(world.store))
    sent = parse.call_args.kwargs["input"][0]["content"]
    assert "Chat con un número no guardado" in sent and "Familia Valles" not in sent
    assert result["invitaciones"] == 0
    assert world.store.read_estado("recados") is None


async def test_old_extraction_without_invitations_still_works(world):
    parse = AsyncMock(
        return_value=SimpleNamespace(
            status="completed", output_parsed=Extraccion(eventos=[]), usage=None
        )
    )
    client = SimpleNamespace(responses=SimpleNamespace(parse=parse))
    service = RevisorWhatsApp(RevisorCorreo(client, load_config()))
    result = await service.revisar(batch(), context_for(world.store))
    assert result["invitaciones"] == 0


# --- Cómo se dice -----------------------------------------------------------------------


def test_spoken_times():
    assert recados.spoken_hour(at(28, 21)) == "a las 9 de la noche"
    assert recados.spoken_hour(at(28, 13, 30)) == "a la 1 y media de la tarde"
    assert recados.spoken_hour(at(28, 8, 15)) == "a las 8 y cuarto de la mañana"
    assert recados.spoken_hour(at(28, 12, 45)) == "a las 12:45 de la tarde"
    now = at(28, 16)
    item = {"frase": "su mamá invita.", "inicio": "2026-11-28 21:00"}
    assert recados.sentence(item, ZONE, now) == "Su mamá invita, hoy a las 9 de la noche."
    assert recados.spoken_when({"inicio": "2026-11-29"}, ZONE, now) == "mañana"
    assert recados.spoken_when({"inicio": "2026-12-01 19:00"}, ZONE, now) == (
        "el martes a las 7 de la noche"
    )


# --- Entrega ----------------------------------------------------------------------------


def add_invitation(w, start="2026-11-28 21:00", frase=ABUELA["frase"]):
    return recados.add(w.store, [{"frase": frase, "inicio": start}], ZONE, Clock.current)


async def test_free_moment_speaks_asks_and_stops_when_heard(world):
    assert add_invitation(world) == 1
    assert add_invitation(world) == 0  # Repetido.
    result = await deliver(world)
    assert result["momento"] == "libre"
    assert world.spoken == [
        "Doctor, un recado: Su mamá preguntó en el grupo Familia quién va con la abuelita, "
        "hoy a las 9 de la noche. ¿Me escuchó?"
    ]
    # Queda en la conversación para que su «sí» tenga contexto.
    assert world.store.read_history()[-1]["content"] == world.spoken[0]
    # Diez minutos después no lo repite; a los 30 sí.
    Clock.current = at(28, 16, 10)
    await deliver(world)
    assert len(world.spoken) == 1
    Clock.current = at(28, 16, 30)
    await deliver(world)
    assert len(world.spoken) == 2
    # Él dice «sí»: el modelo llama recado_escuchado.
    assert (await recado_escuchado(context=context_for(world.store)))["recados"] == 1
    Clock.current = at(28, 17, 30)
    await deliver(world)
    assert len(world.spoken) == 2 and world.silent == []
    assert world.store.read_estado("recados")["recados"] == []


async def test_busy_and_urgent_sends_one_silent_notice(world):
    add_invitation(world, start="2026-11-28 17:30")  # En hora y media: urgente.
    add_invitation(world, start="2026-11-30 19:00", frase="su papá invita a cenar")
    world.cal.events = [
        Evento("e", "Consulta", "2026-11-28 15:30", "2026-11-28 16:30", False, None, 0)
    ]
    result = await deliver(world)
    assert result["momento"] == "evento"
    assert world.spoken == []
    assert world.silent == [
        "Su mamá preguntó en el grupo Familia quién va con la abuelita, hoy a las 5 y media "
        "de la tarde. Le aviso porque es pronto."
    ]
    await deliver(world)
    assert len(world.silent) == 1  # Nunca dos veces.
    # Termina la consulta: ahora sí se los dice en voz alta, los dos juntos.
    Clock.current = at(28, 16, 40)
    await deliver(world)
    assert world.spoken[0].startswith("Doctor, tengo dos recados. Uno: Su mamá")
    assert "Dos: Su papá invita a cenar, el lunes a las 7 de la noche." in world.spoken[0]


async def test_busy_not_urgent_waits_and_car_is_safe(world):
    add_invitation(world, start="2026-11-29 14:00")
    save_place(world.store, "Consultorio", "x", *OFFICE)
    world.store.write_ubicacion(
        {"lat": OFFICE[0], "lon": OFFICE[1], "en": Clock.current.isoformat()}
    )
    assert (await deliver(world))["momento"] == "trabajo"
    assert world.spoken == [] and world.silent == []
    # Se sube al carro: buen momento aunque la última ubicación sea el consultorio.
    world.store.write_avisos_salida({"salida_en": Clock.current.isoformat()})
    assert (await deliver(world))["momento"] == "carro"
    assert len(world.spoken) == 1


async def test_focus_and_do_not_disturb_and_night(world):
    add_invitation(world)
    recados.update_availability(world.store, {"concentracion": True}, Clock.current)
    # Los AirPods no ganan contra el modo Concentración.
    recados.update_availability(world.store, {"audifonos": True}, Clock.current)
    assert (await deliver(world))["momento"] == "concentracion"
    recados.update_availability(world.store, {"concentracion": False}, Clock.current)
    assert (await deliver(world))["momento"] == "audifonos"
    world.spoken.clear()

    Clock.current = at(28, 17)
    result = await no_interrumpir("19:00", context=context_for(world.store))
    assert result == {"ok": True, "hasta": "19:00"}
    assert (await deliver(world))["momento"] == "no_interrumpir"
    Clock.current = at(28, 19, 5)
    assert (await deliver(world))["momento"] == "libre"
    Clock.current = at(28, 22, 45)
    add_invitation(world, start="2026-11-29 12:00", frase="su novia invita a comer")
    assert (await deliver(world))["momento"] == "horario"
    assert (await no_interrumpir("25:00", context=context_for(world.store)))["ok"] is False


async def test_three_tries_then_briefing(world):
    add_invitation(world, start="2026-11-29 20:00")
    for minute in (0, 30, 60, 90):
        Clock.current = at(28, 16) + timedelta(minutes=minute)
        await deliver(world)
    assert len(world.spoken) == 3
    notices = world.store.read_correo_revision()["avisos"]
    assert notice_sentence(notices) == (
        "Recados que no alcancé a darle: su mamá preguntó en el grupo Familia quién va con la "
        "abuelita el domingo 29 de noviembre a las 20:00."
    )
    Clock.current = at(28, 18)
    await deliver(world)
    assert len(world.store.read_correo_revision()["avisos"]) == 1  # Una sola vez.


async def test_expired_invitations_are_dropped(world):
    add_invitation(world, start="2026-11-28 17:00")
    Clock.current = at(28, 17, 5)
    assert (await deliver(world)) == {"recados": []}
    assert world.store.read_estado("recados")["recados"] == []
    assert add_invitation(world, start="2026-11-28 10:00") == 0  # Ya pasó.
    assert add_invitation(world, start="2027-01-30 10:00") == 0  # Demasiado lejos.


# --- La Mac -----------------------------------------------------------------------------


async def test_mac_flow_and_conversation(world):
    add_invitation(world, start="2026-11-28 17:00")
    items = recados.pending_for_mac(world.store, ZONE_NAME)
    assert items[0]["urgente"] is True and items[0]["texto"].startswith("Su mamá")
    # Mientras él usa la Mac, el iPhone no lo dice.
    await deliver(world)
    assert world.spoken == []
    # La Mac oyó una conversación: no habla, y como es urgente, notificación en silencio.
    await recados.record_result(world.store, ZONE_NAME, [items[0]["id"]], "ocupado", world.n)
    assert len(world.silent) == 1
    assert (await recados.availability(world.store, ZONE_NAME, Clock.current))[0] == "ocupado"
    # Más tarde la Mac lo dice y él contesta que sí.
    Clock.current = at(28, 16, 20)
    await recados.record_result(world.store, ZONE_NAME, [items[0]["id"]], "hablado", world.n)
    assert world.store.read_history()[-1]["content"].endswith("¿Me escuchó?")
    await recados.record_result(world.store, ZONE_NAME, [items[0]["id"]], "escuchado", world.n)
    assert recados.pending_for_mac(world.store, ZONE_NAME) == []


def test_endpoints_require_token_and_validate(client):
    assert client.post("/disponibilidad", json={"audifonos": True}).status_code == 401
    assert client.get("/recados").status_code == 401
    assert client.post("/recados/resultado", json={}).status_code == 401
    bad = {"ids": [], "resultado": "hablado"}
    assert client.post("/recados/resultado", json=bad, headers=AUTH).status_code == 422
    other = {"ids": ["a"], "resultado": "borrar"}
    assert client.post("/recados/resultado", json=other, headers=AUTH).status_code == 422
    assert client.post("/disponibilidad", json={"x": 1}, headers=AUTH).status_code == 422


def test_endpoints_work(client):
    response = client.post("/disponibilidad", json={"concentracion": True}, headers=AUTH)
    assert response.status_code == 200
    response = client.get("/recados", headers=AUTH)
    assert response.json() == {"recados": [], "texto": None}
