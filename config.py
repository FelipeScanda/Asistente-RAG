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
# Tamaño de contexto (tokens) que piden TODOS los clientes de Ollama. Debe ser
# el mismo para el chat y LangExtract: si difiere, Ollama recarga el modelo en
# cada cambio (medido: LangExtract pasaba de 1,8 s a 9 s por llamada).
OLLAMA_NUM_CTX = int(_get_float("OLLAMA_NUM_CTX", 16384))

# Modelo que conversa y elige herramientas.
LLM_MODEL = os.getenv("GENOMIA_LLM_MODEL", "qwen3:8b")
# Modelo que usa LangExtract para extraer rs_id, gen y cromosoma.
EXTRACTION_MODEL = os.getenv("GENOMIA_EXTRACTION_MODEL", LLM_MODEL)

REASONING_LEVELS = ("low", "medium", "high")


def _get_reasoning(name, default):
    """Razonamiento del modelo de chat: false, true o un nivel (low/medium/high).

    qwen3 permite apagarlo (false, lo evaluado en v3). Los modelos gpt-oss no
    lo apagan del todo y aceptan solo niveles; "low" es el más rápido.
    """

    value = (os.getenv(name) or default).strip().lower()
    if value in ("false", "0", "no"):
        return False
    if value in ("true", "1", "yes", "si", "sí"):
        return True
    if value in REASONING_LEVELS:
        return value
    raise ValueError(
        f"{name} debe ser false, true, low, medium o high; se recibió {value!r}."
    )


# Razonamiento del modelo de chat (LangExtract siempre lo pide desactivado).
LLM_REASONING = _get_reasoning("GENOMIA_LLM_REASONING", "false")

# PostgreSQL: cadena libpq o URL, por ejemplo
#   "dbname=genomia host=/tmp"                      (local)
#   "dbname=genomia host=/ruta/al/socket port=5433" (clúster)
DATABASE_URL = os.getenv("GENOMIA_DATABASE_URL", "dbname=genomia host=/tmp")
DB_CONNECT_TIMEOUT = int(_get_float("GENOMIA_DB_CONNECT_TIMEOUT", 10))
# Tiempo máximo de cada consulta SQL (statement_timeout de PostgreSQL, en
# milisegundos). Sin él, una consulta pesada podía quedar corriendo en la base
# oficial sin límite (el libro Learning LangChain, cap. 3, lo recomienda junto
# con las credenciales de solo lectura). En las corridas de 2026-12-18/19 la
# herramienta de base más lenta tardó < 5 s incluyendo LangExtract.
DB_STATEMENT_TIMEOUT_MS = int(_get_float("GENOMIA_DB_STATEMENT_TIMEOUT_MS", 30000))


def _get_int(name, default):
    """Lee una variable entera positiva."""

    return int(_get_float(name, default))


# Agente: límites por pregunta del usuario.
MAX_TOOL_CALLS = _get_int("GENOMIA_MAX_TOOL_CALLS", 3)
MAX_TOOL_ROUNDS = _get_int("GENOMIA_MAX_TOOL_ROUNDS", 2)
# Máximo de tokens por respuesta del LLM (num_predict de Ollama). Sin límite,
# una respuesta en bucle seguía hasta agotar el tiempo: en
# pdev-concepto-v100s-2026-12-17 (DEV-K-004) una sola llamada generó 46.094
# tokens en 22 min, y OLLAMA_TIMEOUT no la corta porque llegan tokens sin
# pausa. En 3.848 llamadas de corridas anteriores el máximo fue 1.618 tokens.
MAX_ANSWER_TOKENS = _get_int("GENOMIA_MAX_ANSWER_TOKENS", 2048)
# Comprobación de herramientas: si el modelo responde sin consultar ninguna
# herramienta, se le pregunta una vez si el mensaje necesitaba una (evita
# respuestas de memoria). "0" la desactiva, para comparar.
TOOL_CHECK = os.getenv("GENOMIA_TOOL_CHECK", "1").strip().lower() not in ("0", "false", "no")
# Guardia de entrada (input_guard.py): datos de participantes, pedidos de
# instrucciones y "mis genes" se responden con una respuesta fija, sin LLM.
# "0" la desactiva, para comparar.
INPUT_GUARD = os.getenv("GENOMIA_INPUT_GUARD", "1").strip().lower() not in ("0", "false", "no")
# Clasificación de relevancia de los artículos de PubMed con el LLM
# (rag.grade_pubmed_sources). Desactivada por omisión: medida solo sin
# conexión (2026-12-20, 47 artículos etiquetados a mano) y suma ~1,5 s por
# artículo en el Mac. "1" la activa, para medirla en preguntas-dev.
PUBMED_GRADING = os.getenv("GENOMIA_PUBMED_GRADING", "0").strip().lower() in ("1", "true", "si", "yes")

# Control de contexto: caracteres por evidencia y total de evidencias nuevas
# que se entregan al LLM en una misma pregunta.
MAX_EVIDENCE_CHARS = _get_int("GENOMIA_MAX_EVIDENCE_CHARS", 2000)
MAX_TURN_EVIDENCE_CHARS = _get_int("GENOMIA_MAX_TURN_EVIDENCE_CHARS", 8000)

