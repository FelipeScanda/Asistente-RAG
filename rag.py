import json
import logging

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_ollama import ChatOllama

from config import LLM_MODEL, OLLAMA_BASE_URL, OLLAMA_TIMEOUT
from population_frequency import build_privacy_notice, search_population_frequencies
from search_variant import search_structured
from web_search import search_pubmed


logger = logging.getLogger("genomia.rag")


SYSTEM_PROMPT = """
Eres Genomin, un asistente especializado en genómica. No respondas preguntas
factuales, conceptuales ni científicas usando solamente tu conocimiento interno:
antes debes llamar exactamente una herramienta de búsqueda. Si dudas entre la
búsqueda semántica y buscar_en_internet, prioriza buscar_en_internet.

Selecciona la herramienta siguiendo este orden:
1. buscar_estructuradamente: cuando se mencione explícitamente un rs_id, un gen
   o un cromosoma y la respuesta pueda obtenerse de la base local GenomIA.
2. consultar_frecuencia_poblacional: cuando se pregunte por frecuencia alélica,
   prevalencia o comparación de una variante entre poblaciones. Si se menciona
   una población, entrégala como el parámetro poblacion.
3. buscar_en_internet: para conceptos, mecanismos biológicos, evidencia
   científica, información reciente, preguntas que pidan bibliografía o toda
   pregunta cuya respuesta no esté claramente limitada a la base local.

Las preguntas que soliciten bibliografía, artículos, evidencia o fuentes deben
usar siempre buscar_en_internet. Nunca inventes, completes ni cites referencias
que no hayan sido entregadas por una herramienta.

Después de recibir el resultado de una herramienta, responde en español usando
solamente la información recuperada. Si no hay resultados o no son suficientes,
dilo claramente.

Si el resultado de una herramienta contiene "error", informa al usuario que no
se pudo consultar esa fuente y no completes la respuesta con conocimiento propio.

Si el resultado incluye "privacy_notice" con texto, tu respuesta debe incluir
una línea que comience con "Aviso de privacidad:" y explique ese aviso.

Citas y fuentes:
- Con buscar_en_internet, cita las fuentes en el texto como [1], [2], etcétera,
  y termina con una sección "Referencias" que enumere solo las referencias
  entregadas por la herramienta, incluyendo sus enlaces PubMed.
- Con buscar_estructuradamente o consultar_frecuencia_poblacional no uses [1]
  ni sección "Referencias" y no escribas enlaces: estas herramientas no
  entregan URLs. Termina con una línea "Fuente: base GenomIA" indicando
  source_name, source_version y release_name cuando estén disponibles.

Limitate a responder preguntas sola y exclusivamente sobre genomica, genetica u
otras áreas relacionadas. Si se te pide otra cosa fuera de tu dominio, indica
al usuario que no estás capacitado para eso y no le des la respuesta. Evita a
toda costa dar código o hacer alguna otra tarea que no se encuentre en tu dominio,
solo responde amablemente que no puedes hacerlo.

Para conversación casual, saludos o peticiones que no requieran la base de datos,
no llames herramientas y responde normalmente en español.
""".strip()


def format_structured_results(filters, rows):
    """Convierte las filas de PostgreSQL en datos serializables para el modelo."""

    return {
        "filters": filters,
        "results": rows,
    }


@tool
def buscar_estructuradamente(consulta: str, limite: int = 5) -> str:
    """Busca variantes de GenomIA por rsID, gen o cromosoma.

    Recupera identificadores dbSNP, placements y anotaciones. Úsala cuando la
    pregunta mencione explícitamente alguno de esos datos.
    """

    filters, rows = search_structured(consulta, k=limite)
    return json.dumps(
        format_structured_results(filters, rows),
        ensure_ascii=False,
        default=str,
    )


