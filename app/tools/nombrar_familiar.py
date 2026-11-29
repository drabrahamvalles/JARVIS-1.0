from typing import Literal

from starlette.concurrency import run_in_threadpool

from app import personas
from app.context import ToolContext
from app.registry import tool


@tool
async def nombrar_familiar(
    relacion: Literal["mamá", "papá", "hermana", "novia"],
    nombres: list[str],
    *,
    context: ToolContext,
) -> dict[str, object]:
    """Guarda cómo tiene el usuario a un familiar en sus contactos, cuando lo diga
    («a mi mamá la tengo como Mamá Laura», «mis hermanas son Ana y Sofía»), para que los
    recados de WhatsApp digan «su mamá». relacion: mamá, papá, hermana (todas las hermanas
    juntas) o novia. nombres: tal como aparecen en sus contactos; lista vacía para borrar.
    """
    if context.store is None:
        return {"ok": False, "mensaje": "No tengo dónde guardarlo ahora."}
    saved = await run_in_threadpool(personas.save, context.store, relacion, nombres)
    return {"ok": True, "relacion": relacion, "nombres": saved}
