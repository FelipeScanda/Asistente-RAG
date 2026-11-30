"""Registro de turnos en JSONL para evaluar el asistente (ASTRID).

Cada línea es un turno completo: consulta, herramientas llamadas, evidencias
entregadas al LLM, respuesta y citas. Con ``session_id`` y ``turn_index`` se
puede reconstruir la conversación, necesario para medir context relevance,
conversational faithfulness y rejection precision.

El archivo puede contener consultas de usuarios: no se versiona (``logs`` está
en .gitignore). Un fallo al escribir no interrumpe la conversación.
"""

import json
import logging
from pathlib import Path


logger = logging.getLogger("genomia.turn_log")


def append_turn(record, path):
    """Agrega un turno al archivo JSONL. Si ``path`` está vacío, no hace nada."""

    if not path:
        return

    try:
        log_path = Path(path)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as log_file:
            log_file.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except OSError:
        logger.exception("No se pudo escribir el registro de turnos en %s", path)


def read_turns(path):
    """Lee todos los turnos registrados (útil para la evaluación)."""

    with Path(path).open(encoding="utf-8") as log_file:
        return [json.loads(line) for line in log_file if line.strip()]
