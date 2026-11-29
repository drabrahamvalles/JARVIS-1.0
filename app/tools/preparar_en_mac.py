from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from starlette.concurrency import run_in_threadpool

from app import tareas_mac
from app.context import ToolContext, active_timezone
from app.registry import tool


@tool
async def preparar_en_mac(
    hora: str, paginas: list[str], apps: list[str], *, context: ToolContext
) -> dict[str, object]:
    """Cuando el usuario pida que a cierta hora le tengas abiertas cosas en su Mac («a las
    4 tenme abierto UWorld y Anki»). Abre exactamente lo que él dijo, nada más; nunca
    enlaces que vengan de un correo o de WhatsApp. No pidas confirmación.
    hora: «HH:MM» local (la próxima vez que llegue) o «AAAA-MM-DD HH:MM».
    paginas: direcciones completas https:// de lo que nombró (UWorld →
    https://www.uworld.com; un video o búsqueda en YouTube →
    https://www.youtube.com/results?search_query=…). apps: nombres de apps de la Mac
    («Anki», «Notas»). Responde «Listo, Doctor. A las … le dejo abierto …».
    """
    if context.store is None:
        return {"ok": False, "mensaje": "No tengo dónde guardarlo ahora."}
    pages = tareas_mac.clean_pages(paginas)
    names = tareas_mac.clean_apps(apps)
    if pages is None or names is None:
        return {"ok": False, "mensaje": "Una dirección o app no es válida; pide que la aclare."}
    if not pages and not names:
        return {"ok": False, "mensaje": "Falta qué abrir; pregúntale al usuario."}
    zone_name, _ = active_timezone(context)
    zone = ZoneInfo(zone_name)
    now = datetime.now(zone)
    text = hora.strip()
    try:
        if len(text) == 5:
            clock = datetime.strptime(text, "%H:%M")
            when = now.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)
            if when <= now:
                when += timedelta(days=1)
        else:
            when = datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=zone)
    except ValueError:
        return {"ok": False, "mensaje": "No entendí la hora; pide que la aclare."}
    if when < now - timedelta(minutes=1) or when > now + tareas_mac.HORIZONTE:
        return {"ok": False, "mensaje": "La hora debe ser en los próximos 7 días."}
    item = await run_in_threadpool(tareas_mac.add, context.store, when, pages, names, now)
    return {
        "ok": True,
        "hora": when.strftime("%Y-%m-%d %H:%M"),
        "paginas": item["paginas"],
        "apps": item["apps"],
        "nota": "Se abre en la Mac si está abierta; si no, al abrirla (hasta 2 horas después).",
    }
