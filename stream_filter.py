"""Filtro de streaming: texto provisional seguro para mostrar al usuario.

``rag.stream_answer`` emite el texto del LLM tal como sale (``llm_delta``).
Ese texto todavía no pasó por las protecciones de ``finalize_answer``: puede
traer citas a evidencias inexistentes, URL inventadas o una sección de
referencias escrita por el modelo. Este módulo decide qué parte del texto ya
se puede mostrar.

Idea: en cada trozo nuevo se toma el **prefijo estable** del texto crudo (lo
que ya no puede cambiar de sentido al llegar más texto) y se limpia con las
mismas funciones que la respuesta oficial (``strip_urls`` y
``clean_answer_text``). Se envía solo lo que el texto limpio agregó respecto
de lo ya enviado. Se retiene:

- la última palabra, que puede estar incompleta (``htt`` → ``https://...``,
  ``[1`` → ``[12]``, ``Refer`` → ``Referencias``);
- desde el último ``[`` mientras no se cierre, o si al cerrarse puede seguir
  un enlace Markdown ``[texto](url)``;
- la línea actual si podría ser el encabezado de una sección de referencias
  (``### Ref``, ``**Fuentes``);
- la oración en curso si nombra una herramienta, dice "herramienta" o le
  indica algo al usuario ("puedes", "te recomiendo"): al completarse,
  ``fix_tool_mentions`` la reescribe igual que en la respuesta oficial, así
  que el nombre interno nunca se muestra.
- la oración en curso si empieza como una nota interna ("la base no
  describe", "son datos agregados") o trae una instrucción dirigida al
  modelo: al completarse, ``fix_note_copies`` la recorta igual que en la
  respuesta oficial;
- si ninguna evidencia trae datos de una población chilena y la pregunta
  nombra a Chile (``population_check`` = "hold"), toda oración en curso:
  "en la cohorte chilena" llega a mitad de la oración y
  ``fix_population_claims`` la quita.

El texto provisional es una vista previa: el evento ``done`` trae la
respuesta oficial (con "Referencias") y el cliente debe reemplazar lo que
mostró por ella.
"""

import re
from contextlib import closing

from evidence import (
    NOTE_DIRECTIVE, NOTE_OPENING, TOOL_DIRECTIVE, TOOL_NAME, clean_answer_text,
    fix_note_copies, fix_population_claims, fix_tool_mentions, strip_urls,
)

# Si un "[" no se cierra en esta cantidad de caracteres, no es una cita ni un
# enlace: se deja de retener para no frenar el texto.
MAX_PENDING_BRACKET = 200

HEADING_WORDS = ("referencias", "fuentes", "fuente", "bibliografía", "bibliografia")
HEADING_LINE = re.compile(r"^\s*(?:#+\s*)?\**\s*(\w*)\s*:?\s*\**\s*:?\s*$")

TOOL_STATUS = {
    "buscar_estructuradamente": "Buscando variantes en GenomIA…",
    "consultar_frecuencia_poblacional": "Consultando frecuencias poblacionales…",
    "comparar_frecuencias": "Comparando frecuencias entre poblaciones…",
    "resumir_gen": "Resumiendo las variantes del gen…",
    "listar_poblaciones": "Revisando las poblaciones disponibles…",
    "consultar_release": "Revisando las versiones publicadas de la base…",
    "definir_concepto": "Buscando la definición en los glosarios…",
    "buscar_en_internet": "Buscando artículos en PubMed…",
}
DEFAULT_STATUS = "Consultando fuentes…"


def _could_be_heading(line):
    """True si la línea (incompleta) podría terminar siendo un encabezado de
    referencias, que ``clean_answer_text`` cortaría."""

    match = HEADING_LINE.match(line)
    if not match:
        return False
    word = match.group(1).lower()
    return any(candidate.startswith(word) for candidate in HEADING_WORDS)


def _pending_bracket(raw, end):
    """Posición del "[" que el prefijo ``raw[:end]`` dejaría a medias, o None.

    A medias significa: sin "]" antes de ``end`` (``[1, 9,``), con "]" al
    final del texto (puede seguir "(" y ser un enlace) o con "](" sin su ")"
    antes de ``end`` (``[texto](https://``).
    """

    bracket = raw.rfind("[", 0, end)
    if bracket == -1 or end - bracket > MAX_PENDING_BRACKET:
        return None
    close = raw.find("]", bracket, end)
    if close == -1:
        return bracket
    after = close + 1
    if after == len(raw):
        return bracket
    if raw[after] == "(":
        paren = raw.find(")", after)
        if paren == -1 or paren >= end:
            return bracket
    return None


def _heading_line_start(raw, end):
    """Inicio de la línea donde cae ``end`` si esa línea (tal como está en el
    texto crudo) podría ser un encabezado de referencias; si no, ``end``."""

    line_start = raw.rfind("\n", 0, end) + 1
    line_end = raw.find("\n", line_start)
    line = raw[line_start:line_end if line_end != -1 else len(raw)]
    return line_start if _could_be_heading(line) else end


SENTENCE_END = re.compile(r"\.(?!\d)|\n")
# "herramienta" y los medios con que el modelo la nombra ("puede consultarse
# mediante la herramienta X"; "con" no: es demasiado común).
TOOL_HINT = re.compile(
    r"herramient|\b(?:mediante|usando|utilizando|a trav[eé]s de|por medio de)\b",
    re.IGNORECASE,
)
# Primera palabra de una indicación de dos ("te recomiendo", "se recomienda",
# "es necesario"): se retiene hasta ver la siguiente.
DIRECTIVE_START = re.compile(r"(?:^|\s)((?:te|se|es)\s+)\Z", re.IGNORECASE)


