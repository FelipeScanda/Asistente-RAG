"""Configuración central del asistente GenomIA.

Todos los valores se leen desde variables de entorno para no dejar datos de
conexión en el código. Los valores por omisión corresponden al entorno local
de desarrollo; en el clúster se definen con ``export`` (ver ``.env.example``).
"""

import os


def _get_float(name, default):
    """Lee una variable numérica y falla con un mensaje claro si es inválida."""

    value = os.getenv(name)
    if value is None or not value.strip():
        return default

    try:
        number = float(value)
    except ValueError as error:
        raise ValueError(f"{name} debe ser numérico, se recibió {value!r}.") from error

    if number <= 0:
        raise ValueError(f"{name} debe ser mayor que 0, se recibió {value!r}.")

    return number


# Ollama
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_TIMEOUT = _get_float("OLLAMA_TIMEOUT", 120.0)

# Modelo que conversa y elige herramientas.
LLM_MODEL = os.getenv("GENOMIA_LLM_MODEL", "qwen3:8b")
# Modelo que usa LangExtract para extraer rs_id, gen y cromosoma.
EXTRACTION_MODEL = os.getenv("GENOMIA_EXTRACTION_MODEL", LLM_MODEL)

# PostgreSQL: cadena libpq o URL, por ejemplo
#   "dbname=genomia host=/tmp"                      (local)
#   "dbname=genomia host=/ruta/al/socket port=5433" (clúster)
DATABASE_URL = os.getenv("GENOMIA_DATABASE_URL", "dbname=genomia host=/tmp")
DB_CONNECT_TIMEOUT = int(_get_float("GENOMIA_DB_CONNECT_TIMEOUT", 10))
