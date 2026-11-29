"""Recados: invitaciones de WhatsApp que JARVIS le dice al Dr. Valles en buen momento.

La revisión de WhatsApp encuentra invitaciones («¿quién quiere ir con la abuelita hoy a
las 9?») a las que él no ha contestado y las deja aquí como recados. El despertador
(cada 10 minutos), la llegada al carro y ponerse los AirPods llaman entregar(), que decide:

- Momento seguro (subió al carro o se puso los AirPods hace menos de 30 minutos) o libre
  (sin evento en curso, fuera del consultorio, sin modo Concentración ni «no me
  interrumpas»): se lo dice en voz alta por el canal de avisos y pregunta «¿Me escuchó?».
  Si no contesta, lo repite cada 30 minutos, máximo 3 veces; después va al briefing.
- Ocupado: espera. Si el evento es en menos de 2 horas (urgente), le manda una sola vez
  un correo «JARVIS urgente» que el iPhone NO lee en voz alta: solo llega la notificación.

La Mac (oído) también puede darlos: pide los pendientes con GET /recados, escucha si hay
una conversación y reporta con POST /recados/resultado. Mientras él usa la Mac, el
iPhone no los dice para no repetirlos.

Los recados nunca traen el nombre ni el número de un contacto no guardado.
"""

import re
import secrets
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from starlette.concurrency import run_in_threadpool

from app import trato
from app.calendario import get_calendar
from app.expediente import normalized
from app.storage import Store

MAX_RECADOS = 20
MAX_FRASE = 300
HORIZONTE = timedelta(days=14)
URGENTE = timedelta(hours=2)
REINTENTO = timedelta(minutes=30)
MAX_INTENTOS = 3
MAX_POR_AVISO = 3
VENTANA_SEGURA = timedelta(minutes=30)
CONCENTRACION_VIEJA = timedelta(hours=12)
CONVERSACION_RECIENTE = timedelta(minutes=15)
MAC_EN_USO = timedelta(minutes=15)
UBICACION_VIGENTE = timedelta(hours=2)
CERCA_METROS = 200
LUGARES_TRABAJO = ("consultorio", "trabajo", "hospital", "clinica")
# No se habla de noche (el despertador corre de 4:00 a 23:59).
HORARIO = ((7, 0), (22, 30))
# Un evento de todo el día cuenta como si empezara a las 9:00.
HORA_DIA_COMPLETO = 9
MARCA = "(JARVIS da un recado)"
ASUNTO_URGENTE = "JARVIS urgente"
# Ningún número de teléfono en un recado.
_NUMERO = re.compile(r"\d[\d\s().-]{6,}\d")


def _start(item: dict[str, Any], zone: ZoneInfo) -> datetime:
    text = item["inicio"]
    if len(text) == 10:
        day = date.fromisoformat(text)
        return datetime(day.year, day.month, day.day, HORA_DIA_COMPLETO, tzinfo=zone)
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=zone)


def _expired(item: dict[str, Any], zone: ZoneInfo, now: datetime) -> bool:
    if len(item["inicio"]) == 10:
        return date.fromisoformat(item["inicio"]) < now.date()
    return _start(item, zone) <= now


def spoken_hour(moment: datetime) -> str:
    """«a las 7 de la noche», «a la 1 y media de la tarde»."""
    hour = moment.hour % 12 or 12
    article = "a la" if hour == 1 else "a las"
    minutes = {0: "", 15: " y cuarto", 30: " y media"}.get(moment.minute, f":{moment.minute:02d}")
    if moment.hour < 12:
        part = "de la mañana"
    elif moment.hour < 19:
        part = "de la tarde"
    else:
        part = "de la noche"
    return f"{article} {hour}{minutes} {part}"


