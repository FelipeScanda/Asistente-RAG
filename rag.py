import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_ollama import ChatOllama

from config import (
    EXTRACTION_MODEL,
    LLM_MODEL,
    MAX_EVIDENCE_CHARS,
    MAX_TOOL_CALLS,
    MAX_TOOL_ROUNDS,
    MAX_TURN_EVIDENCE_CHARS,
    OLLAMA_BASE_URL,
    OLLAMA_TIMEOUT,
    TURN_LOG_PATH,
)
from evidence import (
    EvidenceRegistry,
    finalize_answer,
    frequency_evidence,
    pubmed_evidence,
    variant_evidence,
)
import psycopg

from population_frequency import (
    available_populations,
    build_privacy_notice,
    list_populations,
    search_population_frequencies,
)
from search_variant import search_structured
from turn_log import append_turn
from web_search import search_pubmed


logger = logging.getLogger("genomia.rag")


SYSTEM_PROMPT = f"""
Eres Genomin, el asistente de genómica de GenomIA. Respondes siempre en español.

Herramientas disponibles:
- buscar_estructuradamente: datos de variantes de la base GenomIA
  (identificadores dbSNP, ubicación, alelos, gen, consecuencia, significancia
  clínica). Úsala cuando la pregunta mencione un rsID, un gen o un cromosoma.
- consultar_frecuencia_poblacional: frecuencias alélicas de la base GenomIA por
  población. Úsala para frecuencia, prevalencia o comparación entre
  poblaciones. Entrega el parámetro poblacion solo si el usuario nombra una
  población, usando el código exacto de la lista de la herramienta; para
  comparar poblaciones o si no se nombra ninguna, omítelo y la herramienta
  devolverá todas las disponibles. Nunca inventes códigos de población.
- buscar_en_internet: literatura científica de PubMed. Úsala para conceptos,
  mecanismos biológicos, evidencia clínica, información reciente o cuando se
  pida bibliografía. Escribe el parámetro consulta en inglés, con términos
  clave (por ejemplo: "LPL rs328 triglycerides").

Uso de herramientas:
- No respondas preguntas factuales, conceptuales ni científicas solo con tu
  conocimiento interno: antes llama al menos una herramienta.
- Puedes llamar hasta {MAX_TOOL_CALLS} herramientas por pregunta. Si la pregunta
  tiene varias partes (por ejemplo, frecuencias y literatura), llama una
  herramienta para cada parte. No repitas una llamada con los mismos argumentos.
- Para saludos o conversación casual no llames herramientas.
- Responde solo sobre genómica, genética o áreas relacionadas. Si te piden otra
  cosa (por ejemplo, escribir código), indica amablemente que no puedes hacerlo.

Cómo responder:
- Usa solo la información de las evidencias entregadas por las herramientas.
  Cada evidencia comienza con un número entre corchetes, por ejemplo [2].
- Después de cada afirmación factual, cita la evidencia que la respalda, por
  ejemplo [1] o [1, 3]. Cita solo evidencias que contengan explícitamente esa
  información y que hayas recibido en la pregunta actual.
- No incluyas afirmaciones que no estén respaldadas por alguna evidencia ni
  completes vacíos con tu conocimiento. Si las evidencias no bastan para
  responder, dilo claramente.
- No escribas una sección de referencias ni enlaces: el sistema agrega
  automáticamente las referencias de las evidencias que cites.
- Respeta las etiquetas de los datos: no confundas alelos totales analizados
  con individuos analizados.
- Si una herramienta devuelve un error, informa que no se pudo consultar esa
  fuente y no completes la respuesta con conocimiento propio.
- Solo si el resultado de una herramienta contiene una línea "Aviso de
  privacidad:", agrega a tu respuesta una línea que comience con "Aviso de
  privacidad:" y lo explique. Si no la contiene, no escribas avisos de
  privacidad.
- Mantén los nombres de condiciones, genes y consecuencias tal como aparecen en
  las evidencias; si los traduces, conserva el original entre paréntesis.
""".strip()

