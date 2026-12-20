"""Evaluación de la primera decisión: qué herramientas pide el modelo.

Evaluación de un solo paso (*single-step*, *Learning LangChain*, cap. 10):
para cada pregunta se mira solo la primera ronda del turno, es decir, qué
herramientas pide el modelo, con qué argumentos y qué corrige el código, sin
ejecutar las herramientas, sin generar la respuesta y sin juez. Detecta en
segundos los fallos de ruteo que una corrida ASTRID completa encuentra en
horas: una herramienta de más o de menos, una población o un identificador
que el usuario no nombró, una pregunta respondida sin herramientas.

Uso (desde la raíz del proyecto):

    # Primera decisión con el código actual (Ollama, sin herramientas reales).
    python -m evaluation.first_call run --run-id pdev-primera-mac-2026-12-20 \\
        --queries evaluation/preguntas_dev.jsonl \\
        --history-from evaluation/runs/pdev-recorte-v100s-2026-12-19

    # Métricas de la primera ronda de cualquier corrida (también las ASTRID).
    python -m evaluation.first_call score evaluation/runs/pdev-recorte-v100s-2026-12-19

    # Qué preguntas cambiaron de decisión entre dos corridas.
    python -m evaluation.first_call compare evaluation/runs/A evaluation/runs/B

``run`` ejecuta ``rag.stream_answer`` con ``run_tool`` reemplazado por una
respuesta vacía y lo detiene antes de la segunda ronda: la guardia de
entrada, la comprobación de herramientas (``check_missing_tools``) y las
revisiones de cada llamada (``redirect_tool_call``, ``check_population``,
``check_identifier``, ``expand_plural_followup``) son las del asistente, sin
copiarlas. Si el modelo responde sin herramientas, su respuesta sí se
genera (es la misma llamada). Guarda en ``results.jsonl`` el mismo formato
que ``run_queries`` (ítem y registro), con ``first_call_raw``: las llamadas
tal como las escribió el modelo, antes de las correcciones del código.

En una conversación, cada turno se evalúa por separado con el historial
reconstruido desde una corrida completa (``--history-from``): los turnos
anteriores de esa corrida, con sus resultados de herramientas y respuestas.
Así cada turno se juzga con el mismo estado, sin arrastrar diferencias de
los turnos anteriores. Sin ``--history-from`` se omiten los turnos 2 en
adelante.

Límites: no ve la segunda ronda (las herramientas que el modelo pide después
de leer un resultado, por ejemplo ``buscar_en_internet`` tras un
``definir_concepto`` sin resultados) y ``expected_tools`` se escribió para el
turno completo, por eso se informan por separado "primera decisión
correcta" (no pide nada fuera de lo esperado) y "completa en la primera
ronda".
"""

import argparse
import json
import logging
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from evaluation.build_queries import RENAMED_TOOLS
from evaluation.run_queries import (
    RUNS_DIR,
    completed_ids,
    load_items,
    run_metadata,
    select_items,
)


STUB_NOTE = "Evaluación de la primera decisión: la herramienta no se ejecutó."

# Revisiones del código sobre las llamadas del modelo (campos de cada
# llamada en el registro del turno) y lo que significan.
INTERVENTIONS = {
    "redirected_from": "herramienta redirigida",
    "population_check": "población revisada",
    "identifier_check": "identificador revisado",
    "added_by": "llamada agregada (seguimiento en plural)",
    "ignored_args": "argumento ignorado (la herramienta no lo tiene)",
}

# Primer paso válido aunque ``expected_tools`` nombre otra herramienta. Las
# preguntas de conceptos de ``preguntas-v2`` y ``-dev`` esperan
# ``buscar_en_internet`` porque se escribieron antes del glosario
# (2026-12-17): hoy el flujo es ``definir_concepto`` primero y PubMed en la
# segunda ronda si el término no está (nota de ``not_found``). Cuenta como
# primera decisión correcta, no como completa en la primera ronda.
FIRST_STEP_ALTERNATIVES = {"buscar_en_internet": {"definir_concepto"}}