def spoken_when(item: dict[str, Any], zone: ZoneInfo, now: datetime) -> str:
    from app.briefing import MONTHS, WEEKDAYS

    start = _start(item, zone)
    days = (start.date() - now.date()).days
    if days == 0:
        day = "hoy"
    elif days == 1:
        day = "mañana"
    elif days < 7:
        day = f"el {WEEKDAYS[start.weekday()]}"
    else:
        day = f"el {WEEKDAYS[start.weekday()]} {start.day} de {MONTHS[start.month - 1]}"
    if len(item["inicio"]) == 10:
        return day
    return f"{day} {spoken_hour(start)}"


def sentence(item: dict[str, Any], zone: ZoneInfo, now: datetime) -> str:
    frase = item["frase"].rstrip(" .")
    return f"{frase[:1].upper()}{frase[1:]}, {spoken_when(item, zone, now)}."


def clean_frase(value: str) -> str | None:
    text = " ".join(value.split())[:MAX_FRASE].strip()
    if not text or _NUMERO.search(text):
        return None
    return text


def _load(store: Store) -> list[dict[str, Any]]:
    return list((store.read_estado("recados") or {}).get("recados") or [])


def _save(store: Store, items: list[dict[str, Any]]) -> None:
    store.write_estado("recados", {"recados": items[-MAX_RECADOS:]})


def add(store: Store, new: list[dict[str, str]], zone: ZoneInfo, now: datetime) -> int:
    """Guarda invitaciones nuevas ({frase, inicio}); ignora las repetidas o pasadas."""
    items = _load(store)
    keys = {(normalized(i["frase"]), i["inicio"]) for i in items}
    added = 0
    for entry in new:
        frase = clean_frase(entry.get("frase") or "")
        if frase is None:
            continue
        item = {"frase": frase, "inicio": entry["inicio"]}
        try:
            if _expired(item, zone, now) or _start(item, zone) > now + HORIZONTE:
                continue
        except ValueError:
            continue
        key = (normalized(frase), item["inicio"])
        if key in keys:
            continue
        keys.add(key)
        items.append(
            {
                **item,
                "id": secrets.token_hex(4),
                "creado": now.isoformat(timespec="minutes"),
                "intentos": 0,
            }
        )
        added += 1
    if added:
        _save(store, items)
    return added


def _recent(value: Any, now: datetime, window: timedelta) -> bool:
    if not value:
        return False
    try:
        return now - datetime.fromisoformat(value) <= window
    except (TypeError, ValueError):
        return False


def _future(value: Any, now: datetime) -> bool:
    try:
        return bool(value) and datetime.fromisoformat(value) > now
    except (TypeError, ValueError):
        return False


async def _in_event(zone_name: str, now: datetime) -> bool:
    events = await get_calendar().list_events(now.date(), now.date(), zone_name)
    stamp = now.strftime("%Y-%m-%d %H:%M")
    return any(not e.todo_el_dia and e.inicio <= stamp < e.fin for e in events)


def _at_work(store: Store, now: datetime) -> bool:
    from app.rutina import distance_m

    location = store.read_ubicacion()
    if not location or not _recent(location.get("en"), now, UBICACION_VIGENTE):
        return False
    profile = store.read_expediente() or {}
    here = (float(location["lat"]), float(location["lon"]))
    for place in profile.get("lugares") or []:
        if place.get("lat") is None:
            continue
        name = normalized(place["nombre"])
        if any(word in name for word in LUGARES_TRABAJO) and (
            distance_m(here, (place["lat"], place["lon"])) <= CERCA_METROS
        ):
            return True
    return False