PROMPT_VERSION = hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()[:12]


def tool_payload(filters=None, evidence=None, notices=None, error=None, **extra):
    """Formato común de salida de todas las herramientas."""

    payload = {"filters": filters, "evidence": evidence or [], "notices": notices or []}
    if error:
        payload["error"] = error
    payload.update(extra)
    return json.dumps(payload, ensure_ascii=False, default=str)


@tool
def buscar_estructuradamente(consulta: str, limite: int = 5) -> str:
    """Busca variantes de GenomIA por rsID, gen o cromosoma.

    Recupera identificadores dbSNP, ubicaciones y anotaciones. Úsala cuando la
    pregunta mencione explícitamente alguno de esos datos.
    """

    filters, rows = search_structured(consulta, k=limite)
    return tool_payload(filters, [variant_evidence(row) for row in rows])


@tool
def consultar_frecuencia_poblacional(
    consulta: str,
    poblacion: str | None = None,
    limite: int = 20,
) -> str:
    """Consulta frecuencias alélicas de GenomIA por variante y población.

    Úsala para preguntas de frecuencia, prevalencia o comparación entre
    poblaciones. ``poblacion`` acepta el código de la lista (por ejemplo, SYN_CHL_SUR) o el nombre
    exacto; si se omite, busca en todas las poblaciones disponibles.
    """

    filters, rows = search_population_frequencies(
        consulta,
        population=poblacion,
        k=limite,
    )
    notice = build_privacy_notice(rows)
    notes = []

    # Si la población pedida no tiene datos, informamos cuáles sí los tienen
    # para que el modelo no invente otra población ni concluya mal.
    if poblacion and filters and not rows:
        codes = available_populations(filters)
        notes.append(
            f"La población {poblacion} no tiene frecuencias para esta variante. "
            + (f"Poblaciones con datos: {', '.join(codes)}." if codes
               else "Ninguna población tiene datos para esta variante.")
        )

    return tool_payload(
        filters,
        [frequency_evidence(row) for row in rows],
        [notice] if notice else [],
        population=poblacion,
        notes=notes,
    )


@tool
def buscar_en_internet(consulta: str, limite: int = 3) -> str:
    """Busca literatura biomédica en PubMed.

    Úsala para preguntas conceptuales, mecanismos biológicos, evidencia
    científica, información reciente o cuando el usuario solicite bibliografía.
    Escribe la consulta en inglés. No la uses para buscar una variante
    concreta guardada en la base GenomIA.
    """

    result = search_pubmed(consulta, limit=limite)
    if result.get("error"):
        logger.error("PubMed falló: %s", result["error"])
        return tool_payload(error="No se pudo consultar PubMed.")

    return tool_payload(
        {"consulta": consulta},
        [pubmed_evidence(source) for source in result["sources"]],
    )


def add_population_catalog(selected_tool):
    """Agrega a la descripción de la herramienta los códigos de población.

    Sin esta lista, el modelo inventaba códigos (por ejemplo "CHL") cuando el
    usuario nombraba una población con sus propias palabras. Si la base no
    responde, la herramienta conserva su descripción original.
    """

    try:
        populations = list_populations()
    except psycopg.Error:
        logger.warning("No se pudo leer el catálogo de poblaciones", exc_info=True)
        return

    if populations:
        catalog = "; ".join(f"{row['code']} = {row['name']}" for row in populations)
        selected_tool.description += (
            "\n\nCódigos de población disponibles (usa el código exacto en "
            f"poblacion): {catalog}."
        )


add_population_catalog(consultar_frecuencia_poblacional)

TOOLS = [
    buscar_estructuradamente,
    consultar_frecuencia_poblacional,
    buscar_en_internet,
]
TOOLS_BY_NAME = {tool.name: tool for tool in TOOLS}

LLM = ChatOllama(
    model=LLM_MODEL,
    base_url=OLLAMA_BASE_URL,
    temperature=0,
    reasoning=False,
    client_kwargs={"timeout": OLLAMA_TIMEOUT},
)
LLM_WITH_TOOLS = LLM.bind_tools(TOOLS)


