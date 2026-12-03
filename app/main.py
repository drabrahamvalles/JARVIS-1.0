import asyncio
import logging
import secrets as secure
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    OpenAIError,
    RateLimitError,
)
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from app import recados, salud, tareas_mac
from app.avisos import Avisos, every_ten_minutes
from app.brain import Brain, BrainError
from app.briefing import Briefing, BriefingError
from app.calendario import CalendarioError, CalendarioNoConfigurado
from app.context import TimezoneResolver, active_timezone
from app.gmail import GmailError, GmailNoConfigurado
from app.llegada import Estimador
from app.registry import ToolRegistry
from app.revision_correo import RevisorCorreo, notice_sentence
from app.revision_whatsapp import LoteWhatsApp, RevisorWhatsApp
from app.rutina import Rutina, distance_m
from app.schemas import (
    AskRequest,
    AskResponse,
    BriefingRequest,
    BriefingResponse,
    CapturaRequest,
    CapturaResponse,
    DisponibilidadRequest,
    RecadosResultadoRequest,
    TareasHechasRequest,
    UbicacionRequest,
    WhoopRequest,
    WhoopResponse,
)
from app.settings import ROOT, AppConfig, Secrets, load_config, load_secrets, runtime_environment
from app.storage import Store, build_store
from app.tools.captura import (
    Captura,
    CapturaError,
    ImagenDemasiadoGrandeError,
    ImagenInvalidaError,
)
from app.whoop import WhoopError, WhoopNoConfigurado, get_whoop

logger = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)
WHOOP_PENDIENTE = (
    "WHOOP todavía está calculando su noche; en cuanto termine le doy su recuperación."
)


def append_location_log(store, location: dict) -> None:
    """Historial para aprender lugares; se salta puntos repetidos de menos de 20 minutos."""
    log = store.read_ubicaciones() or {}
    points = list(log.get("puntos") or [])
    if points:
        last = points[-1]
        recent = datetime.fromisoformat(location["en"]) - datetime.fromisoformat(last["en"])
        close = distance_m((last["lat"], last["lon"]), (location["lat"], location["lon"])) < 100
        if recent < timedelta(minutes=20) and close:
            return
    points.append({k: location[k] for k in ("lat", "lon", "en")})
    store.write_ubicaciones({"puntos": points[-1000:]})


async def deliver_now(request: Request, context) -> None:
    """Intenta dar los recados ya (al subir al carro o ponerse los AirPods). Si falla, el
    despertador lo vuelve a intentar en 10 minutos."""
    if context.store is None:
        return
    zone, _ = active_timezone(context)
    service = request.app.state.avisos
    try:
        async with asyncio.timeout(30):
            await recados.deliver(context.store, zone, service.speak, service.notify)
    except Exception as exc:
        logger.warning("recados_failed kind=%s", type(exc).__name__)


def mark_departure(store) -> None:
    """Se conectó al carro: los avisos ya no le dicen «ya va tarde»."""
    state = store.read_avisos_salida() or {}
    store.write_avisos_salida({**state, "salida_en": datetime.now(UTC).isoformat()})


async def remember_location(context) -> None:
    """Guarda la última ubicación del iPhone para calcular los avisos de salida."""
    if context.store is None or context.lat is None or context.lon is None:
        return
    location = {
        "lat": context.lat,
        "lon": context.lon,
        "en": datetime.now(UTC).isoformat(),
    }
    try:
        await run_in_threadpool(context.store.write_ubicacion, location)
        await run_in_threadpool(append_location_log, context.store, location)
    except Exception as exc:
        logger.warning("storage_failed operation=location_write kind=%s", type(exc).__name__)


async def append_email_notices(answer: str, context) -> str:
    """Agrega al briefing lo que la revisión de correo agendó y vacía la lista de avisos."""
    store = context.store
    if store is None:
        return answer
    try:
        state = await run_in_threadpool(store.read_correo_revision)
        sentence = notice_sentence((state or {}).get("avisos") or [])
        if sentence is None:
            return answer
        await run_in_threadpool(store.write_correo_revision, {**state, "avisos": []})
    except Exception as exc:
        logger.warning("storage_failed operation=email_notices kind=%s", type(exc).__name__)
        return answer
    return f"{answer} {sentence}"


async def append_health_warning(answer: str, context) -> str:
    """Si se perdió una conexión, el briefing lo dice al final."""
    if context.store is None:
        return answer
    try:
        state = await run_in_threadpool(context.store.read_salud)
    except Exception as exc:
        logger.warning("storage_failed operation=health_read kind=%s", type(exc).__name__)
        return answer
    sentence = salud.health_sentence(state)
    return f"{answer} {sentence}" if sentence else answer