async def availability(store: Store, zone_name: str, now: datetime) -> tuple[str, str]:
    """(«seguro» | «libre» | «ocupado», motivo)."""
    state = await run_in_threadpool(store.read_estado, "disponibilidad") or {}
    if _future(state.get("no_interrumpir_hasta"), now):
        return "ocupado", "no_interrumpir"
    if state.get("concentracion") and _recent(
        state.get("concentracion_en"), now, CONCENTRACION_VIEJA
    ):
        return "ocupado", "concentracion"
    if _recent(state.get("conversacion_en"), now, CONVERSACION_RECIENTE):
        return "ocupado", "conversacion"
    if not HORARIO[0] <= (now.hour, now.minute) <= HORARIO[1]:
        return "ocupado", "horario"
    if _recent(state.get("audifonos_en"), now, VENTANA_SEGURA):
        return "seguro", "audifonos"
    departures = await run_in_threadpool(store.read_avisos_salida) or {}
    if _recent(departures.get("salida_en"), now, VENTANA_SEGURA):
        return "seguro", "carro"
    try:
        if await _in_event(zone_name, now):
            return "ocupado", "evento"
    except Exception:
        # Sin calendario no se sabe: mejor no interrumpir.
        return "ocupado", "sin_calendario"
    if await run_in_threadpool(_at_work, store, now):
        return "ocupado", "trabajo"
    return "libre", "libre"


def _eligible(item: dict[str, Any], now: datetime) -> bool:
    return (
        not item.get("escuchado")
        and int(item.get("intentos", 0)) < MAX_INTENTOS
        and not _recent(item.get("ultimo_intento"), now, REINTENTO - timedelta(minutes=1))
    )


_ORDINAL = ("Uno", "Dos", "Tres")


def speech(texts: list[str]) -> str:
    """Lo que se dice en voz alta; siempre termina en pregunta para escuchar el «sí»."""
    if len(texts) == 1:
        return f"{trato.inicio()}, un recado: {texts[0]} ¿Me escuchó?"
    count = {2: "dos", 3: "tres"}.get(len(texts), str(len(texts)))
    body = " ".join(f"{n}: {t}" for n, t in zip(_ORDINAL, texts, strict=False))
    return f"{trato.inicio()}, tengo {count} recados. {body} ¿Me escuchó?"


async def _to_briefing(store: Store, item: dict[str, Any]) -> None:
    state = await run_in_threadpool(store.read_correo_revision) or {}
    notices = list(state.get("avisos") or [])
    notices.append({"tipo": "recado", "frase": item["frase"], "inicio": item["inicio"]})
    await run_in_threadpool(store.write_correo_revision, {**state, "avisos": notices[-20:]})


async def deliver(
    store: Store,
    zone_name: str,
    speak: Callable[[str], Awaitable[None]],
    notify: Callable[[str], Awaitable[None]],
) -> dict[str, Any]:
    zone = ZoneInfo(zone_name)
    now = datetime.now(zone)
    items = await run_in_threadpool(_load, store)
    live = [i for i in items if not i.get("escuchado") and not _expired(i, zone, now)]
    if not live:
        if len(live) != len(items):
            await run_in_threadpool(_save, store, live)
        return {"recados": []}

    status, reason = await availability(store, zone_name, now)
    state = await run_in_threadpool(store.read_estado, "disponibilidad") or {}
    mac_active = _recent(state.get("mac_en_uso_en"), now, MAC_EN_USO)
    done: list[str] = []
    to_say: list[dict[str, Any]] = []
    for item in sorted(live, key=lambda i: _start(i, zone)):
        urgent = _start(item, zone) - now <= URGENTE
        if int(item.get("intentos", 0)) >= MAX_INTENTOS:
            if not item.get("al_briefing"):
                await _to_briefing(store, item)
                item["al_briefing"] = True
                done.append("briefing")
            continue
        if status in ("seguro", "libre"):
            # Mientras la usa, la Mac (que escucha antes de hablar) se encarga.
            if not mac_active and _eligible(item, now) and len(to_say) < MAX_POR_AVISO:
                to_say.append(item)
        elif urgent and not item.get("urgente_notificado"):
            await notify(f"{sentence(item, zone, now)} Le aviso porque es pronto.")
            item["urgente_notificado"] = True
            done.append("urgente")
            # Guardado en seguida: nunca dos notificaciones del mismo recado.
            await run_in_threadpool(_save, store, live)
    # Se guarda antes de hablar: si el correo falla, la notificación urgente no se repite.
    await run_in_threadpool(_save, store, live)
    if to_say:
        text = speech([sentence(i, zone, now) for i in to_say])
        await speak(text)
        await run_in_threadpool(store.append_turn, MARCA, text)
        for item in to_say:
            item["intentos"] = int(item.get("intentos", 0)) + 1
            item["ultimo_intento"] = now.isoformat(timespec="minutes")
        done.append(f"dicho:{len(to_say)}")
    await run_in_threadpool(_save, store, live)
    return {"recados": done, "momento": reason}


