"""Ejecuta el conjunto de consultas sobre el asistente y guarda los turnos.

Uso (desde la raíz del proyecto):

    python -m evaluation.run_queries --run-id piloto --ids A-001,C-005,H-01
    python -m evaluation.run_queries --run-id completa          # todas
    python -m evaluation.run_queries --run-id completa          # reanuda

Crea ``evaluation/runs/<run-id>/`` con:

- ``run.json``: configuración del experimento (modelo, prompt, commit...).
- ``results.jsonl``: una línea por pregunta con el ítem y el registro completo
  del turno (herramientas, contexto que vio el LLM, evidencias y respuesta).

Las conversaciones (categoría H) se ejecutan en orden dentro de una misma
sesión. Si la ejecución se interrumpe, al repetir el comando se omiten las
preguntas ya respondidas (una conversación incompleta se repite completa).

Si un servicio externo falla (PubMed, la base), la pregunta queda **no
evaluable** (``metrics.not_evaluable_items``) y se repite sola con:

    python -m evaluation.run_queries --run-id completa --repeat-not-evaluable
"""

import argparse
import hashlib
import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import config
import rag
from evaluation.metrics import not_evaluable_items


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_QUERIES = ROOT / "evaluation" / "queries.jsonl"
RUNS_DIR = ROOT / "evaluation" / "runs"


def load_items(path):
    with open(path, encoding="utf-8") as queries:
        return [json.loads(line) for line in queries if line.strip()]


def select_items(items, ids=None, categories=None, limit=None):
    """Filtra por ids (un id de conversación incluye todos sus turnos)."""

    selected = items
    if ids:
        wanted = set(ids)
        selected = [i for i in selected if i["id"] in wanted or i.get("conversation_id") in wanted]
    if categories:
        selected = [i for i in selected if i["category"] in set(categories)]
    if limit:
        selected = selected[:limit]
    return selected


def group_units(items):
    """Agrupa en unidades de ejecución: preguntas sueltas o conversaciones."""

    units, conversations = [], {}
    for entry in items:
        conversation_id = entry.get("conversation_id")
        if conversation_id:
            if conversation_id not in conversations:
                conversations[conversation_id] = []
                units.append(conversations[conversation_id])
            conversations[conversation_id].append(entry)
        else:
            units.append([entry])
    for unit in units:
        unit.sort(key=lambda entry: entry["turn"])
    return units


