from unittest.mock import AsyncMock

from app import salud
from app.calendario import CalendarioError
from app.gmail import GmailError
from app.storage import LocalStore
from app.whoop import WhoopError


def test_permission_errors_are_recognized():
    assert salud.kind_of(WhoopError("token HTTP 400")) == "permiso"
    assert salud.kind_of(GmailError("token HTTP 401")) == "permiso"
    assert salud.kind_of(CalendarioError("HTTP 403")) == "permiso"
    assert salud.kind_of(CalendarioError("HTTP 400")) == "CalendarioError"
    assert salud.kind_of(GmailError("HTTP 500")) == "GmailError"
    assert salud.kind_of(TimeoutError()) == "TimeoutError"


async def test_warns_on_permission_now_and_on_repeated_failures(tmp_path):
    store = LocalStore("principal", tmp_path / "estado.json")
    await salud.record(store, "gmail", False, GmailError("HTTP 500"))
    assert salud.health_sentence(store.read_salud()) is None  # Un corte, no avisa.
    await salud.record(store, "gmail", False, GmailError("HTTP 500"))
    assert salud.health_sentence(store.read_salud()) == (
        "Aviso: perdí la conexión con Gmail; hay que revisarla."
    )
    await salud.record(store, "whoop", False, WhoopError("token HTTP 400"))
    # Se nombran en el orden en que se registraron.
    assert salud.health_sentence(store.read_salud()) == (
        "Aviso: perdí la conexión con Gmail y con WHOOP; hay que revisarla."
    )
    await salud.record(store, "gmail", True)
    await salud.record(store, "whoop", True)
    assert salud.health_sentence(store.read_salud()) is None
    assert store.read_salud()["gmail"]["fallos"] == 0


async def test_record_never_breaks_the_request():
    class Broken:
        def read_salud(self):
            raise OSError("disco")

    await salud.record(Broken(), "gmail", True)
    await salud.record(None, "gmail", True)


def test_briefing_and_status_report_lost_connection(client, monkeypatch):
    from types import SimpleNamespace

    from tests.conftest import AUTH

    store = client.app.state.resolver.store
    store.write_salud({"whoop": {"ok": False, "error": "permiso", "fallos": 1}})
    monkeypatch.setattr("app.main.whoop_summary", AsyncMock(return_value=None))
    client.app.state.briefing = SimpleNamespace(create=AsyncMock(return_value="Buenos días."))
    response = client.post(
        "/briefing",
        json={"fecha_iso": "2026-11-28", "eventos": [], "recordatorios": []},
        headers=AUTH,
    )
    assert response.json()["respuesta"] == (
        "Buenos días. Aviso: perdí la conexión con WHOOP; hay que revisarla."
    )
    assert client.get("/estado").status_code == 401
    status = client.get("/estado", headers=AUTH).json()
    assert status["conexiones"]["whoop"]["error"] == "permiso"
    assert status["aviso"].startswith("Aviso: perdí la conexión con WHOOP")


async def test_whoop_failure_is_recorded(tmp_path, monkeypatch):
    from app.context import ToolContext
    from app.main import whoop_summary

    class FailingWhoop:
        async def summary(self, zone, store):
            raise WhoopError("token HTTP 400")

    monkeypatch.setattr("app.main.get_whoop", lambda: FailingWhoop())
    store = LocalStore("principal", tmp_path / "estado.json")
    context = ToolContext("America/Monterrey", "coordenadas", "Monterrey", store=store)
    assert await whoop_summary(context) is None
    assert store.read_salud()["whoop"]["error"] == "permiso"


async def test_whoop_network_error_does_not_break(tmp_path, monkeypatch):
    import httpx

    from app.context import ToolContext
    from app.main import whoop_summary

    class OfflineWhoop:
        async def summary(self, zone, store):
            raise httpx.ConnectError("sin red")

    monkeypatch.setattr("app.main.get_whoop", lambda: OfflineWhoop())
    store = LocalStore("principal", tmp_path / "estado.json")
    context = ToolContext("America/Monterrey", "coordenadas", "Monterrey", store=store)
    assert await whoop_summary(context) is None
    assert store.read_salud()["whoop"] == {
        **store.read_salud()["whoop"],
        "ok": False,
        "error": "ConnectError",
        "fallos": 1,
    }
