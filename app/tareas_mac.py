"""Tareas para la Mac: «a las 4 tenme abierto esto y esto».

El Dr. Valles le dice a JARVIS exactamente qué abrir y a qué hora. La herramienta
preparar_en_mac lo guarda aquí (usuarios/{id}/estado/tareas_mac). El oído de la Mac
pregunta cada minuto con GET /mac/tareas; cuando llega la hora abre las páginas en Safari
y las apps, y reporta con POST /mac/tareas/hecho. Si la Mac estuvo cerrada, la tarea se
hace al abrirla, siempre que no hayan pasado más de 2 horas; después se descarta.

Por seguridad solo se guardan direcciones http(s) y nombres de apps simples, y solo las
que el usuario dijo con sus propias palabras.
"""

import re
import secrets
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.storage import Store

MAX_TAREAS = 20
MAX_PAGINAS = 10
MAX_APPS = 5
MAX_URL = 2000
VENCE = timedelta(hours=2)
HORIZONTE = timedelta(days=7)
_URL = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_APP = re.compile(r"[\w][\w .+&-]{0,39}")


def clean_pages(values: list[str]) -> list[str] | None:
    pages = []
    for value in values:
        text = value.strip()
        if not text:
            continue
        if len(text) > MAX_URL or _URL.fullmatch(text) is None:
            return None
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
    store: Store, when: datetime, pages: list[str], apps: list[str], now: datetime
) -> dict[str, Any]:
    items = [i for i in _load(store) if datetime.fromisoformat(i["hora"]) + VENCE > now]
    item = {
        "id": secrets.token_hex(4),
        "hora": when.isoformat(timespec="minutes"),
        "paginas": pages,
        "apps": apps,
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
            "texto": f"Doctor, ya le dejé listo lo de las "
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
