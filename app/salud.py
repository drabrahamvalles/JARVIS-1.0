"""Salud de las conexiones: si JARVIS pierde WHOOP, Gmail o Calendar, el briefing lo dice.

Cada integración anota su último resultado en usuarios/{id}/estado/salud. Un fallo de
permiso (Google o WHOOP rechazan el token) se avisa de inmediato porque no se arregla
solo; cualquier otro fallo solo se avisa si se repite, para no alarmar por un corte de red.
"""

import logging
import re
from datetime import UTC, datetime
from typing import Any

from starlette.concurrency import run_in_threadpool

from app.storage import Store

logger = logging.getLogger(__name__)

NOMBRES = {"whoop": "WHOOP", "gmail": "Gmail", "calendario": "Google Calendar"}
FALLOS_PARA_AVISAR = 2
# El token se rechazó (WHOOP o Gmail al refrescar) o Google negó el acceso.
_PERMISO = re.compile(r"\btoken HTTP 40[01]\b|^HTTP 40[13]$")


def kind_of(exc: Exception) -> str:
    return "permiso" if _PERMISO.search(str(exc)) else type(exc).__name__


def _record(store: Store, name: str, ok: bool, kind: str | None) -> None:
    state = store.read_salud() or {}
    previous = state.get(name) or {}
    failures = 0 if ok else int(previous.get("fallos", 0)) + 1
    state[name] = {
        "ok": ok,
        "en": datetime.now(UTC).isoformat(),
        "error": None if ok else kind,
        "fallos": failures,
    }
    store.write_salud({key: value for key, value in state.items() if key in NOMBRES})


async def record(store: Store | None, name: str, ok: bool, exc: Exception | None = None) -> None:
    """Anota el resultado sin interrumpir nunca la petición que lo llama."""
    if store is None:
        return
    try:
        await run_in_threadpool(_record, store, name, ok, kind_of(exc) if exc else None)
    except Exception as error:
        logger.warning("storage_failed operation=health_write kind=%s", type(error).__name__)


def health_sentence(state: dict[str, Any] | None) -> str | None:
    if not state:
        return None
    broken = [
        NOMBRES[name]
        for name, item in state.items()
        if name in NOMBRES
        and not item.get("ok")
        and (item.get("error") == "permiso" or int(item.get("fallos", 0)) >= FALLOS_PARA_AVISAR)
    ]
    if not broken:
        return None
    who = " y con ".join(broken)
    return f"Aviso: perdí la conexión con {who}; hay que revisarla."
