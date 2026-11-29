from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app import tareas_mac
from app.context import ToolContext
from app.storage import LocalStore
from app.tools.preparar_en_mac import preparar_en_mac
from tests.conftest import AUTH

ZONE = ZoneInfo("America/Monterrey")


class Clock(datetime):
    current = datetime(2026, 11, 28, 15, 0, tzinfo=ZONE)

    @classmethod
    def now(cls, tz=None):
        return cls.current.astimezone(tz) if tz else cls.current


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setattr("app.tareas_mac.datetime", Clock)
    monkeypatch.setattr("app.tools.preparar_en_mac.datetime", Clock)
    Clock.current = datetime(2026, 11, 28, 15, 0, tzinfo=ZONE)
    store = LocalStore("principal", tmp_path / "estado.json")
    return ToolContext("America/Monterrey", "coordenadas", "Monterrey", store=store)


async def test_schedules_opens_on_time_and_once(context):
    result = await preparar_en_mac(
        "16:00",
        ["https://www.uworld.com", "https://www.uworld.com", " "],
        ["Anki"],
        None,
        None,
        context=context,
    )
    assert result["ok"] is True and result["hora"] == "2026-11-28 16:00"
    assert result["paginas"] == ["https://www.uworld.com"] and result["apps"] == ["Anki"]
    store = context.store
    assert tareas_mac.due(store, "America/Monterrey") == []  # Todavía no.
    Clock.current = datetime(2026, 11, 28, 16, 0, tzinfo=ZONE)
    ready = tareas_mac.due(store, "America/Monterrey")
    assert ready == [
        {
            "id": ready[0]["id"],
            "paginas": ["https://www.uworld.com"],
            "apps": ["Anki"],
            "navegador": "Safari",
            "texto": "Doctor, ya le dejé listo lo de las 16:00.",
        }
    ]
    assert tareas_mac.mark_done(store, [ready[0]["id"]]) == 1
    assert tareas_mac.due(store, "America/Monterrey") == []


async def test_past_hour_means_tomorrow_and_expires_after_two_hours(context):
    result = await preparar_en_mac("09:00", ["https://anki.net"], [], None, None, context=context)
    assert result["hora"] == "2026-11-29 09:00"
    Clock.current = datetime(2026, 11, 29, 11, 1, tzinfo=ZONE)
    assert tareas_mac.due(context.store, "America/Monterrey") == []
    assert context.store.read_estado("tareas_mac")["tareas"] == []


@pytest.mark.parametrize(
    "pages, apps",
    [
        (["javascript:alert(1)"], []),
        (["file:///etc/passwd"], []),
        (["https://ok.com", "uworld.com"], []),
        ([], ["Anki; rm -rf ~"]),
        ([], ["../../bin/sh"]),
    ],
)
async def test_rejects_unsafe_targets(context, pages, apps):
    result = await preparar_en_mac("16:00", pages, apps, None, None, context=context)
    assert result["ok"] is False
    assert context.store.read_estado("tareas_mac") is None


async def test_needs_something_and_valid_hour(context):
    assert (await preparar_en_mac("16:00", [], [], None, None, context=context))["ok"] is False
    assert (await preparar_en_mac("4 pm", ["https://a.com"], [], None, None, context=context))[
        "ok"
    ] is False
    far = await preparar_en_mac(
        "2026-12-20 10:00", ["https://a.com"], [], None, None, context=context
    )
    assert far["ok"] is False


def test_endpoints_require_token_and_work(client):
    assert client.get("/mac/tareas").status_code == 401
    assert client.post("/mac/tareas/hecho", json={"ids": ["a"]}).status_code == 401
    assert client.get("/mac/tareas", headers=AUTH).json() == {"tareas": []}
    response = client.post("/mac/tareas/hecho", json={"ids": []}, headers=AUTH)
    assert response.status_code == 422
    response = client.post("/mac/tareas/hecho", json={"ids": ["a"]}, headers=AUTH)
    assert response.json() == {"ok": True, "tareas": 0}


def test_drive_search_with_account_is_allowed():
    url = (
        "https://drive.google.com/drive/search?q=notas%20metabolismo"
        "&authuser=abrahamvalles620@gmail.com"
    )
    search = "https://www.google.com/search?q=Boards+and+Beyond"
    assert tareas_mac.clean_pages([url, search]) == [url, search]


async def test_open_now_in_safari_or_named_browser_without_speaking_again(context):
    result = await preparar_en_mac(
        "ahora", ["https://www.youtube.com"], [], None, None, context=context
    )
    assert result["ok"] is True and result["hora"] == "ahora" and result["navegador"] == "Safari"
    ready = tareas_mac.due(context.store, "America/Monterrey")
    # Ya toca, y la Mac no vuelve a hablar: JARVIS ya contestó.
    assert ready[0]["navegador"] == "Safari" and ready[0]["texto"] == ""
    chrome = await preparar_en_mac("ahora", ["https://a.com"], [], "chrome", None, context=context)
    assert chrome["navegador"] == "Google Chrome"
    assert tareas_mac.due(context.store, "America/Monterrey")[1]["navegador"] == "Google Chrome"
    unknown = await preparar_en_mac(
        "ahora", ["https://a.com"], [], "Netscape", None, context=context
    )
    assert unknown["ok"] is False


async def test_google_account_is_used_and_must_be_known(context):
    store = context.store
    missing = await preparar_en_mac(
        "ahora", ["https://drive.google.com/drive/my-drive"], [], None, "personal", context=context
    )
    assert missing["ok"] is False and "guardar_cuenta_google" in missing["mensaje"]
    assert tareas_mac.save_account(store, "personal", " AbrahamValles620@gmail.com ") == (
        "abrahamvalles620@gmail.com"
    )
    assert tareas_mac.save_account(store, "trabajo", "no-es-correo") is None
    result = await preparar_en_mac(
        "ahora",
        [
            "https://drive.google.com/drive/search?q=metabolismo&authuser=otra@x.com",
            "https://uworld.com",
        ],
        [],
        None,
        "personal",
        context=context,
    )
    assert result["paginas"] == [
        "https://drive.google.com/drive/search?q=metabolismo&authuser=abrahamvalles620%40gmail.com",
        "https://uworld.com",  # No es de Google: queda igual.
    ]


def test_open_youtube_means_home_not_search():
    assert tareas_mac.clean_pages(
        [
            "https://www.youtube.com/results?search_query=YouTube",
            "https://www.youtube.com/results?search_query=riñón+boards",
        ]
    ) == [
        "https://www.youtube.com",
        "https://www.youtube.com/results?search_query=riñón+boards",
    ]


async def test_save_google_account_tool(context):
    from app.tools.guardar_cuenta_google import guardar_cuenta_google

    result = await guardar_cuenta_google("trabajo", "dr.abrahamvalles@gmail.com", context=context)
    assert result == {"ok": True, "tipo": "trabajo", "correo": "dr.abrahamvalles@gmail.com"}
    assert tareas_mac.read_accounts(context.store) == {"trabajo": "dr.abrahamvalles@gmail.com"}