def _tool_sentence_start(raw, end):
    """Inicio de la oración en curso (la que ``end`` deja abierta) si nombra
    una herramienta, dice "herramienta" o le indica algo al usuario
    ("puedes", "te recomiendo"); si no, ``end``.

    La indicación llega antes que el nombre ("puedes consultarlo con la
    herramienta X"): retener desde ahí evita mostrar un comienzo que la
    respuesta oficial reescribe.
    """

    start = 0
    for match in SENTENCE_END.finditer(raw, 0, end):
        start = match.end()
    sentence = raw[start:]
    if (TOOL_NAME.search(sentence) or TOOL_HINT.search(sentence)
            or TOOL_DIRECTIVE.search(sentence) or NOTE_OPENING.search(sentence)
            or NOTE_DIRECTIVE.search(sentence)):
        return start
    pending = DIRECTIVE_START.search(raw, 0, end)
    return pending.start(1) if pending else end


def _sentence_start(raw, end):
    """Inicio de la oración que ``end`` deja abierta."""

    start = 0
    for match in SENTENCE_END.finditer(raw, 0, end):
        start = match.end()
    return min(start, end)


def stable_end(raw, hold_sentence=False):
    """Posición hasta la que el texto crudo ya no puede cambiar de sentido.

    Con ``hold_sentence`` se retiene siempre la oración en curso.
    """

    # Última palabra: puede estar incompleta. (\Z y no $: en Python, $ también
    # coincide antes de un salto de línea final.)
    last_word = re.search(r"\S+\Z", raw)
    end = last_word.start() if last_word else len(raw)

    # El corte no puede dejar a medias un encabezado de referencias (que se
    # quitaría completo) ni una cita o un enlace (``[1, 9, 2]`` tiene espacios:
    # cortar por palabras dejaría ``[1, 9,``). Cada ajuste solo retrocede, así
    # que el ciclo termina.
    while True:
        new_end = _heading_line_start(raw, end)
        new_end = _tool_sentence_start(raw, new_end)
        if hold_sentence:
            new_end = _sentence_start(raw, new_end)
        bracket = _pending_bracket(raw, new_end)
        if bracket is not None:
            new_end = bracket
        if new_end == end:
            return end
        end = new_end


class SafeTextFilter:
    """Convierte los trozos crudos de una llamada al LLM en texto seguro.

    ``citable_ids`` son los números de evidencia válidos en esa llamada (los
    entrega el evento ``llm_start``). ``leak_check`` es una función opcional
    que recibe el texto crudo y devuelve True si revela el prompt del
    sistema; en ese caso el filtro se bloquea y no envía nada más.
    """

    def __init__(self, citable_ids, leak_check=None, population_check=None):
        self.valid_ids = set(citable_ids)
        self.leak_check = leak_check
        # None: hay datos de población; "fix": se aplica fix_population_claims;
        # "hold": además se retiene cada oración hasta completarse.
        self.population_check = population_check
        self.raw = ""
        self.shown = ""
        self.blocked = False

    def feed(self, delta):
        """Agrega un trozo crudo y devuelve el texto nuevo que se puede mostrar."""

        if self.blocked:
            return ""

        self.raw += delta
        if self.leak_check is not None and self.leak_check(self.raw):
            self.blocked = True
            return ""

        end = stable_end(self.raw, hold_sentence=self.population_check == "hold")
        prefix, _ = strip_urls(self.raw[:end])
        prefix, _ = fix_tool_mentions(prefix)
        prefix, _ = fix_note_copies(prefix)
        if self.population_check:
            prefix, _ = fix_population_claims(prefix)
        clean, _, _ = clean_answer_text(prefix, self.valid_ids)

        # Solo se agrega texto al final. Si la limpieza cambió algo ya
        # mostrado (caso raro), se espera: la respuesta oficial lo corrige.
        if not clean.startswith(self.shown):
            return ""
        new_text = clean[len(self.shown):]
        self.shown = clean
        return new_text


def public_events(events, leak_check=None):
    """Traduce los eventos internos de ``stream_answer`` a eventos públicos.

    - ``status``: herramienta en curso (``tool``, ``message``).
    - ``delta``: texto provisional ya filtrado (``text``).
    - ``reset``: el cliente debe borrar el texto provisional mostrado (el
      modelo escribió texto y luego pidió herramientas, la comprobación de
      herramientas lo reemplazó, o empezó a revelar el prompt).
    - ``done``: registro del turno (``record``); su ``answer`` es la
      respuesta oficial que reemplaza al texto provisional.

    Si quien consume este generador lo cierra (cliente desconectado), se
    cierra también ``stream_answer``, que deshace el turno y libera Ollama.
    """

    text_filter = None
    with closing(events):
        for event in events:
            kind = event["type"]

            if kind == "llm_start":
                text_filter = SafeTextFilter(
                    event["citable_ids"], leak_check, event.get("population_check"),
                )

            elif kind == "llm_delta":
                was_blocked = text_filter.blocked
                text = text_filter.feed(event["text"])
                if text_filter.blocked and not was_blocked and text_filter.shown:
                    yield {"type": "reset"}
                if text:
                    yield {"type": "delta", "text": text}

            elif kind == "llm_end":
                discarded = event["tool_calls"] or event.get("replaced")
                if discarded and text_filter.shown and not text_filter.blocked:
                    yield {"type": "reset"}

            elif kind == "tool_start":
                yield {
                    "type": "status",
                    "tool": event["name"],
                    "message": TOOL_STATUS.get(event["name"], DEFAULT_STATUS),
                }

            elif kind == "done":
                yield {"type": "done", "record": event["record"]}