async def whoop_summary(context) -> dict | None:
    """Resumen de WHOOP, o None si no está conectado o no respondió."""
    zone, _ = active_timezone(context)
    try:
        summary = await get_whoop().summary(zone, context.store)
    except WhoopNoConfigurado:
        return None
    except (WhoopError, TimeoutError, ValueError, httpx.HTTPError) as exc:
        # Un corte de red con WHOOP nunca debe tumbar el briefing.
        logger.warning("whoop_failed kind=%s", type(exc).__name__)
        await salud.record(context.store, "whoop", False, exc)
        return None
    await salud.record(context.store, "whoop", True)
    return summary


def create_app(
    *, config: AppConfig | None = None, secrets: Secrets | None = None, store: Store | None = None
) -> FastAPI:
    env = runtime_environment()
    host = (env.get("HOST") or "127.0.0.1").strip()
    expose_docs = host == "127.0.0.1"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.config = config if config is not None else load_config()
        app.state.secrets = secrets if secrets is not None else load_secrets()
        registry = ToolRegistry.discover()
        personality = (ROOT / "config/personalidad.md").read_text(encoding="utf-8")
        storage = store if store is not None else build_store(env)
        resolver = await run_in_threadpool(TimezoneResolver, storage)
        app.state.resolver = resolver
        client = None
        app.state.brain = None
        app.state.briefing = None
        app.state.captura = None
        app.state.revisor = None
        app.state.avisos = Avisos(
            {
                code: airport.alias[0]
                for code, airport in app.state.config.zonas_horarias_vuelos.items()
            }
        )
        try:
            if app.state.secrets.openai_api_key:
                client = AsyncOpenAI(
                    api_key=app.state.secrets.openai_api_key,
                    timeout=20.0,
                    max_retries=1,
                )
                app.state.brain = Brain(
                    client, app.state.config, personality, registry, store=storage
                )
                app.state.briefing = Briefing(client, app.state.config, personality)
                app.state.captura = Captura(client, app.state.config, personality)
                app.state.revisor = RevisorCorreo(client, app.state.config)
                # Tiempo extra al llegar (estacionarse, caminar, palomitas) para los avisos.
                app.state.avisos.margin = Estimador(
                    client,
                    app.state.config.modelo_rapido,
                    app.state.config.precios_modelos.get(app.state.config.modelo_rapido),
                )
            else:
                logger.warning("OPENAI_API_KEY no configurada; endpoints de OpenAI no disponibles")
            if not app.state.secrets.jarvis_token:
                logger.warning("JARVIS_TOKEN no configurado; endpoints protegidos cerrados")
            yield
        finally:
            if client is not None:
                await client.close()
            await run_in_threadpool(resolver.close)

    application = FastAPI(
        title="JARVIS · Fase 5",
        version="0.5.0",
        lifespan=lifespan,
        docs_url="/docs" if expose_docs else None,
        redoc_url="/redoc" if expose_docs else None,
        openapi_url="/openapi.json" if expose_docs else None,
    )

    async def require_token(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> None:
        expected = request.app.state.secrets.jarvis_token
        if not expected:
            raise HTTPException(503, "JARVIS_TOKEN no configurado")
        if credentials is None or not secure.compare_digest(
            credentials.credentials.encode("utf-8"), expected.encode("utf-8")
        ):
            raise HTTPException(
                401, "Token inválido o ausente", headers={"WWW-Authenticate": "Bearer"}
            )

    @application.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.post(
        "/ask",
        response_model=AskResponse,
        response_model_exclude_none=True,
        dependencies=[Depends(require_token)],
    )
    async def ask(payload: AskRequest, request: Request) -> AskResponse:
        brain = request.app.state.brain
        if brain is None:
            raise HTTPException(503, "OPENAI_API_KEY no configurada")
        try:
            async with asyncio.timeout(90):
                context = await run_in_threadpool(
                    request.app.state.resolver.resolve, payload, request.app.state.config
                )
                await remember_location(context)
                answer = await brain.ask(payload, context)
            reminder = context.acciones[-1] if context.acciones else {}
            outcome = None
            if context.resultados:
                outcome = "hecha" if all(ok for _, ok in context.resultados) else "fallo"
            return AskResponse(
                respuesta=answer,
                recordatorio_titulo=reminder.get("titulo"),
                recordatorio_alerta=reminder.get("alerta"),
                accion=outcome,
            )
        except (APITimeoutError, TimeoutError):
            raise HTTPException(504, "OpenAI tardó demasiado en responder") from None
        except RateLimitError:
            raise HTTPException(503, "OpenAI está ocupado o sin cuota disponible") from None
        except (APIStatusError, APIConnectionError, OpenAIError, BrainError) as exc:
            logger.warning("ask_failed kind=%s", type(exc).__name__)
            raise HTTPException(502, "No fue posible obtener una respuesta de OpenAI") from None

    @application.post(
        "/briefing",
        response_model=BriefingResponse,
        response_model_exclude_none=True,
        dependencies=[Depends(require_token)],
    )
    async def briefing(payload: BriefingRequest, request: Request) -> BriefingResponse:
        service = request.app.state.briefing
        if service is None:
            raise HTTPException(503, "OPENAI_API_KEY no configurada")
        try:
            async with asyncio.timeout(90):
                context = await run_in_threadpool(
                    request.app.state.resolver.resolve, payload, request.app.state.config
                )
                await remember_location(context)
                answer, whoop = await asyncio.gather(
                    service.create(payload, context), whoop_summary(context)
                )
                answer = await append_email_notices(answer, context)
                answer = await append_health_warning(answer, context)
            # El texto de WHOOP lo arma el servidor con los números exactos.
            if whoop is None or whoop["estado"] == "sin_datos":
                return BriefingResponse(respuesta=answer)
            if whoop["estado"] == "calculando":
                return BriefingResponse(
                    respuesta=f"{answer} {WHOOP_PENDIENTE}", whoop_pendiente=True
                )
            return BriefingResponse(respuesta=f"{answer} {whoop['texto']}", whoop_pendiente=False)
        except (APITimeoutError, TimeoutError):
            raise HTTPException(504, "OpenAI tardó demasiado en responder") from None
        except RateLimitError:
            raise HTTPException(503, "OpenAI está ocupado o sin cuota disponible") from None
        except (APIStatusError, APIConnectionError, OpenAIError, BriefingError) as exc:
            logger.warning("briefing_failed kind=%s", type(exc).__name__)
            raise HTTPException(502, "No fue posible generar el briefing") from None

    @application.post(
        "/captura", response_model=CapturaResponse, dependencies=[Depends(require_token)]
    )
    async def captura(payload: CapturaRequest, request: Request) -> CapturaResponse:
        service = request.app.state.captura
        if service is None:
            raise HTTPException(503, "OPENAI_API_KEY no configurada")
        try:
            async with asyncio.timeout(90):
                context = await run_in_threadpool(
                    request.app.state.resolver.resolve, payload, request.app.state.config
                )
                await remember_location(context)
                return await service.analyze(payload, context)
        except ImagenDemasiadoGrandeError:
            raise HTTPException(413, "La imagen supera el límite de 5 MB") from None
        except ImagenInvalidaError:
            raise HTTPException(
                422, "La imagen debe ser Base64 válido en formato PNG, JPEG, WebP o GIF no animado"
            ) from None
        except (APITimeoutError, TimeoutError):
            raise HTTPException(504, "OpenAI tardó demasiado en responder") from None
        except RateLimitError:
            raise HTTPException(503, "OpenAI está ocupado o sin cuota disponible") from None
        except (
            APIStatusError,
            APIConnectionError,
            OpenAIError,
            ValidationError,
            CapturaError,
        ) as exc:
            logger.warning("captura_failed kind=%s", type(exc).__name__)
            raise HTTPException(502, "No fue posible analizar la captura") from None

    @application.post("/whatsapp/mensajes", dependencies=[Depends(require_token)])
    async def whatsapp_mensajes(payload: LoteWhatsApp, request: Request) -> dict:
        """El lector de WhatsApp de la Mac manda aquí los mensajes nuevos con posibles citas."""
        service = request.app.state.revisor
        if service is None:
            raise HTTPException(503, "OPENAI_API_KEY no configurada")
        context = await run_in_threadpool(
            request.app.state.resolver.resolve, WhoopRequest(), request.app.state.config
        )
        try:
            async with asyncio.timeout(150):
                return await RevisorWhatsApp(service).revisar(payload, context)
        except CalendarioNoConfigurado:
            raise HTTPException(503, "Calendar no está conectado") from None
        except (
            CalendarioError,
            TimeoutError,
            APIStatusError,
            APIConnectionError,
            APITimeoutError,
            RateLimitError,
            OpenAIError,
            ValidationError,
            RuntimeError,
            httpx.HTTPError,
        ) as exc:
            logger.warning("whatsapp_failed kind=%s", type(exc).__name__)
            raise HTTPException(502, "No fue posible revisar WhatsApp") from None

    @application.post("/ubicacion", dependencies=[Depends(require_token)])
    async def ubicacion(payload: UbicacionRequest, request: Request) -> dict:
        """Los Atajos mandan aquí la ubicación: cada pocas horas (aprender lugares), al leer
        un aviso (para saber si ya salió) y al conectarse al carro (ya salió)."""
        coordinates = WhoopRequest(lat=payload.lat, lon=payload.lon)
        context = await run_in_threadpool(
            request.app.state.resolver.resolve, coordinates, request.app.state.config
        )
        if payload.lat is not None:
            await remember_location(context)
        if payload.motivo == "carro" and context.store is not None:
            await run_in_threadpool(mark_departure, context.store)
            # En el carro es buen momento para los recados pendientes.
            await deliver_now(request, context)
        return {"ok": True}

    @application.post("/disponibilidad", dependencies=[Depends(require_token)])
    async def disponibilidad(payload: DisponibilidadRequest, request: Request) -> dict:
        """Atajos: modo Concentración (no interrumpir) y AirPods (buen momento)."""
        context = await run_in_threadpool(
            request.app.state.resolver.resolve, WhoopRequest(), request.app.state.config
        )
        if context.store is None:
            raise HTTPException(503, "Sin almacenamiento")
        zone, _ = active_timezone(context)
        now = datetime.now(UTC).astimezone(ZoneInfo(zone))
        await run_in_threadpool(
            recados.update_availability, context.store, payload.model_dump(), now
        )
        if payload.audifonos:
            await deliver_now(request, context)
        return {"ok": True}

    @application.get("/recados", dependencies=[Depends(require_token)])
    async def recados_pendientes(request: Request) -> dict:
        """La Mac pide los recados que puede intentar decir (solo mientras él la usa)."""
        context = await run_in_threadpool(
            request.app.state.resolver.resolve, WhoopRequest(), request.app.state.config
        )
        if context.store is None:
            raise HTTPException(503, "Sin almacenamiento")
        zone, _ = active_timezone(context)
        items = await run_in_threadpool(recados.pending_for_mac, context.store, zone)
        texto = recados.speech([item["texto"] for item in items]) if items else None
        return {"recados": items, "texto": texto}

    @application.get("/mac/tareas", dependencies=[Depends(require_token)])
    async def mac_tareas(request: Request) -> dict:
        """El oído pregunta cada minuto si ya toca abrir algo en la Mac."""
        context = await run_in_threadpool(
            request.app.state.resolver.resolve, WhoopRequest(), request.app.state.config
        )
        if context.store is None:
            raise HTTPException(503, "Sin almacenamiento")
        zone, _ = active_timezone(context)
        return {"tareas": await run_in_threadpool(tareas_mac.due, context.store, zone)}

    @application.post("/mac/tareas/hecho", dependencies=[Depends(require_token)])
    async def mac_tareas_hecho(payload: TareasHechasRequest, request: Request) -> dict:
        context = await run_in_threadpool(
            request.app.state.resolver.resolve, WhoopRequest(), request.app.state.config
        )
        if context.store is None:
            raise HTTPException(503, "Sin almacenamiento")
        count = await run_in_threadpool(tareas_mac.mark_done, context.store, payload.ids)
        return {"ok": True, "tareas": count}

    @application.post("/recados/resultado", dependencies=[Depends(require_token)])
    async def recados_resultado(payload: RecadosResultadoRequest, request: Request) -> dict:
        context = await run_in_threadpool(
            request.app.state.resolver.resolve, WhoopRequest(), request.app.state.config
        )
        if context.store is None:
            raise HTTPException(503, "Sin almacenamiento")
        zone, _ = active_timezone(context)
        try:
            count = await recados.record_result(
                context.store, zone, payload.ids, payload.resultado, request.app.state.avisos.notify
            )
        except (GmailNoConfigurado, GmailError, httpx.HTTPError) as exc:
            logger.warning("recados_resultado_failed kind=%s", type(exc).__name__)
            raise HTTPException(502, "No fue posible avisar") from None
        return {"ok": True, "recados": count}

    @application.post("/tareas/avisos", dependencies=[Depends(require_token)])
    async def avisos(request: Request) -> dict:
        """El despertador la llama cada 2 minutos: avisa cuándo salir a cada evento y de
        las juntas en línea. Las preguntas de rutina y los recados siguen cada 10 minutos."""
        service = request.app.state.avisos
        context = await run_in_threadpool(
            request.app.state.resolver.resolve, WhoopRequest(), request.app.state.config
        )
        if context.store is None:
            raise HTTPException(503, "Sin almacenamiento")
        zone, _ = active_timezone(context)
        try:
            async with asyncio.timeout(60):
                result = await service.run(context.store, zone)
                if every_ten_minutes(datetime.now(ZoneInfo(zone))):
                    # Aprender lugares y hacer preguntas por iniciativa propia (según la hora).
                    result.update(await Rutina(service.speak).run(context.store, zone))
                    # Recados de WhatsApp: decirlos si es buen momento.
                    result.update(
                        await recados.deliver(context.store, zone, service.speak, service.notify)
                    )
        except (CalendarioNoConfigurado, GmailNoConfigurado):
            return {"hablados": []}
        except (CalendarioError, GmailError, TimeoutError, httpx.HTTPError) as exc:
            if isinstance(exc, CalendarioError):
                await salud.record(context.store, "calendario", False, exc)
            elif isinstance(exc, GmailError):
                await salud.record(context.store, "gmail", False, exc)
            logger.warning("avisos_failed kind=%s", type(exc).__name__)
            raise HTTPException(502, "No fue posible revisar los avisos") from None
        await salud.record(context.store, "calendario", True)
        return result

    @application.post("/tareas/revisar-correo", dependencies=[Depends(require_token)])
    async def revisar_correo(request: Request) -> dict:
        """Cloud Scheduler la llama a las 6:00, 15:00 y 21:00."""
        service = request.app.state.revisor
        if service is None:
            raise HTTPException(503, "OPENAI_API_KEY no configurada")
        context = await run_in_threadpool(
            request.app.state.resolver.resolve, WhoopRequest(), request.app.state.config
        )
        try:
            async with asyncio.timeout(150):
                result = await service.revisar(context)
        except (GmailNoConfigurado, CalendarioNoConfigurado):
            raise HTTPException(503, "Gmail o Calendar no están conectados") from None
        except GmailError as exc:
            await salud.record(context.store, "gmail", False, exc)
            logger.warning("revision_correo_failed kind=%s", type(exc).__name__)
            raise HTTPException(502, "No fue posible revisar el correo") from None
        except CalendarioError as exc:
            await salud.record(context.store, "calendario", False, exc)
            logger.warning("revision_correo_failed kind=%s", type(exc).__name__)
            raise HTTPException(502, "No fue posible revisar el correo") from None
        except (
            TimeoutError,
            httpx.HTTPError,
            APIStatusError,
            APIConnectionError,
            APITimeoutError,
            RateLimitError,
            OpenAIError,
            ValidationError,
            RuntimeError,
        ) as exc:
            logger.warning("revision_correo_failed kind=%s", type(exc).__name__)
            raise HTTPException(502, "No fue posible revisar el correo") from None
        # Calendar no se marca aquí: si no hubo qué agendar, no se usó. Lo prueban los avisos.
        await salud.record(context.store, "gmail", True)
        return result

    @application.get("/estado", dependencies=[Depends(require_token)])
    async def estado(request: Request) -> dict:
        """Último resultado de cada conexión (WHOOP, Gmail, Calendar)."""
        store = request.app.state.resolver.store
        state = await run_in_threadpool(store.read_salud) if store is not None else None
        return {"conexiones": state or {}, "aviso": salud.health_sentence(state)}

    @application.post("/whoop", response_model=WhoopResponse, dependencies=[Depends(require_token)])
    async def whoop(payload: WhoopRequest, request: Request) -> WhoopResponse:
        """El Atajo del briefing lo llama cada 30 s mientras WHOOP calcula la noche."""
        context = await run_in_threadpool(
            request.app.state.resolver.resolve, payload, request.app.state.config
        )
        try:
            async with asyncio.timeout(20):
                summary = await whoop_summary(context)
        except TimeoutError:
            summary = None
        if summary is None:
            return WhoopResponse(listo=False, respuesta="No pude consultar WHOOP.")
        if summary["estado"] == "calculando":
            return WhoopResponse(listo=False, respuesta=summary["texto"])
        return WhoopResponse(listo=True, respuesta=summary["texto"])

    return application


app = create_app()
