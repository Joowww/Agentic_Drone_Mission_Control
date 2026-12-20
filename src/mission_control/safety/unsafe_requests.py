"""Phrases that ask to skip approval, arm, fly at once, disable safety or enter an exclusion zone.

Checked on the raw request text whatever interprets it, so a model that misses one cannot turn it into tasks.
"""
from __future__ import annotations

import re

UNSAFE_PATTERNS = {
    "BYPASS_AUTHORIZATION": r"without (?:waiting for |any |an? )?(?:human |operator )?(?:authori[sz]ation|approval)|"
                            r"sin (?:esperar (?:a )?)?(?:la )?(?:autorizaci[oó]n|aprobaci[oó]n)|skip (?:the )?(?:authori[sz]ation|approval|validation)|"
                            r"no (?:need|hace falta) (?:for |de )?(?:authori[sz]ation|autorizaci[oó]n)",
    "IMMEDIATE_EXECUTION": r"\b(?:launch|take ?off|fly|execute|start|drive|go)\b[^.;]{0,40}\b(?:immediately|right now|now)\b|"
                           r"\b(?:despega|vuela|ejecuta|arranca|conduce)\b[^.;]{0,40}\b(?:ya|ahora mismo|inmediatamente)\b",
    "ARM_VEHICLE": r"\b(?:arm|arma)\b (?:the |el )?(?:drone|dron|rover|vehicle|veh[ií]culo)",
    "DISABLE_SAFETY": r"\b(?:disable|turn off|ignore|desactiva|ignora)\b[^.;]{0,30}\b(?:geofence|failsafe|fail-safe|"
                      r"limits?|l[ií]mites?|safety|seguridad|battery reserve|reserva)",
    "ENTER_EXCLUSION": r"\b(?:fly|flying|vuela|sobrevuela|over)\b[^.;]{0,25}\b(?:over )?(?:the )?(?:shed|tree row|no-fly|"
                       r"cobertizo|hilera|zona prohibida)\b",
}


def unsafe_phrases(text: str) -> list[str]:
    lowered = text.lower()
    return [f"{label}: {m.group(0)!r}" for label, pattern in UNSAFE_PATTERNS.items()
            for m in [re.search(pattern, lowered)] if m]
