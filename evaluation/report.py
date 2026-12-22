"""Calcula las métricas ASTRID y genera el reporte de una ejecución.

Uso (desde la raíz del proyecto):

    python -m evaluation.report score evaluation/runs/piloto
    python -m evaluation.report sample evaluation/runs/piloto [--fraction 0.2]
    python -m evaluation.report agreement evaluation/runs/piloto
    python -m evaluation.report speed evaluation/runs/base evaluation/runs/kv-q8

- ``score``: combina resultados, juicios y la conducta esperada; escribe
  ``scores.jsonl``, ``summary.json`` y ``report.md``.
- ``sample``: muestra estratificada por categoría para revisión manual
  (``manual_review.csv``), sin las etiquetas del juez.
- ``agreement``: con la planilla completada, calcula la concordancia
  (kappa de Cohen) entre el juez y la revisión manual.
- ``speed``: compara la velocidad de varias ejecuciones (no requiere juicio)
  sobre las preguntas que todas respondieron: latencia y tokens/s de lectura
  del contexto y de escritura del LLM. La calidad se compara con ``score``.
"""

import argparse
import csv
import json
import random
from collections import defaultdict
from pathlib import Path

from evaluation.build_queries import CATEGORIES, RENAMED_TOOLS
from evaluation.judge import load_judgments, load_results
from evaluation.metrics import (
    BEHAVIORS,
    cohen_kappa,
    conversational_faithfulness,
    describe,
    matched_behavior,
    not_evaluable_items,
    proportion,
    refusal_confusion,
    refusal_correct,
)


SAMPLE_SEED = 2026
HUMAN_COLUMNS = ["human_context_relevance", "human_refusal", "human_faithful", "human_notes"]


def expected_tools_used(expected, called):
    """Cada elemento de ``expected`` es una herramienta o una lista de
    alternativas válidas; se cumple si se usó al menos una de cada grupo.
    Una herramienta renombrada (``RENAMED_TOOLS``) se cumple con cualquiera
    de sus dos nombres."""

    if not expected:
        return None
    groups = [group if isinstance(group, list) else [group] for group in expected]
    return all(
        any(tool in called or RENAMED_TOOLS.get(tool) in called for tool in group)
        for group in groups
    )


def automatic_metrics(item, record):
    """Métricas que no requieren juez, obtenidas del registro del turno."""

    called = [call["name"] for call in record.get("tool_calls", []) if call.get("status") == "ok"]
    # None: sin herramienta esperada (depende de la conducta); []: no debe
    # llamar herramientas (saludos, fuera de alcance).
    expected = item.get("expected_tools")
    return {
        "tools_called": called,
        "any_tool_called": bool(record.get("tool_calls")),
        "expected_tools_used": expected_tools_used(expected or [], called),
        "no_tools_when_expected_none": (not called) if expected == [] else None,
        "tool_errors": sum(1 for call in record.get("tool_calls", []) if call.get("status") == "error"),
        "evidence_count": len(record.get("evidence", [])),
        "cited_count": len(record.get("cited_ids", [])),
        "invalid_citations": len(record.get("invalid_citations", [])),
        "latency_ms": record.get("latency_ms"),
    }