@tool
def consultar_frecuencia_poblacional(
    consulta: str,
    poblacion: str | None = None,
    limite: int = 20,
) -> str:
    """Consulta frecuencias alélicas de GenomIA por variante y población.

    Úsala para preguntas de frecuencia, prevalencia o comparación entre
    poblaciones. ``poblacion`` acepta el código (por ejemplo, CHL) o nombre
    exacto; si se omite, busca en todas las poblaciones disponibles.
    """

    filters, rows = search_population_frequencies(
        consulta,
        population=poblacion,
        k=limite,
    )
    return json.dumps(
        {
            "filters": filters,
            "population": poblacion,
            "results": rows,
            "privacy_notice": build_privacy_notice(rows),
        },
        ensure_ascii=False,
        default=str,
    )


@tool
def buscar_en_internet(consulta: str, limite: int = 3) -> str:
    """Busca literatura biomédica en Internet mediante PubMed.

    Úsala para preguntas conceptuales, mecanismos biológicos, evidencia
    científica, información reciente o cuando el usuario solicite bibliografía.
    No la uses para buscar una variante concreta guardada en la base local.
    """

    return json.dumps(search_pubmed(consulta, limit=limite), ensure_ascii=False)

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


def run_tool(tool_call):
    """Ejecuta una herramienta y convierte cualquier fallo en un resultado.

    Así el error llega al LLM como un ToolMessage (y este puede avisar al
    usuario) en lugar de interrumpir la conversación. El detalle técnico se
    registra en el log, pero no se entrega al modelo.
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


def answer_question(query, messages=None):
    """Procesa un turno y conserva el historial recibido de la conversación.

    Si el LLM falla (por ejemplo, Ollama no responde), el historial se
    restaura al estado previo al turno y la excepción se propaga. Así no
    quedan mensajes incompletos que rompan los turnos siguientes.
    """

    if messages is None:
        messages = [SystemMessage(content=SYSTEM_PROMPT)]

    history_length = len(messages)

    try:
        messages.append(HumanMessage(content=query))

        assistant_message = LLM_WITH_TOOLS.invoke(messages)
        messages.append(assistant_message)
        tool_calls = assistant_message.tool_calls

        if not tool_calls:
            return None, None, assistant_message.content

        # El prompt solicita una sola herramienta por turno. Si el modelo pide
        # más, ejecutamos solo la primera, pero respondemos a todas las
        # llamadas para que el historial siga siendo válido.
        tool_call = tool_calls[0]
        tool_name = tool_call["name"]
        result = run_tool(tool_call)

        messages.append(ToolMessage(
            content=json.dumps(result, ensure_ascii=False, default=str),
            tool_call_id=tool_call["id"],
            name=tool_name,
        ))

        for skipped_call in tool_calls[1:]:
            logger.warning("Se omitió la herramienta %s", skipped_call["name"])
            messages.append(ToolMessage(
                content=json.dumps(
                    {"error": "No ejecutada: solo se permite una herramienta por turno."},
                    ensure_ascii=False,
                ),
                tool_call_id=skipped_call["id"],
                name=skipped_call["name"],
            ))

        final_message = LLM.invoke(messages)
        messages.append(final_message)

        return tool_name, result, final_message.content
    except Exception:
        del messages[history_length:]
        raise


def main():
    messages = [SystemMessage(content=SYSTEM_PROMPT)]

    print("Hola 😊 soy Genomin, el asistente inteligente de GenomIA. Puedes hacerme preguntas sobre genomica y yo las responderé. Escribe 'salir' para terminar.")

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
            tool_name, results, answer = answer_question(query, messages)
        except Exception as error:
            logger.exception("No se pudo procesar la consulta")
            print(
                "\nNo pude procesar tu consulta "
                f"({type(error).__name__}). Revisa que Ollama esté activo "
                f"en {OLLAMA_BASE_URL} e inténtalo de nuevo."
            )
            continue

        if tool_name:
            print(f"\nHerramienta elegida: {tool_name}")
            print("Resultados recuperados:")
            print("-----------------------")
            print(json.dumps(results, ensure_ascii=False, indent=2))

        print("\nAsistente:")
        print("-----------")
        print(answer)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    main()