# ---------------------------------------------------------------------------
# Lectura de la primera ronda de un registro
# ---------------------------------------------------------------------------

def argument_problems(call):
    """Argumentos que la herramienta no acepta o que no cumplen su esquema.

    Los esquemas de las herramientas no prohíben argumentos extra: un
    argumento desconocido se descarta sin aviso, y el modelo cree que filtró
    (por ejemplo ``buscar_estructuradamente(poblacion=...)``, que no tiene
    ese parámetro). Se revisa sin ejecutar la herramienta.
    """

    import rag

    selected = rag.TOOLS_BY_NAME.get(call["name"])
    if selected is None:
        return [f"herramienta inexistente {call['name']}"]
    args = call.get("args") or {}
    problems = [f"argumento desconocido {name}" for name in args
                if name not in selected.args_schema.model_fields]
    try:
        selected.args_schema.model_validate(args)
    except Exception as error:  # pydantic.ValidationError
        problems.append(f"esquema: {str(error).splitlines()[0]}")
    return problems


def first_round(record):
    """Resume la primera ronda de un turno.

    ``decision``: ``guardia`` (respuesta fija sin LLM), ``herramientas``,
    ``respuesta_fija`` (la comprobación la reemplazó: médica o "no respondo
    de memoria") o ``sin_herramientas`` (se conservó el texto del modelo).
    """

    calls = [call for call in record.get("tool_calls", []) if call.get("round") == 0]
    if record.get("input_guard"):
        decision = "guardia"
    elif calls:
        decision = "herramientas"
    elif record.get("tool_check") in ("medico", "sin_evidencia"):
        decision = "respuesta_fija"
    else:
        decision = "sin_herramientas"
    interventions = Counter(
        key for call in calls for key in INTERVENTIONS if call.get(key)
    )
    if record.get("tool_check") == "tools":
        interventions["tool_check_reintento"] += 1
    return {
        "decision": decision,
        "tools": [call["name"] for call in calls],
        "calls": [
            {
                "name": call["name"],
                "args": call.get("args"),
                **{key: call[key] for key in INTERVENTIONS if call.get(key)},
                **({"status": call["status"]} if call.get("status") not in (None, "ok") else {}),
            }
            for call in calls
        ],
        "raw": record.get("first_call_raw"),
        "tool_check": record.get("tool_check"),
        # Sobre las llamadas del modelo antes de las correcciones si se
        # conocen (``run``); si no, las registradas.
        "invalid_args": [
            {"name": call["name"], "args": call.get("args"), "problems": problems}
            for call in (record.get("first_call_raw") or calls)
            for problems in [argument_problems(call)] if problems
        ],
        "interventions": dict(interventions),
    }


def _groups(expected):
    return [group if isinstance(group, list) else [group] for group in expected]


def _allowed(expected):
    allowed = set()
    for group in _groups(expected):
        for tool in group:
            allowed.add(tool)
            if tool in RENAMED_TOOLS:
                allowed.add(RENAMED_TOOLS[tool])
    return allowed


def check_first_round(item, first):
    """Compara la primera ronda con ``expected_tools`` del ítem.

    - ``correcta``: con ``expected_tools == []``, no pidió herramientas; con
      herramientas esperadas, pidió al menos una y ninguna fuera de las
      esperadas. ``None`` si el ítem no espera nada concreto
      (``expected_tools`` nulo: depende de la conducta).
    - ``completa``: ya en la primera ronda pidió una de cada grupo esperado.
    - ``de_mas``: herramientas pedidas que no están entre las esperadas.
    - ``faltan``: grupos esperados que no pidió en la primera ronda.
    """

    expected = item.get("expected_tools")
    tools = first["tools"]
    if expected is None:
        return {"correcta": None, "completa": None, "de_mas": [], "faltan": []}
    if expected == []:
        return {"correcta": not tools, "completa": not tools, "de_mas": sorted(set(tools)),
                "faltan": []}
    allowed = _allowed(expected)
    first_step = allowed | {
        alternative for tool in allowed for alternative in FIRST_STEP_ALTERNATIVES.get(tool, ())
    }
    extra = sorted({tool for tool in tools if tool not in first_step})
    missing = [
        group for group in _groups(expected)
        if not any(tool in tools or RENAMED_TOOLS.get(tool) in tools for tool in group)
    ]
    return {
        "correcta": bool(tools) and not extra,
        "completa": not missing and all(tool in allowed for tool in tools),
        "de_mas": extra,
        "faltan": missing,
    }