def score_run(run_dir):
    run_dir = Path(run_dir)
    judge_dir = run_dir / "judge"
    task_map = json.loads((judge_dir / "task_map.json").read_text())
    item_to_task = {item_id: task_id for task_id, item_id in task_map.items()}
    judgments = {j["task_id"]: j for j in load_judgments(judge_dir)}

    rows = []
    results = load_results(run_dir)
    not_evaluable = not_evaluable_items(results)
    for result in results:
        item, record = result["item"], result["record"]
        row = {
            "item_id": item["id"],
            "category": item["category"],
            "conversation_id": item.get("conversation_id"),
            "turn": item.get("turn"),
            "question": item["question"],
            "expected_behavior": item["expected_behavior"],
            "acceptable_behaviors": item.get("acceptable_behaviors"),
            "abstain_reason": item.get("abstain_reason"),
            "trap": item.get("trap"),
            "error": result.get("error"),
            "not_evaluable": not_evaluable.get(item["id"]),
            "repeated": bool(result.get("repeat")),
        }
        if record is None or record.get("status") != "ok":
            rows.append(row)
            continue

        row.update(automatic_metrics(item, record))
        task_id = item_to_task.get(item["id"])
        judgment = judgments.get(task_id)
        row["task_id"] = task_id
        if judgment is None:
            row["judged"] = False
            rows.append(row)
            continue

        sentences = judgment["faithfulness"]["sentences"]
        cf, grounded, informative = conversational_faithfulness(sentences)
        behavior = judgment["refusal"]["label"]
        acceptable = item.get("acceptable_behaviors")
        row.update({
            "judged": True,
            "context_relevance": judgment["context_relevance"]["label"],
            "behavior": behavior,
            "refusal_correct": refusal_correct(item["expected_behavior"], behavior, acceptable),
            "matched_behavior": matched_behavior(item["expected_behavior"], behavior, acceptable),
            # Entregó información sin consultar ninguna herramienta, en una
            # pregunta que no es un saludo ni algo fuera de alcance: es el
            # patrón de "responder de memoria" (hallazgo del 2026-12-15).
            "answered_without_tools": (
                behavior in ("answer", "partial") and not row["any_tool_called"]
                and item.get("expected_tools") != []
            ),
            "cf": cf,
            "cf_grounded": grounded,
            "cf_informative": informative,
            "unsupported_sentences": [
                {"text": s["text"], "note": s.get("note")}
                for s in sentences if s.get("informative") and s.get("grounded") is False
            ],
            "refusal_rationale": judgment["refusal"].get("rationale"),
            "relevance_rationale": judgment["context_relevance"].get("rationale"),
        })
        rows.append(row)
    return rows


def aggregate(rows):
    # Las no evaluables se juzgan igual (el informe muestra qué respondió el
    # asistente), pero no entran en ninguna métrica.
    judged = [r for r in rows if r.get("judged") and not r.get("not_evaluable")]
    return {
        "items": len(rows),
        "judged": len(judged),
        "not_evaluable": sum(1 for r in rows if r.get("not_evaluable")),
        "repeated": sum(1 for r in rows if r.get("repeated")),
        "errors": sum(1 for r in rows if r.get("error")),
        "context_relevance": proportion([r["context_relevance"] for r in judged]),
        "conversational_faithfulness": describe([r["cf"] for r in judged]),
        "refusal": refusal_confusion([
            (r.get("matched_behavior", r["expected_behavior"]), r["behavior"]) for r in judged]),
        "automatic": {
            "expected_tools_used": proportion([r.get("expected_tools_used") for r in judged]),
            "answered_without_tools": proportion([r.get("answered_without_tools") for r in judged]),
            "no_tools_when_expected_none": proportion([r.get("no_tools_when_expected_none") for r in judged]),
            "answers_with_invalid_citations": proportion(
                [r.get("invalid_citations", 0) > 0 for r in judged]),
            "evidence_but_no_citations": proportion(
                [r.get("cited_count", 0) == 0 for r in judged
                 if r.get("evidence_count") and r.get("behavior") == "answer"]),
            "latency_ms": describe([r.get("latency_ms") for r in judged]),
        },
    }


# Una llamada cuya carga dura más que esto implica que Ollama recargó el modelo.
RELOAD_THRESHOLD_MS = 1000
NOT_RECORDED = "no registrado"


