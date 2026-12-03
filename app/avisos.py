"""Avisos de salida: le dicen al Dr. Valles, en voz alta, cuándo salir a cada evento.

El despertador de Cloud Scheduler llama POST /tareas/avisos cada 10 minutos de 4:00 a
23:50. Para cada evento con hora de las próximas horas:

1. Hora de llegada: la del evento; en vuelos, 3 h antes si es internacional y 2 h si es
   nacional (aeropuertos de config.yaml).
2. Hora real de salida = llegada − camino con tráfico (Routes API, con la predicción para
   la hora de salida) − tiempo extra al llegar (estacionarse, caminar, fila de palomitas;
   ver app/llegada.py). Desde una hora antes de salir se recalcula cada 15 minutos.
   Si el camino es de 3 minutos o menos, ya llegó: no hay avisos.
3. Tres avisos cortos: 20 min antes de la hora real («le recuerdo salir en 15 minutos
   al aeropuerto para tomar su vuelo», con 5 de colchón), 5 min antes («ya es hora de
   salir…») y a la hora real, solo si sigue donde estaba («ya va tarde: salga ya…»).

Para que el iPhone hable sin que lo toquen, cada aviso es un correo de JARVIS, enviado
desde su Gmail, con el asunto «Aviso de JARVIS»; un Atajo con el disparador de correo lo
lee en voz alta. Va a su correo de iCloud si AVISOS_CORREO lo tiene (iCloud avisa al
iPhone al instante; Gmail en la app Mail solo se revisa cada tanto); si no, a su mismo
Gmail. Siempre a sus propias cuentas, nunca a terceros. Routes API se llama con la cuenta
de servicio.
"""

import logging
import math
import os
import re
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from starlette.concurrency import run_in_threadpool

from app import trato
from app.calendario import Evento, get_calendar
from app.expediente import for_instructions, resolve_place
from app.expediente import read_all as read_profile
from app.gmail import get_gmail
from app.llegada import Margen, fallback
from app.storage import Store

usage_logger = logging.getLogger("jarvis.usage")

ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
SCOPES = ("https://www.googleapis.com/auth/cloud-platform",)
ASUNTO = "Aviso de JARVIS"
HORIZONTE = timedelta(hours=6)
# Primer cálculo del camino cuando falta esto para la hora de llegada.
PRIMER_CALCULO = timedelta(hours=4)
# Desde una hora antes de salir, el camino se recalcula cada 15 minutos.
VIGILAR_DESDE = timedelta(hours=1)
RECALCULAR_CADA = timedelta(minutes=15)
RECALCULAR_LEJOS = timedelta(hours=1)
ANTICIPO_NACIONAL = timedelta(hours=2)
ANTICIPO_INTERNACIONAL = timedelta(hours=3)
UBICACION_VIEJA = timedelta(hours=12)
# Si la ubicación nueva está a más de esto de donde estaba en el primer aviso, ya salió.
YA_SALIO_METROS = 300
MAX_CONSULTAS_DIA = 60
SIN_CAMINO_ANTES = timedelta(minutes=30)
# «Hay mucho tráfico» solo si el camino de hoy tarda al menos 30 % más que con la calle
# libre y al menos 8 minutos más. Si no, el aviso no menciona el tráfico.
TRAFICO_PESADO_PROPORCION = 1.3
TRAFICO_PESADO_MINUTOS = 8
_CORREO = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def destination_from_env(env: dict[str, str] | None = None) -> str | None:
    """Su correo de iCloud (AVISOS_CORREO) para los avisos; None si no hay o no es válido."""
    raw = (env if env is not None else os.environ).get("AVISOS_CORREO", "").strip().lower()
    if raw and _CORREO.fullmatch(raw) is None:
        usage_logger.info("avisos_correo invalido: se usa el Gmail propio")
        return None
    return raw or None


# Camino de esto o menos: ya está en el lugar.
YA_LLEGO_MINUTOS = 3
_IATA = re.compile(r"\b[A-Z]{3}\b")
# (aviso, minutos antes de la hora real de salida)
AVISOS = (("aviso_15", 20), ("aviso_hora", 5), ("aviso_tarde", 0))
# Juntas en línea (Zoom, Meet, Teams): no hay camino; 15 y 2 minutos antes de empezar.
AVISOS_VIRTUALES = (("virtual_15", 15), ("virtual_2", 2))


