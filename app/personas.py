"""Familia del Dr. Valles: cómo tiene guardado a cada familiar en sus contactos.

Sirve para que los recados de WhatsApp digan «su mamá» en lugar del nombre. JARVIS lo
aprende preguntándole («¿cómo tiene guardada a su mamá en sus contactos?») y lo guarda
con la herramienta nombrar_familiar. Vive en usuarios/{id}/estado/personas.

Solo se guardan nombres de contactos que él tiene guardados; nunca números ni pacientes.
"""

from typing import Any

from app.expediente import normalized
from app.storage import Store

# relación → cómo se dice en un recado.
RELACIONES = {
    "mamá": "su mamá",
    "papá": "su papá",
    "hermana": "su hermana",
    "novia": "su novia",
}
# Cómo se pregunta cada una (una sola vez).
PREGUNTAS = {
    "mamá": "Doctor, para avisarle bien de WhatsApp: ¿cómo tiene guardada a su mamá en sus "
    "contactos?",
    "papá": "Doctor, ¿y a su papá, cómo lo tiene guardado en sus contactos?",
    "hermana": "Doctor, ¿cómo tiene guardadas a sus hermanas en sus contactos?",
    "novia": "Doctor, ¿cómo tiene guardada a su novia en sus contactos?",
}
MAX_NOMBRES = 6


def read(store: Store) -> dict[str, list[str]]:
    data = store.read_estado("personas") or {}
    family = data.get("familia") or {}
    return {
        relation: [str(name) for name in family.get(relation) or []][:MAX_NOMBRES]
        for relation in RELACIONES
        if family.get(relation)
    }


def save(store: Store, relation: str, names: list[str]) -> list[str]:
    if relation not in RELACIONES:
        raise ValueError("Relación desconocida")
    clean = []
    for name in names:
        text = " ".join(str(name).split())[:80]
        if text and normalized(text) not in {normalized(n) for n in clean}:
            clean.append(text)
    family = read(store)
    if clean:
        family[relation] = clean[:MAX_NOMBRES]
    else:
        family.pop(relation, None)
    store.write_estado("personas", {"familia": family})
    return clean


def label(family: dict[str, list[str]], contact: str | None) -> str | None:
    """Cómo nombrar a un contacto guardado en un recado: «su mamá» o su nombre.

    None si no es un contacto guardado (número sin guardar): ese nunca se nombra.
    """
    if not contact or not contact.strip():
        return None
    key = normalized(contact)
    for relation, names in family.items():
        if any(normalized(name) == key for name in names):
            return RELACIONES[relation]
    return " ".join(contact.split())[:60]


def missing(family: dict[str, list[str]]) -> list[str]:
    return [relation for relation in RELACIONES if relation not in family]


def for_instructions(family: dict[str, Any]) -> str | None:
    lines = [
        f"- {relation}: {', '.join(names)} (así está en sus contactos)"
        for relation, names in family.items()
    ]
    return "\n".join(lines) or None