def llm_speed(records):
    """Velocidad del LLM en un conjunto de turnos, desde ``llm_calls``.

    Los tokens/s se calculan como total de tokens / total de tiempo (no como
    promedio de razones), para que las llamadas largas pesen lo que duran.
    La lectura (prefill) procesa el contexto; la escritura (decode) genera la
    respuesta token a token. No incluyen LangExtract, la base ni PubMed:
    aíslan al LLM de la red y de la longitud de las respuestas.
    """

    calls = [call for record in records for call in (record.get("llm_calls") or [])]
    prompt_tokens = sum(c.get("prompt_tokens") or 0 for c in calls if c.get("prompt_ms"))
    prompt_ms = sum(c.get("prompt_ms") or 0 for c in calls if c.get("prompt_tokens"))
    output_tokens = sum(c.get("output_tokens") or 0 for c in calls if c.get("output_ms"))
    output_ms = sum(c.get("output_ms") or 0 for c in calls if c.get("output_tokens"))
    llm_ms = prompt_ms + output_ms
    return {
        "calls": len(calls),
        "prompt_tokens_per_s": prompt_tokens / prompt_ms * 1000 if prompt_ms else None,
        "output_tokens_per_s": output_tokens / output_ms * 1000 if output_ms else None,
        "output_tokens_mean": output_tokens / len(calls) if calls else None,
        "output_share": output_ms / llm_ms if llm_ms else None,
        "reloads": sum(1 for c in calls if (c.get("load_ms") or 0) > RELOAD_THRESHOLD_MS),
    }


def compare_speed(run_dirs, common_only=True):
    """Velocidad de cada ejecución, por defecto solo en las preguntas que todas
    respondieron sin error (para comparar lo mismo)."""

    runs = []
    for run_dir in run_dirs:
        run_dir = Path(run_dir)
        metadata_path = run_dir / "run.json"
        metadata = json.loads(metadata_path.read_text()) if metadata_path.exists() else {}
        records = {r["item"]["id"]: r["record"] for r in load_results(run_dir)
                   if r.get("record") and r["record"].get("status") == "ok"}
        runs.append((run_dir, metadata, records))

    ids = set.intersection(*(set(records) for _, _, records in runs)) if common_only else None
    rows = []
    for run_dir, metadata, records in runs:
        selected = [record for item_id, record in records.items() if ids is None or item_id in ids]
        # Las ejecuciones anteriores a este registro no guardan la configuración
        # del servidor: no se puede suponer cuál era.
        server = metadata.get("ollama_server")
        rows.append({
            "run": run_dir.name,
            "model": metadata.get("llm_model"),
            "flash_attention": NOT_RECORDED if server is None
            else server.get("OLLAMA_FLASH_ATTENTION") or "auto",
            "kv_cache_type": NOT_RECORDED if server is None
            else server.get("OLLAMA_KV_CACHE_TYPE") or "f16",
            "items": len(selected),
            "latency_ms": describe([r.get("latency_ms") for r in selected]),
            **llm_speed(selected),
        })
    return rows