_COORDS = re.compile(r"^\s*(-?\d{1,2}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)\s*$")


def _waypoint(destination: str) -> dict[str, Any]:
    match = _COORDS.match(destination)
    if match:
        lat, lon = float(match[1]), float(match[2])
        return {"location": {"latLng": {"latitude": lat, "longitude": lon}}}
    return {"address": destination}


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 6_371_000 * 2 * math.asin(math.sqrt(h))


@dataclass(frozen=True)
class Plan:
    llegada: datetime
    destino: str | None
    # Frase corta para la voz: «al aeropuerto para tomar su vuelo», «para su cita».
    frase: str


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text[:2] != text[:2].upper() else text


def plan_for(event: Evento, start: datetime, airports: dict[str, str]) -> Plan:
    """Hora a la que hay que llegar, a dónde y cómo decirlo en pocas palabras."""
    title = event.titulo
    if "vuelo" not in title.casefold():
        return Plan(start, event.lugar, f"para su {_lower_first(title)}")
    codes = _IATA.findall(title)
    national = bool(codes) and all(code in airports for code in codes)
    lead = ANTICIPO_NACIONAL if national else ANTICIPO_INTERNACIONAL
    first = codes[0] if codes else None
    if event.lugar:
        destination = event.lugar
    elif first in airports:
        destination = f"Aeropuerto de {airports[first]}"
    else:
        destination = f"Aeropuerto {first}" if first else None
    return Plan(start - lead, destination, "al aeropuerto para tomar su vuelo")


def heavy_traffic(minutes: int | None, free: int | None) -> bool:
    """¿El tráfico de hoy es fuera de lo normal? (camino con tráfico vs. calle libre)."""
    if not minutes or not free:
        return False
    return minutes >= free * TRAFICO_PESADO_PROPORCION and minutes - free >= TRAFICO_PESADO_MINUTOS


def message_for(notice: str, plan: Plan, heavy: bool = False) -> str:
    """Avisos cortos: lo justo para saber qué hacer. El tiempo extra al llegar
    (estacionarse, caminar) se cuenta pero no se dice; el tráfico, solo si es pesado."""
    if notice == "aviso_15":
        if heavy:
            return (
                f"{trato.inicio()}, le recomiendo salir en 15 minutos {plan.frase}, "
                "porque hay mucho tráfico."
            )
        return f"{trato.inicio()}, le recuerdo salir en 15 minutos {plan.frase}."
    if notice == "aviso_hora":
        if heavy:
            return f"{trato.inicio()}, ya es hora de salir {plan.frase}; hay mucho tráfico."
        return f"{trato.inicio()}, ya es hora de salir {plan.frase}."
    return f"{trato.inicio()}, ya va tarde: salga ya {plan.frase}."


def every_ten_minutes(now: datetime) -> bool:
    """El despertador suena cada 2 minutos; lo demás (rutina, recados) va cada 10."""
    return now.minute % 10 < 2


def virtual_message(event: Evento, minutes: int) -> str:
    """«Doctor, su junta por Zoom empieza en 15 minutos.»"""
    title = _lower_first(event.titulo)
    platform = event.virtual or ""
    key = platform.split()[-1].casefold() if platform else ""
    by = f" por {platform}" if platform and key not in title.casefold() else ""
    return f"{trato.inicio()}, su {title}{by} empieza en {minutes} minutos."


def _start(event: Evento, zone: ZoneInfo) -> datetime | None:
    if event.todo_el_dia:
        return None
    try:
        return datetime.strptime(event.inicio, "%Y-%m-%d %H:%M").replace(tzinfo=zone)
    except ValueError:
        return None


