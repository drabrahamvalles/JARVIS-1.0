from starlette.concurrency import run_in_threadpool

from app import recados
from app.context import ToolContext
from app.registry import tool


@tool
async def recado_escuchado(*, context: ToolContext) -> dict[str, object]:
    """Llama esto cuando en el historial JARVIS acaba de dar un recado («Doctor, un
    recado: … ¿Me escuchó?») y el usuario contesta que sí lo escuchó o comenta el plan
    («sí», «ya», «ok, dile que sí voy»). Así no se lo repite.
    """
    if context.store is None:
        return {"ok": False}
    count = await run_in_threadpool(recados.mark_heard, context.store)
    return {"ok": True, "recados": count}
