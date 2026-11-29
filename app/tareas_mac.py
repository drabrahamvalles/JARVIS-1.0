"""Tareas para la Mac: «abre YouTube» o «a las 4 tenme abierto esto y esto».

El Dr. Valles le dice a JARVIS exactamente qué abrir, ya o a qué hora. Las páginas se
abren en Safari, salvo que él nombre otro navegador. La herramienta preparar_en_mac lo
guarda aquí (usuarios/{id}/estado/tareas_mac). El oído de la Mac pregunta cada minuto
con GET /mac/tareas (y justo después de contestarle algo); cuando toca, abre las páginas
y las apps, y reporta con POST /mac/tareas/hecho. Si la Mac estuvo cerrada, la tarea se
hace al abrirla, siempre que no hayan pasado más de 2 horas; después se descarta.

Por seguridad solo se guardan direcciones http(s) y nombres de apps simples, y solo las
que el usuario dijo con sus propias palabras.
"""

import re
import secrets
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from app import trato
from app.storage import Store

MAX_TAREAS = 20
MAX_PAGINAS = 10
MAX_APPS = 5
MAX_URL = 2000
VENCE = timedelta(hours=2)
HORIZONTE = timedelta(days=7)
_URL = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_APP = re.compile(r"[\w][\w .+&-]{0,39}")
NAVEGADORES = ("Safari", "Google Chrome", "Firefox", "Arc", "Microsoft Edge", "Brave Browser")
_ALIAS_NAVEGADOR = {
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "edge": "Microsoft Edge",
    "microsoft edge": "Microsoft Edge",
    "brave": "Brave Browser",
    "brave browser": "Brave Browser",
    "firefox": "Firefox",
    "arc": "Arc",
    "safari": "Safari",
}


def browser_name(value: str | None) -> str | None:
    """Nombre de la app del navegador; Safari si no dijo ninguno; None si no se conoce."""
    if not value or not value.strip():
        return "Safari"
    return _ALIAS_NAVEGADOR.get(" ".join(value.split()).casefold())


TIPOS_CUENTA = ("personal", "trabajo")
_CORREO = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def read_accounts(store: Store) -> dict[str, str]:
    data = (store.read_estado("cuentas") or {}).get("google") or {}
    return {kind: str(data[kind]) for kind in TIPOS_CUENTA if data.get(kind)}


def save_account(store: Store, kind: str, email: str) -> str | None:
    """Guarda su cuenta de Google personal o de trabajo; None si el correo no es válido."""
    text = email.strip().lower()
    if kind not in TIPOS_CUENTA or _CORREO.fullmatch(text) is None:
        return None
    accounts = read_accounts(store)
    accounts[kind] = text
    store.write_estado("cuentas", {"google": accounts})
    return text


def with_account(url: str, email: str) -> str:
    """Abre un servicio de Google con esa cuenta (authuser); otros sitios quedan igual."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host != "google.com" and not host.endswith(".google.com"):
        return url
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "authuser"]
    query.append(("authuser", email))
    return urlunsplit(parts._replace(query=urlencode(query)))


def home_if_self_search(url: str) -> str:
    """«Abre YouTube» no es buscar «youtube» dentro de YouTube."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host == "youtube.com" and parts.path.rstrip("/") == "/results":
        term = dict(parse_qsl(parts.query)).get("search_query", "")
        if " ".join(term.split()).casefold() in ("", "youtube", "you tube"):
            return "https://www.youtube.com"
    return url


def clean_pages(values: list[str]) -> list[str] | None:
    pages = []
    for value in values:
        text = value.strip()
        if not text:
            continue
        if len(text) > MAX_URL or _URL.fullmatch(text) is None:
            return None
        text = home_if_self_search(text)
        if text not in pages:
            pages.append(text)
    return pages[:MAX_PAGINAS]


def clean_apps(values: list[str]) -> list[str] | None:
    apps = []
    for value in values:
        text = " ".join(value.split())
        if not text:
            continue
        if _APP.fullmatch(text) is None:
            return None
        if text not in apps:
            apps.append(text)
    return apps[:MAX_APPS]


def _load(store: Store) -> list[dict[str, Any]]:
    return list((store.read_estado("tareas_mac") or {}).get("tareas") or [])


def _save(store: Store, items: list[dict[str, Any]]) -> None:
    store.write_estado("tareas_mac", {"tareas": items[-MAX_TAREAS:]})


def add(
    store: Store,
    when: datetime,
    pages: list[str],
    apps: list[str],
    now: datetime,
    browser: str = "Safari",
    immediate: bool = False,
) -> dict[str, Any]:
    items = [i for i in _load(store) if datetime.fromisoformat(i["hora"]) + VENCE > now]
    item = {
        "id": secrets.token_hex(4),
        "hora": when.isoformat(timespec="minutes"),
        "paginas": pages,
        "apps": apps,
        "navegador": browser,
        # «Abre YouTube»: JARVIS ya contestó en voz; la Mac no vuelve a hablar.
        "inmediata": immediate,
    }
    _save(store, items + [item])
    return item


def due(store: Store, zone_name: str) -> list[dict[str, Any]]:
    """Las que ya tocan (y no se vencieron). Las vencidas se borran."""
    now = datetime.now(ZoneInfo(zone_name))
    items = _load(store)
    alive = [i for i in items if datetime.fromisoformat(i["hora"]) + VENCE > now]
    if len(alive) != len(items):
        _save(store, alive)
    ready = [i for i in alive if datetime.fromisoformat(i["hora"]) <= now]
    zone = ZoneInfo(zone_name)
    return [
        {
            "id": item["id"],
            "paginas": item["paginas"],
            "apps": item["apps"],
            "navegador": item.get("navegador") or "Safari",
            "texto": ""
            if item.get("inmediata")
            else f"{trato.inicio()}, ya le dejé listo lo de las "
            f"{datetime.fromisoformat(item['hora']).astimezone(zone).strftime('%H:%M')}.",
        }
        for item in ready
    ]


def mark_done(store: Store, ids: list[str]) -> int:
    items = _load(store)
    wanted = set(ids)
    left = [i for i in items if i["id"] not in wanted]
    if len(left) != len(items):
        _save(store, left)
    return len(items) - len(left)