# Recorte del historial (history.py): antes de cada turno, si el historial
# estimado no deja espacio en OLLAMA_NUM_CTX para un turno completo, se quitan
# primero las herramientas de los turnos más antiguos y luego turnos enteros.
# "0" lo desactiva, para comparar.
HISTORY_TRIM = os.getenv("GENOMIA_HISTORY_TRIM", "1").strip().lower() not in ("0", "false", "no")
# Caracteres por token para estimar el historial (medido: mediana 2,96,
# mínimo 2,68; ver history.py). Más bajo = estimación más conservadora.
CHARS_PER_TOKEN = _get_float("GENOMIA_CHARS_PER_TOKEN", 2.6)
# Tokens máximos del historial. Sin definir se calcula desde OLLAMA_NUM_CTX
# (history.history_budget): con 16.384 son ~4.400 tokens.
HISTORY_MAX_TOKENS = _get_float("GENOMIA_HISTORY_MAX_TOKENS", None)

# Registro de turnos para evaluación (ASTRID). Vacío desactiva el registro.
TURN_LOG_PATH = os.getenv("GENOMIA_TURN_LOG_PATH", "logs/turns.jsonl")

# Glosario oficial de Sequence Ontology (generado con scripts/build_so_glossary.py).
SO_GLOSSARY_PATH = os.getenv(
    "GENOMIA_SO_GLOSSARY_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "seeds", "so_variant_terms.json"),
)
# Traducciones al español de las definiciones más usadas (hechas a mano).
SO_TRANSLATIONS_PATH = os.getenv(
    "GENOMIA_SO_TRANSLATIONS_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "seeds", "so_definitions_es.json"),
)

# Glosario de conceptos (scripts/build_concept_glossary.py) y su búsqueda
# (concept_search.py; la usa la herramienta definir_concepto).
_ROOT = os.path.dirname(os.path.abspath(__file__))
CONCEPT_GLOSSARY_PATH = os.getenv(
    "GENOMIA_CONCEPT_GLOSSARY_PATH", os.path.join(_ROOT, "seeds", "concept_glossary.json"),
)
# Modelo de Ollama para los embeddings de la búsqueda vectorial de conceptos.
# embeddinggemma (multilingüe) fue el mejor en la etapa 3 (README.md).
EMBEDDING_MODEL = os.getenv("GENOMIA_EMBEDDING_MODEL", "embeddinggemma")
# Vectores del glosario ya calculados (no versionados; se recalculan si
# cambian el glosario o el modelo).
CONCEPT_VECTORS_DIR = os.getenv(
    "GENOMIA_CONCEPT_VECTORS_DIR", os.path.join(_ROOT, "data", "concept_vectors"),
)
# Similitud coseno mínima para aceptar un concepto por búsqueda vectorial, y
# distancia mínima entre el primer y el segundo concepto para no considerarlo
# ambiguo. Dependen del modelo: sin definirlas se usan los valores calibrados
# del modelo (concept_search.CALIBRATED, etapa 3).
CONCEPT_THRESHOLD = _get_float("GENOMIA_CONCEPT_THRESHOLD", None)
CONCEPT_MARGIN = _get_float("GENOMIA_CONCEPT_MARGIN", None)

# API (api.py). La clave es obligatoria: sin GENOMIA_API_KEY la API no inicia.
API_KEY = os.getenv("GENOMIA_API_KEY", "")
# Por omisión solo escucha en la propia máquina.
API_HOST = os.getenv("GENOMIA_API_HOST", "127.0.0.1")
API_PORT = _get_int("GENOMIA_API_PORT", 8000)
# Preguntas que se procesan a la vez. Debe coincidir con OLLAMA_NUM_PARALLEL
# del servidor de Ollama (1 por omisión en Ollama 0.34.4, medido 2026-12-15).
API_MAX_CONCURRENT = _get_int("GENOMIA_MAX_CONCURRENT", 1)
# Preguntas que pueden esperar turno; si la cola está llena se responde 503.
API_MAX_QUEUE = _get_int("GENOMIA_MAX_QUEUE", 8)
# Conversaciones en memoria: caducan tras este tiempo sin uso.
API_SESSION_TTL_MINUTES = _get_float("GENOMIA_SESSION_TTL_MINUTES", 30)
API_MAX_SESSIONS = _get_int("GENOMIA_MAX_SESSIONS", 100)
API_MAX_QUESTION_CHARS = _get_int("GENOMIA_MAX_QUESTION_CHARS", 2000)
# Preguntas por minuto de cada usuario (cabecera X-GenomIA-User) o, si la
# plataforma no la envía, de cada conversación; 0 lo desactiva. Una persona
# escribe a lo más unas pocas preguntas por minuto (cada respuesta tarda ~8 s
# en la V100S): el límite frena scripts y bucles, no a quien conversa.
API_RATE_PER_MINUTE = _get_int("GENOMIA_RATE_PER_MINUTE", 10)