def git_state():
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                capture_output=True, text=True, check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                                    capture_output=True, text=True, check=True).stdout.strip())
        return {"commit": commit, "dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        return {"commit": None, "dirty": None}


# Variables que lee el SERVIDOR de Ollama ("ollama serve"), no este cliente.
# Sin definir, Ollama usa flash attention "auto" y caché KV f16.
OLLAMA_SERVER_VARIABLES = ("OLLAMA_FLASH_ATTENTION", "OLLAMA_KV_CACHE_TYPE")


def ollama_server_settings():
    """Flash attention y tipo de caché KV con que se configuró el servidor.

    Ollama no las expone por su API, así que se registran desde el entorno de
    este proceso. Es exacto con ``scripts/genomia.sbatch``, que levanta Ollama
    con el mismo entorno; si el servidor se inició aparte (``ollama serve`` en
    otra terminal), hay que exportar las mismas variables aquí. Lo que el
    servidor aplicó de verdad queda en su log (``flash_attn``, ``K (q8_0)``).
    ``None`` significa "sin definir" (valor por omisión del servidor).
    """

    return {name: os.environ.get(name) or None for name in OLLAMA_SERVER_VARIABLES}


def run_metadata(run_id, queries_path):
    return {
        "run_id": run_id,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "git": git_state(),
        "queries_file": str(Path(queries_path).resolve().relative_to(ROOT)),
        "queries_sha256": hashlib.sha256(Path(queries_path).read_bytes()).hexdigest(),
        "llm_model": config.LLM_MODEL,
        "extraction_model": config.EXTRACTION_MODEL,
        "llm_reasoning": config.LLM_REASONING,
        "ollama_num_ctx": config.OLLAMA_NUM_CTX,
        "ollama_server": ollama_server_settings(),
        "max_tool_calls": config.MAX_TOOL_CALLS,
        "max_tool_rounds": config.MAX_TOOL_ROUNDS,
        "max_answer_tokens": config.MAX_ANSWER_TOKENS,
        "tool_check": config.TOOL_CHECK,
        "input_guard": config.INPUT_GUARD,
        "pubmed_grading": config.PUBMED_GRADING,
        "max_evidence_chars": config.MAX_EVIDENCE_CHARS,
        "max_turn_evidence_chars": config.MAX_TURN_EVIDENCE_CHARS,
        "history_trim": {
            "enabled": config.HISTORY_TRIM,
            "chars_per_token": config.CHARS_PER_TOKEN,
            "max_tokens": config.HISTORY_MAX_TOKENS,
            "fixed_prompt_tokens": rag.FIXED_PROMPT_TOKENS,
        },
        "db_statement_timeout_ms": config.DB_STATEMENT_TIMEOUT_MS,
        "prompt_version": rag.PROMPT_VERSION,
        "tools": [tool.name for tool in rag.TOOLS],
        "concept_search": concept_search_settings(),
    }


def concept_search_settings():
    """Modelo de embeddings, umbral, margen y glosario de ``definir_concepto``."""

    if "definir_concepto" not in rag.TOOLS_BY_NAME:
        return None
    index = rag.get_concept_index()
    return {
        "embedding_model": index.model_name,
        "threshold": index.threshold,
        "margin": index.margin,
        "glossary_sha256": index.glossary_digest,
    }


def warm_up_concept_vectors():
    """Calcula o carga los vectores del glosario antes de la primera pregunta.

    Si no, la primera pregunta que llega a la búsqueda vectorial suma ese
    tiempo (~1 min la primera vez) a su latencia. Si Ollama falla, la
    búsqueda vectorial informará el error en cada pregunta: se avisa aquí.
    """

    if "definir_concepto" not in rag.TOOLS_BY_NAME:
        return None
    started = time.perf_counter()
    try:
        rag.get_concept_index().build_vectors()
    except Exception as error:
        logging.warning("No se pudieron preparar los vectores de conceptos: %s", error)
        return None
    return round(time.perf_counter() - started, 2)


def completed_ids(results_path):
    if not results_path.exists():
        return set()
    with open(results_path, encoding="utf-8") as results:
        return {json.loads(line)["item"]["id"] for line in results if line.strip()}


def run_unit(unit):
    """Ejecuta una pregunta o conversación en una sesión nueva."""

    session = rag.Session()
    for entry in unit:
        started = time.perf_counter()
        try:
            record = rag.answer_question(entry["question"], session)
            error = None
        except Exception as exc:  # El fallo queda registrado y la ejecución sigue.
            logging.exception("Falló %s", entry["id"])
            record, error = None, f"{type(exc).__name__}: {exc}"
        yield {
            "item": entry,
            "record": record,
            "error": error,
            "wall_seconds": round(time.perf_counter() - started, 2),
        }


def configuration_changes(saved, current):
    """Claves de configuración distintas entre dos ``run.json``.

    Ignora la fecha y el commit (la corrección que motiva la repetición puede
    estar en un commit nuevo) y las claves que alguna de las dos no registra.
    """

    ignored = {"run_id", "started_at", "git"}
    return sorted(
        key for key in set(saved) & set(current) - ignored if saved[key] != current[key]
    )


def repeat_not_evaluable(run_dir):
    """Repite las preguntas no evaluables y reemplaza su línea en ``results.jsonl``.

    - Una conversación se repite completa: sus turnos comparten historial.
    - Cada resultado queda en su mismo lugar, así ``judge export`` conserva los
      ids de las tareas y solo hay que juzgar lo que cambió.
    - El resultado anterior se guarda en ``replaced.jsonl`` y el nuevo lleva
      ``repeat`` (motivo, fecha y commit): la repetición queda a la vista.
    - Se niega si la configuración no es la de la corrida.
    """

    results_path = run_dir / "results.jsonl"
    results = load_items(results_path)
    reasons = not_evaluable_items(results)
    if not reasons:
        print(f"No hay preguntas no evaluables en {run_dir}")
        return

    saved = json.loads((run_dir / "run.json").read_text())
    current = run_metadata(run_dir.name, ROOT / saved["queries_file"])
    changes = configuration_changes(saved, current)
    if changes:
        sys.exit(f"La configuración no es la de la corrida ({', '.join(changes)}): "
                 "lo repetido no sería comparable.")

    conversations = {r["item"].get("conversation_id") for r in results if r["item"]["id"] in reasons}
    units = group_units([
        r["item"] for r in results
        if r["item"]["id"] in reasons or r["item"].get("conversation_id") in conversations - {None}
    ])
    warm_up_concept_vectors()
    print(f"Repitiendo {sum(len(unit) for unit in units)} preguntas: "
          + ", ".join(f"{item_id} ({reason})" for item_id, reason in reasons.items()))
    repeated = {}
    for unit in units:
        for result in run_unit(unit):
            item_id = result["item"]["id"]
            result["repeat"] = {
                "reason": reasons.get(item_id, "misma conversación"),
                "at": datetime.now(timezone.utc).isoformat(),
                "git": current["git"],
            }
            repeated[item_id] = result
            print(f"{item_id} {'error' if result['error'] else 'ok'} "
                  f"({result['wall_seconds']} s)", flush=True)

    def line(result):
        return json.dumps(result, ensure_ascii=False, default=str) + "\n"

    with open(run_dir / "replaced.jsonl", "a", encoding="utf-8") as output:
        output.writelines(line(r) for r in results if r["item"]["id"] in repeated)
    # Se escribe aparte y se renombra: una interrupción no deja la corrida a medias.
    updated = [repeated.get(r["item"]["id"], r) for r in results]
    temporary = results_path.with_suffix(".tmp")
    with open(temporary, "w", encoding="utf-8") as output:
        output.writelines(line(result) for result in updated)
    temporary.replace(results_path)
    report_not_evaluable(updated)


def report_not_evaluable(results):
    """Avisa al terminar qué preguntas hay que repetir."""

    reasons = not_evaluable_items(results)
    if reasons:
        print("No evaluables (repítelas con --repeat-not-evaluable): "
              + ", ".join(f"{item_id} ({reason})" for item_id, reason in reasons.items()))


def main():
    parser = argparse.ArgumentParser(description="Ejecuta las consultas de evaluación.")
    parser.add_argument("--run-id", required=True, help="Nombre de la ejecución (carpeta).")
    parser.add_argument("--queries", type=Path, default=DEFAULT_QUERIES)
    parser.add_argument("--ids", help="Ids o conversaciones separados por coma.")
    parser.add_argument("--categories", help="Categorías separadas por coma, p. ej. A,F,G.")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--repeat-not-evaluable", action="store_true",
                        help="Repite solo las preguntas que una falla externa dejó sin evaluar.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    run_dir = RUNS_DIR / args.run_id
    if args.repeat_not_evaluable:
        if not (run_dir / "results.jsonl").exists():
            sys.exit(f"No existe {run_dir / 'results.jsonl'}")
        rag.TURN_LOG_PATH = ""
        repeat_not_evaluable(run_dir)
        return
    run_dir.mkdir(parents=True, exist_ok=True)
    results_path = run_dir / "results.jsonl"
    metadata_path = run_dir / "run.json"
    if not metadata_path.exists():
        metadata_path.write_text(json.dumps(run_metadata(args.run_id, args.queries),
                                            ensure_ascii=False, indent=2) + "\n")

    # El registro de turnos de rag.py no se usa aquí: results.jsonl ya
    # contiene el registro completo y lo vincula con el ítem.
    rag.TURN_LOG_PATH = ""

    items = select_items(
        load_items(args.queries),
        ids=args.ids.split(",") if args.ids else None,
        categories=args.categories.split(",") if args.categories else None,
        limit=args.limit,
    )
    done = completed_ids(results_path)
    pending = [unit for unit in group_units(items)
               if not all(entry["id"] in done for entry in unit)]
    if any(entry["id"] in done for unit in pending for entry in unit):
        sys.exit(
            "Hay una conversación incompleta en results.jsonl. Elimina sus líneas "
            "o usa otro --run-id para repetirla completa."
        )

    total = sum(len(unit) for unit in pending)
    seconds = warm_up_concept_vectors() if pending else None
    if seconds is not None:
        print(f"Vectores de conceptos listos en {seconds} s")
    print(f"Ejecutando {total} preguntas ({len(done)} ya completadas) en {run_dir}")
    count = 0
    for unit in pending:
        results = list(run_unit(unit))
        with open(results_path, "a", encoding="utf-8") as output:
            for result in results:
                output.write(json.dumps(result, ensure_ascii=False, default=str) + "\n")
        for result in results:
            count += 1
            status = "error" if result["error"] else "ok"
            print(f"[{count}/{total}] {result['item']['id']} {status} "
                  f"({result['wall_seconds']} s)", flush=True)
    if results_path.exists():
        report_not_evaluable(load_items(results_path))


if __name__ == "__main__":
    main()