@dataclass
class Session:
    """Estado de una conversación: historial, evidencias y numeración."""

    messages: list = field(default_factory=lambda: [SystemMessage(content=SYSTEM_PROMPT)])
    evidence: EvidenceRegistry = field(
        default_factory=lambda: EvidenceRegistry(MAX_EVIDENCE_CHARS, MAX_TURN_EVIDENCE_CHARS)
    )
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    turn_index: int = 0


def run_tool(tool_call):
    """Ejecuta una herramienta y convierte cualquier fallo en un resultado.

    Así el error llega al LLM (y este puede avisar al usuario) en lugar de
    interrumpir la conversación. El detalle técnico se registra en el log,
    pero no se entrega al modelo.
    """

    tool_name = tool_call["name"]
    selected_tool = TOOLS_BY_NAME.get(tool_name)

    if selected_tool is None:
        return {"error": f"La herramienta '{tool_name}' no existe."}

    try:
        return json.loads(selected_tool.invoke(tool_call["args"]))
    except Exception as error:
        logger.exception("Falló la herramienta %s", tool_name)
        return {
            "error": (
                f"No se pudo completar la consulta con {tool_name} "
                f"({type(error).__name__})."
            )
        }


def describe_filters(filters):
    if filters is None:
        return None
    if not filters:
        return "ninguno (no se reconoció un rsID, gen ni cromosoma en la consulta)"
    return ", ".join(f"{key}={value}" for key, value in filters.items() if value)


def render_tool_result(tool_name, payload, delivered, omitted):
    """Texto que recibe el LLM: evidencias numeradas y avisos."""

    if payload.get("error"):
        return f"Error en {tool_name}: {payload['error']}"

    lines = [f"Resultado de {tool_name}."]

    filters = describe_filters(payload.get("filters"))
    if filters:
        lines.append(f"Filtros: {filters}.")

    if delivered:
        lines.append("Evidencias:")
        lines.extend(f"[{item['id']}] {item['content']}" for item in delivered)
    else:
        lines.append("Sin resultados.")

    if omitted:
        lines.append(f"Se omitieron {omitted} resultados por el límite de contexto.")

    lines.extend(f"Nota: {note}" for note in payload.get("notes", []))

    lines.extend(f"Aviso de privacidad: {notice}" for notice in payload.get("notices", []))
    return "\n".join(lines)


def call_signature(tool_call):
    return tool_call["name"], json.dumps(tool_call["args"], sort_keys=True, default=str)