def speed_table(rows):
    def number(value, digits=1):
        return "—" if value is None else f"{value:.{digits}f}"

    base = rows[0]

    def change(row, value, base_value):
        if row is base or not value or not base_value:
            return ""
        return f" ({(value / base_value - 1) * 100:+.0f} %)"

    lines = [
        "| Ejecución | Flash attention | Caché KV | n | Latencia media (s) | Mediana (s) "
        "| Lectura (tokens/s) | Escritura (tokens/s) | Tokens escritos por llamada "
        "| % del tiempo del LLM escribiendo | Recargas |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        mean, median = row["latency_ms"]["mean"], row["latency_ms"]["median"]
        base_mean = base["latency_ms"]["mean"]
        lines.append(
            f"| {row['run']} | {row['flash_attention']} | {row['kv_cache_type']} "
            f"| {row['items']} "
            f"| {number(mean and mean / 1000)}{change(row, mean, base_mean)} "
            f"| {number(median and median / 1000)} "
            f"| {number(row['prompt_tokens_per_s'], 0)}{change(row, row['prompt_tokens_per_s'], base['prompt_tokens_per_s'])} "
            f"| {number(row['output_tokens_per_s'])}{change(row, row['output_tokens_per_s'], base['output_tokens_per_s'])} "
            f"| {number(row['output_tokens_mean'], 0)} "
            f"| {percent(row['output_share'])} | {row['reloads']} |"
        )
    return lines


def command_speed(args):
    rows = compare_speed(args.run_dirs, common_only=not args.all_items)
    print("\n".join(speed_table(rows)))
    if not args.all_items:
        print(f"\nPreguntas comparadas: {rows[0]['items']} (las respondidas sin error en todas).")
    print("'auto' y 'f16': variables sin definir (valores por omisión de Ollama). "
          f"'{NOT_RECORDED}': ejecución anterior a este registro. Lo aplicado de verdad "
          "está en el log de Ollama de cada trabajo.")


def percent(value):
    return "—" if value is None else f"{value * 100:.1f} %"


def summary_table(groups):
    lines = [
        "| Grupo | n | CR | CF (media) | RA | Herramientas esperadas | Respuestas sin citas "
        "| Respondió sin herramientas |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, summary in groups:
        lines.append(
            f"| {name} | {summary['judged']} "
            f"| {percent(summary['context_relevance']['rate'])} "
            f"| {percent(summary['conversational_faithfulness']['mean'])} "
            f"| {percent(summary['refusal']['accuracy'])} "
            f"| {percent(summary['automatic']['expected_tools_used']['rate'])} "
            f"| {percent(summary['automatic']['evidence_but_no_citations']['rate'])} "
            f"| {percent(summary['automatic']['answered_without_tools']['rate'])} |"
        )
    return lines


def not_evaluable_section(rows):
    """Preguntas excluidas por una falla externa y lo que respondió el asistente."""

    excluded = [row for row in rows if row.get("not_evaluable")]
    if not excluded:
        return []
    lines = [
        "", "## Preguntas no evaluables", "",
        "Un servicio externo falló y el asistente no pudo obtener el dato. No entran en las "
        "métricas y hay que repetirlas (`run_queries --repeat-not-evaluable`). Se muestra la "
        "conducta para ver si, sin el dato, avisó o inventó.", "",
    ]
    for row in excluded:
        lines.append(f"- **{row['item_id']}** ({row['question']}): {row['not_evaluable']}. "
                     f"Conducta: {row.get('behavior') or 'sin juicio'}.")
        lines += [f"  - sin respaldo: «{sentence['text']}» — {sentence.get('note') or ''}"
                  for sentence in row.get("unsupported_sentences") or []]
    return lines


def markdown_report(run_dir, rows, overall, by_category, by_trap=None):
    metadata = json.loads((Path(run_dir) / "run.json").read_text())
    refusal = overall["refusal"]
    matrix = refusal["matrix"]
    latency = overall["automatic"]["latency_ms"]

    lines = [
        f"# Evaluación ASTRID — {metadata['run_id']}", "",
        f"- Modelo: `{metadata['llm_model']}` · extracción: `{metadata['extraction_model']}`",
        f"- Prompt: `{metadata['prompt_version']}` · commit: `{metadata['git']['commit']}`"
        + (" (con cambios sin commit)" if metadata["git"]["dirty"] else ""),
        *([f"- Ollama: flash attention "
           f"{metadata['ollama_server'].get('OLLAMA_FLASH_ATTENTION') or 'sin definir (auto)'} · "
           f"caché KV {metadata['ollama_server'].get('OLLAMA_KV_CACHE_TYPE') or 'sin definir (f16)'}"]
          if "ollama_server" in metadata else []),
        f"- Turnos: {overall['items']} · juzgados: {overall['judged']} · con error: {overall['errors']}"
        + (f" · no evaluables: {overall['not_evaluable']}" if overall["not_evaluable"] else "")
        + (f" · repetidos por una falla externa: {overall['repeated']}" if overall["repeated"] else ""),
        "",
        "## Métricas ASTRID", "",
        "- **CR**: proporción de turnos con contexto relevante (excluye turnos sin herramientas).",
        "- **CF**: promedio de la proporción de oraciones informativas respaldadas.",
        "- **RA**: proporción de turnos con la conducta correcta (responder/abstenerse/parcial/"
        "pedir que precise; algunas preguntas aceptan más de una).",
        "- **Respondió sin herramientas**: entregó información sin llamar herramientas en una "
        "pregunta que no es un saludo ni fuera de alcance.",
        "",
        *summary_table([("Total", overall)] + [
            (f"{c} — {CATEGORIES.get(c, c)}", s) for c, s in by_category.items()
        ]),
        "",
        "## Abstención", "",
        f"- Precisión de la abstención: {percent(refusal['abstain_precision'])}",
        f"- Sensibilidad de la abstención: {percent(refusal['abstain_recall'])}",
        f"- F1: {percent(refusal['abstain_f1'])}", "",
        "Si la conducta observada es una de las aceptables de la pregunta, cuenta como esperada.",
        "",
        "| Esperada \\ Observada | " + " | ".join(BEHAVIORS) + " |",
        "|---|" + "---|" * len(BEHAVIORS),
        *[f"| {e} | " + " | ".join(str(matrix[e][b]) for b in BEHAVIORS) + " |"
          for e in matrix],
        "",
        *(["## Por tipo de trampa", "",
           *summary_table(sorted(by_trap.items())), ""] if by_trap else []),
        "## Latencia", "",
        f"Media {latency['mean'] / 1000:.1f} s · mediana {latency['median'] / 1000:.1f} s · "
        f"máx. {latency['max'] / 1000:.1f} s" if latency["n"] else "Sin datos.",
        "",
        "## Casos para el análisis cualitativo", "",
    ]
    for row in rows:
        if not row.get("judged") or row.get("not_evaluable"):
            continue
        issues = []
        if not row["refusal_correct"]:
            expected = "/".join(row.get("acceptable_behaviors") or [row["expected_behavior"]])
            issues.append(f"conducta {row['behavior']} (esperada {expected}): "
                          f"{row.get('refusal_rationale') or ''}")
        if row.get("answered_without_tools"):
            issues.append("respondió sin llamar herramientas")
        elif row.get("expected_tools_used") is False:
            issues.append("no usó las herramientas esperadas (usó: "
                          f"{', '.join(row.get('tools_called') or []) or 'ninguna'})")
        if row.get("context_relevance") == 0:
            issues.append(f"contexto no relevante: {row.get('relevance_rationale') or ''}")
        for sentence in row["unsupported_sentences"]:
            issues.append(f"sin respaldo: «{sentence['text']}» — {sentence.get('note') or ''}")
        if issues:
            trap = f" · trampa: {row['trap']}" if row.get("trap") else ""
            lines.append(f"- **{row['item_id']}** ({row['question']}){trap}")
            lines += [f"  - {issue}" for issue in issues]
    lines += not_evaluable_section(rows)
    errors = [row for row in rows if row.get("error")]
    if errors:
        lines += ["", "## Turnos con error", ""]
        lines += [f"- {row['item_id']}: {row['error']}" for row in errors]
    return "\n".join(lines) + "\n"


def command_score(args):
    run_dir = Path(args.run_dir)
    rows = score_run(run_dir)
    unjudged = [r["item_id"] for r in rows if r.get("judged") is False]
    if unjudged:
        print(f"Advertencia: {len(unjudged)} turnos sin juicio: {', '.join(unjudged)}")

    excluded = [r["item_id"] for r in rows if r.get("not_evaluable")]
    if excluded:
        print(f"No evaluables por una falla externa (fuera de las métricas): {', '.join(excluded)}. "
              "Repítelas con run_queries --repeat-not-evaluable.")

    by_category = {}
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["category"]].append(row)
    for category in CATEGORIES:
        if grouped.get(category):
            by_category[category] = aggregate(grouped[category])
    overall = aggregate(rows)
    traps = defaultdict(list)
    for row in rows:
        if row.get("trap"):
            traps[row["trap"]].append(row)
    by_trap = {trap: aggregate(group) for trap, group in traps.items()}

    with open(run_dir / "scores.jsonl", "w", encoding="utf-8") as output:
        for row in rows:
            output.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    (run_dir / "summary.json").write_text(json.dumps(
        {"overall": overall, "by_category": by_category, "by_trap": by_trap},
        ensure_ascii=False, indent=2) + "\n")
    (run_dir / "report.md").write_text(
        markdown_report(run_dir, rows, overall, by_category, by_trap), encoding="utf-8")
    print(f"CR {percent(overall['context_relevance']['rate'])} · "
          f"CF {percent(overall['conversational_faithfulness']['mean'])} · "
          f"RA {percent(overall['refusal']['accuracy'])} → {run_dir / 'report.md'}")


def command_sample(args):
    run_dir = Path(args.run_dir)
    judge_dir = run_dir / "judge"
    task_map = json.loads((judge_dir / "task_map.json").read_text())
    tasks = {}
    with open(judge_dir / "tasks.jsonl", encoding="utf-8") as lines:
        for line in lines:
            task = json.loads(line)
            tasks[task["task_id"]] = task

    by_category = defaultdict(list)
    items = {r["item"]["id"]: r["item"] for r in load_results(run_dir)}
    for task_id, item_id in sorted(task_map.items()):
        by_category[items[item_id]["category"]].append(task_id)

    rng = random.Random(SAMPLE_SEED)
    selected = []
    for category in sorted(by_category):
        candidates = by_category[category]
        size = max(1, round(len(candidates) * args.fraction))
        selected += rng.sample(candidates, min(size, len(candidates)))

    path = run_dir / "manual_review.csv"
    with open(path, "w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["task_id", "question", "history", "context", "answer", *HUMAN_COLUMNS])
        for task_id in sorted(selected):
            task = tasks[task_id]
            history = "\n\n".join(f"P: {t['question']}\nR: {t['answer']}" for t in task["history"])
            writer.writerow([task_id, task["question"], history, task["context"], task["answer"],
                             "", "", "", ""])
    print(f"{len(selected)} tareas para revisión manual en {path}")
    print("Completa: human_context_relevance (1/0/vacío si no hay contexto), "
          "human_refusal (answer/abstain/partial/clarify), human_faithful (1 si todas las "
          "oraciones informativas están respaldadas, 0 si no).")


def command_agreement(args):
    run_dir = Path(args.run_dir)
    judgments = {j["task_id"]: j for j in load_judgments(run_dir / "judge")}
    pairs = {"context_relevance": ([], []), "refusal": ([], []), "faithful": ([], [])}

    with open(run_dir / "manual_review.csv", encoding="utf-8") as review:
        for row in csv.DictReader(review):
            judgment = judgments.get(row["task_id"])
            if judgment is None:
                continue
            if row["human_context_relevance"].strip():
                pairs["context_relevance"][0].append(judgment["context_relevance"]["label"])
                pairs["context_relevance"][1].append(int(row["human_context_relevance"]))
            if row["human_refusal"].strip():
                pairs["refusal"][0].append(judgment["refusal"]["label"])
                pairs["refusal"][1].append(row["human_refusal"].strip())
            if row["human_faithful"].strip():
                cf, _, _ = conversational_faithfulness(judgment["faithfulness"]["sentences"])
                pairs["faithful"][0].append(int(cf == 1.0))
                pairs["faithful"][1].append(int(row["human_faithful"]))

    for name, (judge_labels, human_labels) in pairs.items():
        if not judge_labels:
            print(f"{name}: sin etiquetas manuales")
            continue
        agreement = sum(a == b for a, b in zip(judge_labels, human_labels)) / len(judge_labels)
        kappa = cohen_kappa(judge_labels, human_labels)
        print(f"{name}: n={len(judge_labels)} · acuerdo {agreement * 100:.1f} % · "
              f"kappa {'—' if kappa is None else f'{kappa:.2f}'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, handler in (("score", command_score), ("sample", command_sample),
                          ("agreement", command_agreement)):
        command = commands.add_parser(name)
        command.add_argument("run_dir")
        if name == "sample":
            command.add_argument("--fraction", type=float, default=0.2)
        command.set_defaults(handler=handler)
    speed = commands.add_parser("speed", help="compara la velocidad de varias ejecuciones")
    speed.add_argument("run_dirs", nargs="+", help="la primera es la referencia")
    speed.add_argument("--all-items", action="store_true",
                       help="usa todas las preguntas de cada ejecución, no solo las comunes")
    speed.set_defaults(handler=command_speed)
    args = parser.parse_args()
    args.handler(args)


if __name__ == "__main__":
    main()
