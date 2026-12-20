"""Recorte del historial de una conversación para que quepa en el contexto.

Problema (medido 2026-12-19): ``Session.messages`` crecía sin límite, con
todos los resultados de herramientas de cada turno. En ``pv3-base`` una
conversación llegó a 11.739 tokens en su tercer turno, con
``OLLAMA_NUM_CTX`` = 16.384; con 5 o 6 turnos se pasaría del contexto y qué
descarta Ollama entonces queda fuera de nuestro control.

Solución (técnicas del cap. 4 de *Learning LangChain*: recortar y filtrar
mensajes). Antes de cada turno se estima el tamaño del historial y, si no
deja espacio para un turno completo, se recorta en dos pasos, siempre por
turnos completos (nunca se separa una llamada a herramienta de su resultado):

1. **Quitar las herramientas de los turnos más antiguos**: se conservan la
   pregunta y la respuesta final, y se quitan el mensaje con ``tool_calls`` y
   los ``ToolMessage``. La conversación sigue teniendo sentido ("y en el
   sur?") con mucho menos texto.
2. **Quitar turnos completos**, del más antiguo al más reciente, si aún no
   alcanza.

Los tokens se **estiman** por caracteres (no hay tokenizador de qwen3 sin
dependencias nuevas). Calibración con las corridas guardadas (2026-12-19):

- Historial (preguntas, resultados de herramientas y respuestas): 2,96
  caracteres por token de mediana, mínimo 2,68 (147 turnos de seguimiento).
  Se usa 2,6 (``GENOMIA_CHARS_PER_TOKEN``) para no subestimar.
- Prompt del sistema + esquemas de herramientas: 21.246 caracteres = 5.476–
  5.504 tokens (3,88 por token); se usa 3,5 (``PROMPT_CHARS_PER_TOKEN``).
- Crecimiento del prompt dentro de un turno: máximo 3.547 tokens (C-014),
  cubierto por 1,25 × ``GENOMIA_MAX_TURN_EVIDENCE_CHARS`` / 2,6 = 3.846.
"""

import json
import math

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage


# Caracteres por token del prompt del sistema y los esquemas de herramientas
# (texto fijo; medido 3,88, ver arriba).
PROMPT_CHARS_PER_TOKEN = 3.5
# Caracteres que se suman por mensaje: rol, separadores de la plantilla de
# Ollama e id de la llamada a herramienta.
MESSAGE_OVERHEAD_CHARS = 60
# Los resultados de herramientas de un turno llevan, además de las
# evidencias (limitadas por MAX_TURN_EVIDENCE_CHARS), encabezados, filtros y
# notas: se reserva un 25 % más.
TURN_TEXT_FACTOR = 1.25


def estimate_tokens(chars, chars_per_token):
    """Tokens estimados para ``chars`` caracteres (redondeo hacia arriba)."""

    return math.ceil(chars / chars_per_token) if chars > 0 else 0


def message_chars(message):
    """Caracteres que aporta un mensaje al prompt (contenido y llamadas)."""

    content = message.content if isinstance(message.content, str) else json.dumps(
        message.content, ensure_ascii=False,
    )
    chars = len(content) + MESSAGE_OVERHEAD_CHARS
    tool_calls = getattr(message, "tool_calls", None)
    if tool_calls:
        chars += len(json.dumps(
            [{"name": call["name"], "args": call["args"]} for call in tool_calls],
            ensure_ascii=False,
        ))
    return chars


def count_tokens(messages, chars_per_token):
    """Tokens estimados de una lista de mensajes."""

    return estimate_tokens(sum(message_chars(m) for m in messages), chars_per_token)


def fixed_prompt_tokens(system_prompt, tool_schemas):
    """Tokens estimados del prompt del sistema más los esquemas de herramientas."""

    chars = len(system_prompt) + len(json.dumps(tool_schemas, ensure_ascii=False))
    return estimate_tokens(chars, PROMPT_CHARS_PER_TOKEN)


def history_budget(num_ctx, fixed_tokens, answer_tokens, turn_evidence_chars,
                   query, chars_per_token):
    """Tokens que puede ocupar el historial antes de la pregunta nueva.

    Es lo que queda del contexto después de reservar el prompt fijo, la
    pregunta, los resultados de herramientas de un turno completo y la
    respuesta más larga permitida (``num_predict``). Puede ser negativo si la
    configuración no deja espacio (entonces se quita todo el historial).
    """

    turn_tokens = estimate_tokens(turn_evidence_chars * TURN_TEXT_FACTOR, chars_per_token)
    query_tokens = estimate_tokens(len(query) + MESSAGE_OVERHEAD_CHARS, chars_per_token)
    return num_ctx - fixed_tokens - answer_tokens - turn_tokens - query_tokens


