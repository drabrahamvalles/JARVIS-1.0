from app.calendario import CalendarioError, CalendarioNoConfigurado, get_calendar
from app.context import ToolContext, active_timezone
from app.registry import tool

MAX_BORRADOS = 10


@tool
async def borrar_evento(evento_ids: list[str], *, context: ToolContext) -> dict[str, object]:
    """Borra uno o varios eventos del calendario en cuanto el usuario lo pida, SIN pedir
    confirmación (él así lo decidió). Usa los id que devolvió consultar_agenda; si pide
    borrar varios («bórralos», «borra todo»), pásalos todos en una sola llamada. Si no
    queda claro cuál quiere borrar, pregúntale cuál antes de llamarla. Responde breve
    diciendo qué borraste. Google Calendar los deja 30 días en su Papelera.
    """
    ids = list(dict.fromkeys(value.strip() for value in evento_ids if value.strip()))
    if not ids:
        return {"ok": False, "mensaje": "No indicaste qué evento borrar."}
    if len(ids) > MAX_BORRADOS:
        return {"ok": False, "mensaje": f"Puedo borrar hasta {MAX_BORRADOS} eventos a la vez."}
    zone, _ = active_timezone(context)
    calendar = get_calendar()
    events = []
    # Primero se comprueban todos: si uno no existe o no es válido, no se borra ninguno.
    for evento_id in ids:
        try:
            event = await calendar.get_event(evento_id, zone)
        except ValueError:
            return {"ok": False, "mensaje": "Un identificador de evento no es válido."}
        except CalendarioNoConfigurado:
            return {"ok": False, "mensaje": "El calendario todavía no está conectado a JARVIS."}
        except CalendarioError:
            return {"ok": False, "mensaje": "Google Calendar no respondió; no borré nada."}
        if event is None:
            return {
                "ok": False,
                "mensaje": "No encontré uno de los eventos; puede que ya no exista.",
            }
        events.append(event)
    deleted, missing = [], []
    for event in events:
        try:
            ok = await calendar.delete_event(event.id)
        except (CalendarioNoConfigurado, CalendarioError, ValueError):
            break
        (deleted if ok else missing).append({"titulo": event.titulo, "inicio": event.inicio})
    if not deleted and not missing:
        return {"ok": False, "mensaje": "Google Calendar no respondió; no borré nada."}
    result: dict[str, object] = {"ok": bool(deleted), "borrados": deleted}
    if missing:
        result["ya_no_existian"] = missing
    left = len(events) - len(deleted) - len(missing)
    if left:
        result["mensaje"] = f"Google Calendar dejó de responder; faltaron {left}."
    return result