def still_there(
    info: dict[str, Any],
    here: tuple[float, float] | None,
    location: dict[str, Any] | None,
    left_at: str | None,
) -> bool:
    """«Ya va tarde» solo con pruebas recientes de que sigue donde estaba.

    No basta con no saber: si la última ubicación es de antes del primer aviso, no se
    sabe si ya salió y no se le regaña. Si se conectó al carro después del primer aviso,
    ya salió.
    """
    origin = info.get("origen")
    try:
        # Se comparan fechas reales: la ubicación llega en UTC y los avisos en hora local.
        first = datetime.fromisoformat(info.get("aviso_15") or info["aviso_hora"])
        seen = datetime.fromisoformat(location["en"]) if location else None
        left = datetime.fromisoformat(left_at) if left_at else None
    except (KeyError, TypeError, ValueError):
        return False
    if not origin or here is None or seen is None:
        return False
    if left is not None and left >= first:
        return False
    if seen < first:
        return False
    return distance_m((origin[0], origin[1]), here) <= YA_SALIO_METROS


def due_notice(info: dict[str, Any], leave: datetime, now: datetime) -> str | None:
    """El aviso que toca ahora (el más reciente que ya venció y no se ha dicho)."""
    due = None
    for notice, before in AVISOS:
        if now >= leave - timedelta(minutes=before):
            due = notice
    if due is None or info.get(due):
        return None
    return due


