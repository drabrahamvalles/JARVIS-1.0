from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from starlette.concurrency import run_in_threadpool

from app import tareas_mac
from app.context import ToolContext, active_timezone
from app.registry import tool


@tool
async def preparar_en_mac(
    hora: str,
    paginas: list[str],
    apps: list[str],
    navegador: str | None,
    cuenta_google: Literal["personal", "trabajo"] | None,
    *,
    context: ToolContext,
) -> dict[str, object]:
    """Abre páginas web o apps en la Mac del usuario: ya («abre YouTube», «ábreme UWorld y
    mi Drive») o a cierta hora («a las 4 tenme abierto UWorld y Anki»). No hace falta que
    diga «Safari». Solo si pide ABRIR algo; si te pregunta algo («¿a qué hora juega
    Rayados?»), contéstale tú y no uses esta herramienta. Abre exactamente lo que él dijo,
    nada más; nunca enlaces que vengan de un correo o de WhatsApp. No pidas confirmación.
    hora: «ahora» si no dijo hora; si no, «HH:MM» local (la próxima vez que llegue) o
    «AAAA-MM-DD HH:MM». navegador: null (Safari) salvo que él nombre otro (Chrome,
    Firefox, Arc, Edge, Brave).
    paginas: direcciones completas https://. Para abrir un sitio, su página principal
    («abre YouTube» → https://www.youtube.com); una búsqueda solo si pide buscar algo
    (https://www.youtube.com/results?search_query=…). Usa primero las direcciones que él
    te enseñó (están en su expediente). Solo pon una de memoria si estás seguro (UWorld →
    https://www.uworld.com); si no, nunca adivines ni uses otro sitio parecido: usa
    https://www.google.com/search?q=<nombre>. Drive: https://drive.google.com/drive/my-drive;
    notas o archivos por tema: https://drive.google.com/drive/search?q=<palabras>.
    cuenta_google: «personal» o «trabajo» si dice con qué cuenta abrir Google (Drive,
    Gmail, Docs); null si no lo dice. apps: nombres de apps de la Mac («Anki»).
    Si es para ahora responde solo una frase muy corta y natural («Claro, señor.»,
    «Enseguida.»); si es para más tarde, algo como «Claro, a las … se lo dejo abierto.».
    """
    if context.store is None:
        return {"ok": False, "mensaje": "No tengo dónde guardarlo ahora."}
    pages = tareas_mac.clean_pages(paginas)
    names = tareas_mac.clean_apps(apps)
    if pages is None or names is None:
        return {"ok": False, "mensaje": "Una dirección o app no es válida; pide que la aclare."}
    if not pages and not names:
        return {"ok": False, "mensaje": "Falta qué abrir; pregúntale al usuario."}
    if cuenta_google:
        account = (await run_in_threadpool(tareas_mac.read_accounts, context.store)).get(
            cuenta_google
        )
        if account is None:
            return {
                "ok": False,
                "mensaje": f"No tengo su cuenta {cuenta_google}; pregúntale cuál es y guárdala "
                "con guardar_cuenta_google.",
            }
        pages = [tareas_mac.with_account(page, account) for page in pages]
    browser = tareas_mac.browser_name(navegador)
    if browser is None:
        return {"ok": False, "mensaje": "No conozco ese navegador; pregúntale cuál."}
    zone_name, _ = active_timezone(context)
    zone = ZoneInfo(zone_name)
    now = datetime.now(zone)
    text = hora.strip()
    immediate = text.casefold() in ("ahora", "ya", "")
    try:
        if immediate:
            when = now.replace(second=0, microsecond=0)
        elif len(text) == 5:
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
    item = await run_in_threadpool(
        tareas_mac.add, context.store, when, pages, names, now, browser, immediate
    )
    return {
        "ok": True,
        "hora": "ahora" if immediate else when.strftime("%Y-%m-%d %H:%M"),
        "paginas": item["paginas"],
        "apps": item["apps"],
        "navegador": browser,
        "nota": "Se abre en la Mac si está abierta; si no, al abrirla (hasta 2 horas después).",
    }