def pending_for_mac(store: Store, zone_name: str) -> list[dict[str, Any]]:
    """Los que la Mac puede intentar decir ahora. Registra que él está usando la Mac."""
    zone = ZoneInfo(zone_name)
    now = datetime.now(zone)
    state = store.read_estado("disponibilidad") or {}
    store.write_estado(
        "disponibilidad", {**state, "mac_en_uso_en": now.isoformat(timespec="minutes")}
    )
    live = [i for i in _load(store) if not _expired(i, zone, now) and _eligible(i, now)]
    live.sort(key=lambda i: _start(i, zone))
    return [
        {
            "id": item["id"],
            "texto": sentence(item, zone, now),
            "urgente": _start(item, zone) - now <= URGENTE,
        }
        for item in live[:MAX_POR_AVISO]
    ]


async def record_result(
    store: Store,
    zone_name: str,
    ids: list[str],
    result: str,
    notify: Callable[[str], Awaitable[None]],
) -> int:
    """La Mac reporta: «hablado» (lo dijo), «escuchado» (él dijo que sí) u «ocupado»
    (oyó una conversación y no habló)."""
    zone = ZoneInfo(zone_name)
    now = datetime.now(zone)
    items = await run_in_threadpool(_load, store)
    wanted = set(ids)
    touched = 0
    spoken: list[str] = []
    for item in items:
        if item["id"] not in wanted:
            continue
        touched += 1
        if result == "escuchado":
            item["escuchado"] = True
        elif result == "hablado":
            item["intentos"] = int(item.get("intentos", 0)) + 1
            item["ultimo_intento"] = now.isoformat(timespec="minutes")
            spoken.append(sentence(item, zone, now))
        elif result == "ocupado" and not _expired(item, zone, now):
            if _start(item, zone) - now <= URGENTE and not item.get("urgente_notificado"):
                await notify(f"{sentence(item, zone, now)} Le aviso porque es pronto.")
                item["urgente_notificado"] = True
    if result == "ocupado":
        state = await run_in_threadpool(store.read_estado, "disponibilidad") or {}
        await run_in_threadpool(
            store.write_estado,
            "disponibilidad",
            {**state, "conversacion_en": now.isoformat(timespec="minutes")},
        )
    if spoken:
        # Queda en la conversación para que su «sí» llegue con contexto.
        await run_in_threadpool(store.append_turn, MARCA, speech(spoken))
    await run_in_threadpool(_save, store, items)
    return touched


def mark_heard(store: Store) -> int:
    """Él dijo que sí escuchó: se dan por entregados los recados ya dichos."""
    items = _load(store)
    count = 0
    for item in items:
        if not item.get("escuchado") and int(item.get("intentos", 0)) > 0:
            item["escuchado"] = True
            count += 1
    if count:
        _save(store, items)
    return count


def update_availability(store: Store, changes: dict[str, Any], now: datetime) -> dict[str, Any]:
    state = store.read_estado("disponibilidad") or {}
    stamp = now.isoformat(timespec="minutes")
    if changes.get("concentracion") is not None:
        state["concentracion"] = bool(changes["concentracion"])
        state["concentracion_en"] = stamp
    if changes.get("audifonos"):
        state["audifonos_en"] = stamp
    if "no_interrumpir_hasta" in changes:
        state["no_interrumpir_hasta"] = changes["no_interrumpir_hasta"]
    store.write_estado("disponibilidad", state)
    return state
