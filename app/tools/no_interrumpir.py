from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from starlette.concurrency import run_in_threadpool

from app import recados
from app.context import ToolContext, active_timezone
from app.registry import tool

MAXIMO = timedelta(hours=12)


@tool
async def no_interrumpir(hasta: str | None, *, context: ToolContext) -> dict[str, object]:
    """Cuando el usuario pida que no lo interrumpas («no me interrumpas hasta las 10»,
    «estoy con amigos, no me hables en dos horas»): JARVIS no le da recados en voz alta
    hasta esa hora (si es urgente, solo le manda una notificación en silencio).
    hasta: hora local «HH:MM» (la próxima vez que llegue esa hora); null para volver a
    avisar normal («ya puedes avisarme»). Máximo 12 horas.
    """
    if context.store is None:
        return {"ok": False, "mensaje": "No tengo dónde guardarlo ahora."}
    zone_name, _ = active_timezone(context)
    zone = ZoneInfo(zone_name)
    now = datetime.now(zone)
    until = None
    if hasta and hasta.strip():
        try:
            clock = datetime.strptime(hasta.strip(), "%H:%M")
        except ValueError:
            return {"ok": False, "mensaje": "No entendí la hora; pide que la aclare."}
        until = now.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)
        if until <= now:
            until += timedelta(days=1)
        if until - now > MAXIMO:
            return {"ok": False, "mensaje": "Solo puedo guardar silencio hasta 12 horas."}
    await run_in_threadpool(
        recados.update_availability,
        context.store,
        {"no_interrumpir_hasta": until.isoformat(timespec="minutes") if until else None},
        now,
    )
    return {"ok": True, "hasta": until.strftime("%H:%M") if until else None}
