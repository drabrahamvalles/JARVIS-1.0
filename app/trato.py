"""Cómo JARVIS se dirige al Dr. Valles: variado y natural, como lo haría una persona.

Él pidió (29/11/2026) que no siempre use la misma palabra: a veces «doctor», a veces
«Dr. Valles», a veces «señor». Esto aplica a las frases que arma el servidor (avisos,
recados, la hora, el briefing); las del modelo siguen la personalidad.
"""

import random

FORMAS = ("doctor", "Dr. Valles", "señor")
# Las pruebas lo fijan para comparar textos exactos.
FIJO: str | None = None


def forma() -> str:
    return FIJO or random.choice(FORMAS)


def inicio() -> str:
    """Para empezar una oración: «Doctor, …», «Señor, …», «Dr. Valles, …»."""
    word = forma()
    return word[:1].upper() + word[1:]