def answer_question(query, session):
    """Procesa una pregunta y devuelve el registro completo del turno.

    El LLM puede pedir herramientas en hasta ``MAX_TOOL_ROUNDS`` rondas, con
    un máximo de ``MAX_TOOL_CALLS`` ejecuciones. Las llamadas repetidas o que
    superan el límite reciben una respuesta sin ejecutarse, para que el
    historial siga siendo válido.

    Si el LLM falla, el historial y las evidencias se restauran al estado
    previo al turno, se registra el error y la excepción se propaga.
    """

    started = time.perf_counter()
    history_length = len(session.messages)
    evidence_checkpoint = session.evidence.checkpoint()
    session.evidence.start_turn()

    record = {
        "session_id": session.session_id,
        "turn_index": session.turn_index,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "llm_model": LLM_MODEL,
        "extraction_model": EXTRACTION_MODEL,
        "prompt_version": PROMPT_VERSION,
        "query": query,
        "tool_calls": [],
        "evidence": [],
        "notices": [],
    }
    executed = 0
    seen_calls = set()

    try:
        session.messages.append(HumanMessage(content=query))

        for round_number in range(MAX_TOOL_ROUNDS + 1):
            tools_allowed = round_number < MAX_TOOL_ROUNDS and executed < MAX_TOOL_CALLS
            llm = LLM_WITH_TOOLS if tools_allowed else LLM

            assistant_message = llm.invoke(session.messages)
            session.messages.append(assistant_message)

            if not assistant_message.tool_calls:
                break

            for tool_call in assistant_message.tool_calls:
                call_record = {
                    "round": round_number,
                    "name": tool_call["name"],
                    "args": tool_call["args"],
                    "evidence_ids": [],
                }
                signature = call_signature(tool_call)

                if signature in seen_calls:
                    call_record["status"] = "duplicate"
                    content = "Llamada repetida: usa las evidencias ya entregadas."
                elif executed >= MAX_TOOL_CALLS:
                    call_record["status"] = "skipped"
                    content = "No ejecutada: se alcanzó el límite de herramientas por pregunta."
                    logger.warning("Se omitió la herramienta %s", tool_call["name"])
                else:
                    seen_calls.add(signature)
                    executed += 1
                    tool_started = time.perf_counter()
                    payload = run_tool(tool_call)
                    call_record["duration_ms"] = round((time.perf_counter() - tool_started) * 1000)

                    delivered, omitted = session.evidence.add_all(payload.get("evidence", []))
                    call_record.update({
                        "status": "error" if payload.get("error") else "ok",
                        "error": payload.get("error"),
                        "filters": payload.get("filters"),
                        "evidence_ids": [item["id"] for item in delivered],
                        "omitted_evidence": omitted,
                    })
                    record["notices"].extend(payload.get("notices", []))

                    known_ids = {item["id"] for item in record["evidence"]}
                    record["evidence"].extend(
                        item for item in delivered if item["id"] not in known_ids
                    )
                    content = render_tool_result(tool_call["name"], payload, delivered, omitted)

                record["tool_calls"].append(call_record)
                session.messages.append(ToolMessage(
                    content=content,
                    tool_call_id=tool_call["id"],
                    name=tool_call["name"],
                ))

        # Si en este turno se consultaron herramientas, solo valen las citas a
        # evidencias entregadas en este turno; así el modelo no puede respaldar
        # una afirmación nueva con un artículo de una pregunta anterior.
        allowed_ids = (
            {item["id"] for item in record["evidence"]} if executed else None
        )
        answer, cited_ids, invalid_ids = finalize_answer(
            assistant_message.content, session.evidence, allowed_ids
        )
        if invalid_ids:
            logger.warning("Citas inválidas eliminadas: %s", invalid_ids)

        record.update({
            "status": "ok",
            "raw_answer": assistant_message.content,
            "answer": answer,
            "cited_ids": cited_ids,
            "invalid_citations": invalid_ids,
            "latency_ms": round((time.perf_counter() - started) * 1000),
        })
        session.turn_index += 1
        append_turn(record, TURN_LOG_PATH)
        return record
    except Exception as error:
        del session.messages[history_length:]
        session.evidence.rollback(evidence_checkpoint)
        record.update({
            "status": "error",
            "error": type(error).__name__,
            "latency_ms": round((time.perf_counter() - started) * 1000),
        })
        append_turn(record, TURN_LOG_PATH)
        raise


def print_turn(record):
    for call in record["tool_calls"]:
        ids = ", ".join(map(str, call["evidence_ids"])) or "sin evidencias"
        print(f"\nHerramienta: {call['name']} [{call['status']}] → evidencias: {ids}")

    print("\nAsistente:")
    print("-----------")
    print(record["answer"])


def main():
    session = Session()

    print(
        "Hola 😊 soy Genomin, el asistente inteligente de GenomIA. Puedes "
        "hacerme preguntas sobre genómica y yo las responderé. Escribe 'salir' "
        "para terminar."
    )

    while True:
        try:
            query = input("\nTú: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nHasta luego.")
            break

        if query.lower() in {"salir", "exit", "quit"}:
            print("Hasta luego.")
            break

        if not query:
            continue

        try:
            record = answer_question(query, session)
        except Exception as error:
            logger.exception("No se pudo procesar la consulta")
            print(
                "\nNo pude procesar tu consulta "
                f"({type(error).__name__}). Revisa que Ollama esté activo "
                f"en {OLLAMA_BASE_URL} e inténtalo de nuevo."
            )
            continue

        print_turn(record)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    main()