class Avisos:
    def __init__(
        self,
        airports: dict[str, str],
        *,
        credentials: Any = None,
        project: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        margin: Callable[[Evento, bool, str | None], Awaitable[Margen]] | None = None,
    ) -> None:
        self.airports = airports
        # Sin modelo (pruebas o sin llave de OpenAI) no se agrega tiempo extra.
        self.margin = margin
        self._credentials = credentials
        self._project = project
        self._transport = transport
        self._lock = threading.Lock()
        self._own_address: str | None = destination_from_env()

    def _token(self) -> tuple[str, str]:
        with self._lock:
            if self._credentials is None:
                import google.auth

                self._credentials, project = google.auth.default(scopes=list(SCOPES))
                self._project = self._project or project
            if not self._credentials.valid:
                from google.auth.transport.requests import Request

                self._credentials.refresh(Request())
            return self._credentials.token, self._project or ""

    async def travel_minutes(
        self, origin: tuple[float, float], destination: str, departure: datetime | None
    ) -> int | None:
        return (await self.travel(origin, destination, departure))[0]

    async def travel(
        self, origin: tuple[float, float], destination: str, departure: datetime | None
    ) -> tuple[int | None, int | None]:
        """Minutos de camino con tráfico y, si Google lo da, con la calle libre."""
        token, project = await run_in_threadpool(self._token)
        body: dict[str, Any] = {
            "origin": {"location": {"latLng": {"latitude": origin[0], "longitude": origin[1]}}},
            "destination": _waypoint(destination),
            "travelMode": "DRIVE",
            "routingPreference": "TRAFFIC_AWARE",
            "languageCode": "es-MX",
        }
        if departure is not None:
            # Predicción del tráfico para la hora en que va a salir.
            body["departureTime"] = departure.isoformat()
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(8.0, connect=3.0), transport=self._transport
            ) as client:
                response = await client.post(
                    ROUTES_URL,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "X-Goog-User-Project": project,
                        "X-Goog-FieldMask": "routes.duration,routes.staticDuration",
                    },
                    json=body,
                )
        except httpx.HTTPError as exc:
            # Sin red: se usa el cálculo anterior o el aviso simple.
            usage_logger.info("routes_api error=%s", type(exc).__name__)
            return None, None
        usage_logger.info("routes_api status=%d", response.status_code)
        if response.status_code != 200:
            return None, None
        routes = response.json().get("routes") or []
        try:
            seconds = int(str(routes[0]["duration"]).rstrip("s"))
        except (IndexError, KeyError, ValueError):
            return None, None
        try:
            free = max(1, round(int(str(routes[0]["staticDuration"]).rstrip("s")) / 60))
        except (KeyError, ValueError):
            free = None
        return max(1, round(seconds / 60)), free

    async def _to_self(self, subject: str, text: str) -> None:
        """Correo de JARVIS a él mismo: a su iCloud (AVISOS_CORREO) o, si no, a su Gmail."""
        gmail = get_gmail()
        if self._own_address is None:
            self._own_address = await gmail.own_address()
        await gmail.send([self._own_address], subject, text)

    async def speak(self, text: str) -> None:
        await self._to_self(ASUNTO, text)

    async def notify(self, text: str) -> None:
        """Aviso en silencio: otro asunto, que el iPhone no lee en voz alta (solo notifica)."""
        from app.recados import ASUNTO_URGENTE

        await self._to_self(ASUNTO_URGENTE, text)

    async def run(self, store: Store, zone_name: str) -> dict[str, Any]:
        zone = ZoneInfo(zone_name)
        now = datetime.now(zone)
        state = await run_in_threadpool(store.read_avisos_salida) or {}
        tracked: dict[str, dict[str, Any]] = dict(state.get("eventos") or {})
        today = now.date().isoformat()
        calls = int((state.get("consultas") or {}).get(today, 0))

        here = None
        location = await run_in_threadpool(store.read_ubicacion)
        if location:
            try:
                if now - datetime.fromisoformat(location["en"]) <= UBICACION_VIEJA:
                    here = (float(location["lat"]), float(location["lon"]))
            except (KeyError, TypeError, ValueError):
                here = None

        try:
            profile = await run_in_threadpool(read_profile, store)
            places = profile["lugares"]
            notes = for_instructions({"datos": profile.get("datos") or []})
        except Exception:
            places, notes = [], None
        events = await get_calendar().list_events(now.date(), (now + HORIZONTE).date(), zone_name)
        left_at = state.get("salida_en")
        spoken: list[str] = []
        errors: list[Exception] = []
        for event in events:
            try:
                calls = await self._handle(
                    event, zone, now, tracked, places, here, location, left_at, calls, spoken, notes
                )
            except Exception as exc:
                # Un evento que falla no detiene los demás ni borra lo que ya se dijo.
                errors.append(exc)

        cutoff = now - timedelta(days=1)
        kept = {}
        for key, value in tracked.items():
            try:
                when = datetime.strptime(key.rsplit("@", 1)[1], "%Y-%m-%d %H:%M")
            except (IndexError, ValueError):
                continue
            if when.replace(tzinfo=zone) >= cutoff:
                kept[key] = value
        # Se relee la señal de carro: pudo llegar mientras corría esta revisión.
        latest = await run_in_threadpool(store.read_avisos_salida) or {}
        await run_in_threadpool(
            store.write_avisos_salida,
            {
                "eventos": kept,
                "consultas": {today: calls},
                "salida_en": latest.get("salida_en") or left_at,
            },
        )
        usage_logger.info(
            "avisos_salida eventos=%d hablados=%d errores=%d", len(events), len(spoken), len(errors)
        )
        if errors:
            # Lo dicho ya quedó guardado; el error se reporta para la salud de la conexión.
            raise errors[0]
        return {"hablados": spoken}

    async def _virtual(
        self,
        event: Evento,
        start: datetime,
        now: datetime,
        tracked: dict[str, dict[str, Any]],
        spoken: list[str],
    ) -> None:
        """Junta en línea: «empieza en 15 minutos» y «empieza en 2 minutos»."""
        info = tracked.setdefault(f"{event.id}@{event.inicio}", {})
        due = None
        for notice, before in AVISOS_VIRTUALES:
            # El despertador suena cada 2 minutos: se acepta 1 minuto antes para que el
            # aviso de «15 minutos» no llegue diciendo «14».
            if now >= start - timedelta(minutes=before + 1):
                due = (notice, before)
        if due is None or info.get(due[0]):
            return
        notice, before = due
        left = max(1, round((start - now).total_seconds() / 60))
        await self.speak(virtual_message(event, min(before, left)))
        for earlier, _ in AVISOS_VIRTUALES[: [n for n, _ in AVISOS_VIRTUALES].index(notice) + 1]:
            info.setdefault(earlier, now.isoformat())
        spoken.append(event.titulo)

    async def _handle(
        self,
        event: Evento,
        zone: ZoneInfo,
        now: datetime,
        tracked: dict[str, dict[str, Any]],
        places: list[dict[str, Any]],
        here: tuple[float, float] | None,
        location: dict[str, Any] | None,
        left_at: str | None,
        calls: int,
        spoken: list[str],
        notes: str | None = None,
    ) -> int:
        """Revisa un evento y dice el aviso que toque. Devuelve las consultas de ruta usadas."""
        start = _start(event, zone)
        if start is None or not now <= start <= now + HORIZONTE:
            return calls
        if event.virtual:
            await self._virtual(event, start, now, tracked, spoken)
            return calls
        plan = plan_for(event, start, self.airports)
        # «Consultorio» o «Cita en el hospital» se traducen al lugar guardado.
        saved = resolve_place(places, event.lugar, event.titulo)
        if saved and not ("vuelo" in event.titulo.casefold() and event.lugar):
            plan = Plan(plan.llegada, saved, plan.frase)
        if plan.llegada - now > PRIMER_CALCULO:
            return calls
        info = tracked.setdefault(f"{event.id}@{event.inicio}", {})
        minutes = info.get("minutos")
        if "margen" not in info:
            # Sin lugar (una llamada) no hay dónde estacionarse; vuelos: el anticipo lo cubre.
            if not plan.destino or "vuelo" in event.titulo.casefold() or self.margin is None:
                info["margen"] = Margen(0, "").to_dict()
            else:
                try:
                    margin = await self.margin(event, saved is not None, notes)
                except Exception:
                    margin = fallback(saved is not None)
                info["margen"] = margin.to_dict()
        extra = int((info.get("margen") or {}).get("minutos") or 0)

        if plan.destino and here is not None and not info.get("aviso_tarde"):
            leave = plan.llegada - timedelta(minutes=minutes + extra) if minutes else None
            checked = info.get("calculado_en")
            age = now - datetime.fromisoformat(checked) if checked else None
            watching = leave is not None and leave - now <= VIGILAR_DESDE
            every = RECALCULAR_CADA if watching else RECALCULAR_LEJOS
            if (age is None or age >= every) and calls < MAX_CONSULTAS_DIA:
                calls += 1
                departure = leave if leave is not None and leave > now else None
                new, free = await self.travel(here, plan.destino, departure)
                if new is not None:
                    minutes = info["minutos"] = new
                    info["sin_trafico"] = free
                    info["calculado_en"] = now.isoformat()

        if minutes is None:
            # Sin lugar, sin ubicación o sin ruta: un solo aviso media hora antes (más el
            # tiempo extra al llegar).
            ahead = SIN_CAMINO_ANTES + timedelta(minutes=extra)
            if plan.llegada - now <= ahead and not info.get("aviso_hora"):
                await self.speak(message_for("aviso_hora", plan))
                info["aviso_hora"] = now.isoformat()
                spoken.append(event.titulo)
            return calls

        if minutes <= YA_LLEGO_MINUTOS:
            # Ya está ahí (o a la vuelta): avisarle que salga no tiene sentido.
            info.setdefault("ya_llego", now.isoformat())
            return calls
        leave = plan.llegada - timedelta(minutes=minutes + extra)
        notice = due_notice(info, leave, now)
        if notice is None:
            return calls
        if notice == "aviso_tarde" and not still_there(info, here, location, left_at):
            if info.get("aviso_hora"):
                info[notice] = "sin_aviso"
                return calls
            # La revisión de cada 10 minutos cayó después de la ventana de «ya es hora» (5
            # minutos): sin pruebas de que siga ahí no se le regaña, pero sí se le dice.
            notice = "aviso_hora"
        heavy = heavy_traffic(minutes, info.get("sin_trafico"))
        await self.speak(message_for(notice, plan, heavy))
        for earlier, _ in AVISOS[: [n for n, _ in AVISOS].index(notice) + 1]:
            info.setdefault(earlier, now.isoformat())
        if notice == "aviso_hora" and now >= leave:
            # Se dijo «ya es hora» en lugar del «ya va tarde» (sin pruebas de que siga ahí).
            # Se marca después de enviarlo: si Gmail falla, se reintenta.
            info.setdefault("aviso_tarde", "sin_aviso")
        if here and "origen" not in info:
            info["origen"] = list(here)
        spoken.append(event.titulo)
        return calls