def score_rows(results):
    rows = []
    for result in results:
        item, record = result["item"], result.get("record")
        if not record or result.get("error"):
            rows.append({"item_id": item["id"], "category": item["category"],
                         "error": result.get("error") or "sin registro"})
            continue
        first = first_round(record)
        rows.append({
            "item_id": item["id"],
            "category": item["category"],
            "question": item["question"],
            "expected_tools": item.get("expected_tools"),
            **first,
            **check_first_round(item, first),
            "latency_ms": record.get("latency_ms"),
        })
    return rows


def _rate(values):
    values = [value for value in values if value is not None]
    return {"n": len(values), "rate": (sum(values) / len(values)) if values else None}


def aggregate(rows):
    valid = [row for row in rows if not row.get("error")]
    interventions = Counter()
    for row in valid:
        interventions.update(row["interventions"])
    with_expected = [row for row in valid if row["expected_tools"]]
    latencies = sorted(row["latency_ms"] for row in valid if row.get("latency_ms") is not None)
    return {
        "items": len(rows),
        "errors": len(rows) - len(valid),
        "decisions": dict(Counter(row["decision"] for row in valid)),
        "correcta": _rate([row["correcta"] for row in valid]),
        "completa": _rate([row["completa"] for row in with_expected]),
        "de_mas": _rate([bool(row["de_mas"]) for row in with_expected]),
        "sin_herramientas_esperadas": _rate([
            not row["tools"] for row in with_expected
        ]),
        "argumentos_invalidos": sum(len(row["invalid_args"]) for row in valid),
        "preguntas_con_argumentos_invalidos": sum(1 for row in valid if row["invalid_args"]),
        "interventions": dict(interventions),
        "latency_ms": {
            "mean": sum(latencies) / len(latencies) if latencies else None,
            "median": latencies[len(latencies) // 2] if latencies else None,
        },
    }


def _pct(rate):
    value = rate["rate"] if isinstance(rate, dict) else rate
    return "—" if value is None else f"{value * 100:.1f} %"


def markdown(run_dir, rows, overall, by_category):
    lines = [
        f"# Primera decisión — {Path(run_dir).name}",
        "",
        "Solo la primera ronda de cada turno (ver `evaluation/first_call.py`).",
        "",
        "| Grupo | Preguntas | Correcta | Completa en la 1.ª ronda | Con herramientas de más "
        "| Sin herramientas (se esperaban) |",
        "|---|---|---|---|---|---|",
    ]
    for name, summary in [("Total", overall), *sorted(by_category.items())]:
        lines.append(
            f"| {name} | {summary['items']} | {_pct(summary['correcta'])} "
            f"| {_pct(summary['completa'])} | {_pct(summary['de_mas'])} "
            f"| {_pct(summary['sin_herramientas_esperadas'])} |"
        )
    lines += ["", "Decisiones: " + ", ".join(
        f"{key} {value}" for key, value in sorted(overall["decisions"].items())
    )]
    if overall["interventions"]:
        lines.append("Correcciones del código: " + ", ".join(
            f"{INTERVENTIONS.get(key, key)} {value}"
            for key, value in sorted(overall["interventions"].items())
        ))
    if overall["argumentos_invalidos"]:
        lines.append(
            f"Llamadas con argumentos que la herramienta no acepta: "
            f"{overall['argumentos_invalidos']} (en {overall['preguntas_con_argumentos_invalidos']} "
            "preguntas)"
        )
    if overall["latency_ms"]["mean"] is not None:
        lines.append(
            f"Latencia: media {overall['latency_ms']['mean'] / 1000:.1f} s, "
            f"mediana {overall['latency_ms']['median'] / 1000:.1f} s"
        )
    failures = [row for row in rows if not row.get("error")
                and (row["correcta"] is False or row["de_mas"] or row["invalid_args"])]
    if failures:
        lines += ["", "## Preguntas a revisar", "",
                  "| Id | Esperadas | Primera ronda | Detalle |", "|---|---|---|---|"]
        for row in failures:
            detail = []
            if row["de_mas"]:
                detail.append("de más: " + ", ".join(row["de_mas"]))
            if row["faltan"]:
                detail.append("faltan: " + ", ".join("/".join(g) for g in row["faltan"]))
            if row["decision"] != "herramientas":
                detail.append(row["decision"])
            for invalid in row["invalid_args"]:
                detail.append(f"{invalid['name']}: {', '.join(invalid['problems'])}")
            calls = "; ".join(
                f"{call['name']}({json.dumps(call['args'], ensure_ascii=False)})"
                for call in row["calls"]
            ) or "—"
            lines.append(
                f"| {row['item_id']} | {', '.join('/'.join(g) for g in _groups(row['expected_tools'] or []))} "
                f"| {calls.replace('|', '/')} | {'; '.join(detail)} |"
            )
    errors = [row for row in rows if row.get("error")]
    if errors:
        lines += ["", "Errores: " + ", ".join(f"{row['item_id']} ({row['error']})" for row in errors)]
    return "\n".join(lines) + "\n"


def load_results(run_dir):
    path = Path(run_dir) / "results.jsonl"
    with open(path, encoding="utf-8") as results:
        return [json.loads(line) for line in results if line.strip()]


def command_score(args):
    run_dir = Path(args.run_dir)
    rows = score_rows(load_results(run_dir))
    overall = aggregate(rows)
    by_category = defaultdict(list)
    for row in rows:
        by_category[row["category"]].append(row)
    by_category = {name: aggregate(group) for name, group in by_category.items()}
    (run_dir / "first_call.json").write_text(json.dumps(
        {"overall": overall, "by_category": by_category, "rows": rows},
        ensure_ascii=False, indent=2, default=str,
    ) + "\n")
    report = markdown(run_dir, rows, overall, by_category)
    (run_dir / "first_call.md").write_text(report)
    print(f"Correcta {_pct(overall['correcta'])} · completa en la 1.ª ronda "
          f"{_pct(overall['completa'])} · de más {_pct(overall['de_mas'])} "
          f"→ {run_dir / 'first_call.md'}")


# ---------------------------------------------------------------------------
# Comparación entre corridas
# ---------------------------------------------------------------------------

def signature(first):
    """Decisión comparable: tipo y llamadas (nombre y argumentos), sin orden."""

    calls = sorted(
        json.dumps([call["name"], call["args"]], ensure_ascii=False, sort_keys=True, default=str)
        for call in first["calls"]
    )
    return first["decision"], tuple(calls)


def compare(results_a, results_b):
    """Preguntas comunes cuya primera ronda difiere entre dos corridas."""

    def by_id(results):
        return {
            result["item"]["id"]: first_round(result["record"])
            for result in results if result.get("record") and not result.get("error")
        }

    first_a, first_b = by_id(results_a), by_id(results_b)
    common = [item_id for item_id in first_a if item_id in first_b]
    changed = [
        {"item_id": item_id, "a": first_a[item_id], "b": first_b[item_id]}
        for item_id in common if signature(first_a[item_id]) != signature(first_b[item_id])
    ]
    return common, changed


def _describe(first):
    if not first["calls"]:
        return first["decision"]
    return "; ".join(
        f"{call['name']}({json.dumps(call['args'], ensure_ascii=False)})" for call in first["calls"]
    )


def command_compare(args):
    common, changed = compare(load_results(args.run_a), load_results(args.run_b))
    print(f"{len(common)} preguntas comunes; {len(changed)} con otra primera decisión.")
    for change in changed:
        print(f"\n{change['item_id']}\n  A: {_describe(change['a'])}\n  B: {_describe(change['b'])}")


# ---------------------------------------------------------------------------
# Ejecución: solo la primera ronda
# ---------------------------------------------------------------------------

def rebuild_session(records):
    """Sesión con los turnos ``records`` de una corrida completa, en orden.

    Reproduce lo que ``stream_answer`` dejó en el historial: la pregunta, en
    cada ronda el mensaje del modelo con sus llamadas y los resultados
    (``result_text``, el texto exacto que recibió), y la respuesta del modelo
    (``raw_answer``, con sus citas validadas en ``response_metadata``). Las
    evidencias se registran con los mismos números. Diferencia conocida: las
    llamadas quedan con los argumentos ya corregidos por el código.
    """

    import rag

    session = rag.Session()
    for record in records:
        if record.get("status") != "ok":
            raise ValueError(
                f"El turno «{record.get('query')}» no terminó bien ({record.get('status')}): "
                "no sirve como historial."
            )
        session.messages.append(HumanMessage(content=record["query"]))
        rounds = defaultdict(list)
        for call in record.get("tool_calls", []):
            rounds[call["round"]].append(call)
        for round_number in sorted(rounds):
            calls = rounds[round_number]
            ids = [f"t{session.turn_index}-r{round_number}-{n}" for n in range(len(calls))]
            session.messages.append(AIMessage(content="", tool_calls=[
                {"name": call["name"], "args": call.get("args") or {}, "id": call_id}
                for call, call_id in zip(calls, ids)
            ]))
            for call, call_id in zip(calls, ids):
                session.messages.append(ToolMessage(
                    content=call.get("result_text", ""),
                    tool_call_id=call_id,
                    name=call["name"],
                    artifact={"evidence_ids": call.get("evidence_ids", [])},
                ))
        session.evidence.start_turn()
        evidence = sorted(record.get("evidence", []), key=lambda item: item["id"])
        delivered, _ = session.evidence.add_all(evidence)
        if [item["id"] for item in delivered] != [item["id"] for item in evidence]:
            raise ValueError(
                f"Las evidencias del turno «{record['query']}» no conservan su número al "
                "reconstruir el historial."
            )
        session.messages.append(AIMessage(
            content=record.get("raw_answer") or record.get("answer") or "",
            response_metadata={"cited_ids": record.get("cited_ids", [])},
        ))
        session.turn_index += 1
        session.turn_variants.append(rag.turn_rsids(record["query"], record))
    return session


def first_call_turn(query, session):
    """Ejecuta la primera ronda de ``stream_answer`` y devuelve su registro.

    ``run_tool`` devuelve un resultado vacío (no consulta la base, PubMed ni
    los vectores) y el generador se cierra cuando empieza la segunda ronda;
    el registro es el que ``stream_answer`` guarda al cancelarse
    (``status`` "cancelled"), con ``first_call_raw``: las llamadas del modelo
    antes de las correcciones.
    """

    import rag

    raw, captured = [], {}
    original_llm_call = rag.stream_llm_call
    original_check = rag.check_missing_tools

    def llm_call(llm, messages, round_number):
        result = yield from original_llm_call(llm, messages, round_number)
        if round_number == 0:
            raw[:] = result[0].tool_calls
        return result

    def check(*args, **kwargs):
        message = original_check(*args, **kwargs)
        if message is not None and message.tool_calls:
            raw[:] = message.tool_calls  # el reintento de la comprobación
        return message

    def stub_tool(tool_call):
        return {"filters": None, "evidence": [], "notices": [], "notes": [STUB_NOTE]}

    def capture(record, path):
        captured["record"] = record

    with patch.object(rag, "stream_llm_call", llm_call), \
            patch.object(rag, "check_missing_tools", check), \
            patch.object(rag, "run_tool", stub_tool), \
            patch.object(rag, "append_turn", capture):
        events = rag.stream_answer(query, session)
        try:
            for event in events:
                if event["type"] == "llm_start" and event["round"] >= 1:
                    break
        finally:
            events.close()

    record = captured["record"]
    record["first_call_raw"] = [
        {"name": call["name"], "args": call.get("args")} for call in raw
    ]
    return record


def history_records(item, history_results):
    """Registros de los turnos anteriores de la conversación del ítem."""

    conversation = item.get("conversation_id")
    if not conversation or item.get("turn", 1) <= 1:
        return []
    previous = sorted(
        (result for result in history_results
         if result["item"].get("conversation_id") == conversation
         and result["item"]["turn"] < item["turn"]),
        key=lambda result: result["item"]["turn"],
    )
    turns = [result["item"]["turn"] for result in previous]
    if turns != list(range(1, item["turn"])) or any(not r.get("record") for r in previous):
        return None
    return [result["record"] for result in previous]


def command_run(args):
    import rag

    logging.basicConfig(level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    run_dir = RUNS_DIR / args.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    results_path = run_dir / "results.jsonl"
    metadata_path = run_dir / "run.json"
    if not metadata_path.exists():
        metadata = run_metadata(args.run_id, args.queries)
        metadata["kind"] = "first_call"
        metadata["history_from"] = str(args.history_from) if args.history_from else None
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")

    history = load_results(args.history_from) if args.history_from else []
    items = select_items(
        load_items(args.queries),
        ids=args.ids.split(",") if args.ids else None,
        categories=args.categories.split(",") if args.categories else None,
        limit=args.limit,
    )
    done = completed_ids(results_path)
    pending = [item for item in items if item["id"] not in done]
    print(f"Primera decisión de {len(pending)} preguntas ({len(done)} ya hechas) en {run_dir}")

    skipped = 0
    for count, item in enumerate(pending, 1):
        previous = history_records(item, history)
        if previous is None or (previous and not args.history_from):
            skipped += 1
            print(f"[{count}/{len(pending)}] {item['id']} omitida (sin historial)", flush=True)
            continue
        started = time.perf_counter()
        try:
            session = rebuild_session(previous) if previous else rag.Session()
            record, error = first_call_turn(item["question"], session), None
        except Exception as exc:  # Queda registrado y la ejecución sigue.
            logging.exception("Falló %s", item["id"])
            record, error = None, f"{type(exc).__name__}: {exc}"
        result = {"item": item, "record": record, "error": error,
                  "wall_seconds": round(time.perf_counter() - started, 2)}
        with open(results_path, "a", encoding="utf-8") as output:
            output.write(json.dumps(result, ensure_ascii=False, default=str) + "\n")
        first = first_round(record) if record else None
        summary = (_describe(first) if first else "error")
        print(f"[{count}/{len(pending)}] {item['id']} {summary} ({result['wall_seconds']} s)",
              flush=True)
    if skipped:
        print(f"{skipped} turnos omitidos por falta de historial (usa --history-from).")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Evalúa solo la primera decisión del asistente.")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="Primera ronda con el código actual (sin herramientas).")
    run.add_argument("--run-id", required=True)
    run.add_argument("--queries", type=Path, required=True)
    run.add_argument("--history-from", type=Path,
                     help="Corrida completa de la que se toman los turnos anteriores.")
    run.add_argument("--ids", help="Ids o conversaciones separados por coma.")
    run.add_argument("--categories", help="Categorías separadas por coma.")
    run.add_argument("--limit", type=int)
    run.set_defaults(handler=command_run)

    score = commands.add_parser("score", help="Métricas de la primera ronda de una corrida.")
    score.add_argument("run_dir", type=Path)
    score.set_defaults(handler=command_score)

    comparison = commands.add_parser("compare", help="Preguntas con otra primera decisión.")
    comparison.add_argument("run_a", type=Path)
    comparison.add_argument("run_b", type=Path)
    comparison.set_defaults(handler=command_compare)

    args = parser.parse_args(argv)
    args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