def split_turns(messages):
    """Separa el historial en (mensajes iniciales, turnos).

    Los mensajes iniciales son los anteriores a la primera pregunta del
    usuario (el prompt del sistema). Cada turno empieza en un ``HumanMessage``
    y llega hasta el siguiente.
    """

    head, turns = [], []
    for message in messages:
        if isinstance(message, HumanMessage):
            turns.append([message])
        elif turns:
            turns[-1].append(message)
        else:
            head.append(message)
    return head, turns


def strip_tools(turn):
    """El turno sin el intercambio con herramientas: pregunta y respuesta final.

    Quita los ``ToolMessage`` y los ``AIMessage`` que piden herramientas; deja
    la pregunta y los ``AIMessage`` sin ``tool_calls`` (la respuesta). Devuelve
    el mismo turno si no tenía herramientas.
    """

    return [
        message for message in turn
        if not isinstance(message, ToolMessage)
        and not (isinstance(message, AIMessage) and message.tool_calls)
    ]


def has_tools(turn):
    return len(strip_tools(turn)) != len(turn)


def trim_history(messages, max_tokens, chars_per_token):
    """Recorta ``messages`` para que el historial estimado quepa en ``max_tokens``.

    ``messages`` es el historial completo antes de la pregunta nueva
    (``SystemMessage`` primero). Solo se cuentan los turnos: el prompt del
    sistema ya está en el presupuesto como parte fija.

    Devuelve ``(mensajes, informe)``. Si no hizo falta recortar, ``informe``
    es ``None`` y ``mensajes`` es la misma lista. Si no, ``informe`` tiene
    ``tokens_before``, ``tokens_after``, ``budget``, ``stripped_turns``
    (turnos a los que se quitaron las herramientas), ``dropped_turns``
    (turnos quitados completos) y ``dropped_user_texts`` (sus preguntas).
    """

    head, turns = split_turns(messages)

    def size(current):
        return count_tokens([m for turn in current for m in turn], chars_per_token)

    before = size(turns)
    if before <= max_tokens:
        return messages, None

    turns = list(turns)
    stripped = 0
    for index, turn in enumerate(turns):
        if size(turns) <= max_tokens:
            break
        if has_tools(turn):
            turns[index] = strip_tools(turn)
            stripped += 1

    dropped = []
    while turns and size(turns) > max_tokens:
        dropped.append(turns.pop(0))

    kept = head + [m for turn in turns for m in turn]
    report = {
        "tokens_before": before,
        "tokens_after": size(turns),
        "budget": max_tokens,
        "stripped_turns": stripped,
        "dropped_turns": len(dropped),
        "dropped_user_texts": [turn[0].content for turn in dropped],
    }
    return kept, report


def visible_evidence_ids(messages):
    """Evidencias que el LLM todavía ve en el historial.

    Son dos fuentes (``rag.stream_answer`` las guarda; ninguna se envía al
    modelo):

    - ``ToolMessage.artifact["evidence_ids"]``: las evidencias que mostró
      cada resultado de herramienta que sigue en el historial.
    - ``AIMessage.response_metadata["cited_ids"]``: las que citaba, ya
      validada, cada respuesta final que sigue en el historial. Si a un turno
      se le quitaron las herramientas, su respuesta ("rs6025 corresponde al
      gen F5 [1]") sigue a la vista del modelo y repetir esa cita es
      legítimo. Medido en ``pdev-recorte-mac-2026-12-19`` (DEV-M-06-T8): sin
      esta fuente, esa respuesta correcta se descartaba como "sin evidencia".

    Tras un recorte, una respuesta sin herramientas solo puede citar estas:
    las de turnos quitados ya no están en el contexto.
    """

    ids = set()
    for message in messages:
        if isinstance(message, ToolMessage) and isinstance(message.artifact, dict):
            ids.update(message.artifact.get("evidence_ids", []))
        elif isinstance(message, AIMessage):
            ids.update(message.response_metadata.get("cited_ids", []))
    return ids

