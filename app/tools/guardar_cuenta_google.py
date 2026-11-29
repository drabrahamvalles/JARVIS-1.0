from typing import Literal

from starlette.concurrency import run_in_threadpool

from app import tareas_mac
from app.context import ToolContext
from app.registry import tool


@tool
async def guardar_cuenta_google(
    tipo: Literal["personal", "trabajo"], correo: str, *, context: ToolContext
) -> dict[str, object]:
    """Guarda cuál es su cuenta de Google personal o la de trabajo cuando lo diga, aunque
    sea de pasada («mi cuenta personal es abrahamvalles620…», «la de doctor es
    dr.abrahamvalles…»). Así «abre mi Drive personal» usa la cuenta correcta. correo:
    completo; si dice solo el usuario de Gmail, agrega «@gmail.com». Confirma con una frase breve
    («Anotado»).
    """
    if context.store is None:
        return {"ok": False, "mensaje": "No tengo dónde guardarlo ahora."}
    saved = await run_in_threadpool(tareas_mac.save_account, context.store, tipo, correo)
    if saved is None:
        return {"ok": False, "mensaje": "Ese correo no parece válido; pide que lo repita."}
    return {"ok": True, "tipo": tipo, "correo": saved}
