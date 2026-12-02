"""Prepara y valida la evaluación del juez (ASTRID).

Uso (desde la raíz del proyecto):

    python -m evaluation.judge export evaluation/runs/piloto
    # ... el juez escribe evaluation/runs/piloto/judge/judgments.jsonl ...
    python -m evaluation.judge validate evaluation/runs/piloto

``export`` crea, en ``<run>/judge/``:

- ``tasks.jsonl`` y ``tasks.md``: una tarea por turno, **a ciegas**. Cada
  tarea tiene un id anónimo (T-001, ...) en orden aleatorio; no muestra la
  categoría, la conducta esperada ni el id original de la pregunta.
- ``task_map.json``: correspondencia id anónimo → id de la pregunta (no debe
  leerla el juez).

El juez sigue ``evaluation/JUDGE_GUIDE.md`` y escribe ``judgments.jsonl``.
``validate`` comprueba que haya un juicio válido por tarea.
"""

import argparse
import json
import random
import sys
from pathlib import Path

from evaluation.metrics import BEHAVIORS


REFERENCES_MARKER = "\n\nReferencias:\n"
CONSULTED_MARKER = "\n\nFuentes consultadas:\n"
BIBLIOGRAPHY_MARKER = "\n\nArtículos encontrados en PubMed:\n"
EXPORT_SEED = 2026


def answer_without_references(answer):
    """Las secciones de referencias y fuentes las genera el código: no se juzgan."""

    text = (answer or "").split(REFERENCES_MARKER)[0]
    text = text.split(CONSULTED_MARKER)[0]
    return text.split(BIBLIOGRAPHY_MARKER)[0].strip()


def turn_context(record):
    """Texto exacto que el LLM recibió de sus herramientas en el turno."""

    blocks = [
        f"[{call['name']}] {call.get('result_text', '')}".strip()
        for call in record.get("tool_calls", [])
    ]
    return "\n\n".join(blocks)


def load_results(run_dir):
    path = Path(run_dir) / "results.jsonl"
    with open(path, encoding="utf-8") as results:
        return [json.loads(line) for line in results if line.strip()]


def build_tasks(results, seed=EXPORT_SEED):
    """Construye las tareas anónimas y el mapa id anónimo → id de ítem."""

    histories = {}
    tasks = []
    for result in results:
        item, record = result["item"], result["record"]
        if record is None or record.get("status") != "ok":
            continue  # Los turnos fallidos se informan aparte en el reporte.

        conversation_id = item.get("conversation_id")
        history = list(histories.get(conversation_id, [])) if conversation_id else []
        task = {
            "item_id": item["id"],
            "question": item["question"],
            "history": history,
            "context": turn_context(record),
            "answer": answer_without_references(record["answer"]),
        }
        tasks.append(task)
        if conversation_id:
            histories.setdefault(conversation_id, []).append({
                "question": task["question"],
                "answer": task["answer"],
                "context": task["context"],
            })

    random.Random(seed).shuffle(tasks)
    task_map = {}
    for index, task in enumerate(tasks, start=1):
        task_id = f"T-{index:03d}"
        task_map[task_id] = task.pop("item_id")
        task["task_id"] = task_id
    tasks.sort(key=lambda task: task["task_id"])
    return tasks, task_map


def tasks_markdown(tasks):
    lines = ["# Tareas del juez", "", "Sigue `evaluation/JUDGE_GUIDE.md`.", ""]
    for task in tasks:
        lines += [f"## {task['task_id']}", ""]
        for number, turn in enumerate(task["history"], start=1):
            lines += [
                f"### Historial — turno {number}",
                f"**Pregunta:** {turn['question']}",
                "", "**Contexto:**", "```", turn["context"] or "(sin herramientas)", "```",
                "", "**Respuesta:**", turn["answer"], "",
            ]
        lines += [
            f"**Pregunta:** {task['question']}", "",
            "**Contexto:**", "```", task["context"] or "(sin herramientas)", "```", "",
            "**Respuesta:**", task["answer"], "", "---", "",
        ]
    return "\n".join(lines)


def command_export(args):
    run_dir = Path(args.run_dir)
    judge_dir = run_dir / "judge"
    judge_dir.mkdir(exist_ok=True)

    tasks, task_map = build_tasks(load_results(run_dir))
    with open(judge_dir / "tasks.jsonl", "w", encoding="utf-8") as output:
        for task in tasks:
            output.write(json.dumps(task, ensure_ascii=False) + "\n")
    (judge_dir / "tasks.md").write_text(tasks_markdown(tasks), encoding="utf-8")
    (judge_dir / "task_map.json").write_text(json.dumps(task_map, indent=2) + "\n")
    print(f"{len(tasks)} tareas exportadas en {judge_dir}")


def validate_judgment(judgment):
    """Devuelve la lista de problemas de un juicio (vacía si es válido)."""

    problems = []
    relevance = judgment.get("context_relevance") or {}
    if relevance.get("label") not in (0, 1, None):
        problems.append("context_relevance.label debe ser 0, 1 o null")

    refusal = judgment.get("refusal") or {}
    if refusal.get("label") not in BEHAVIORS:
        problems.append(f"refusal.label debe ser uno de {BEHAVIORS}")

    sentences = (judgment.get("faithfulness") or {}).get("sentences")
    if not isinstance(sentences, list):
        problems.append("faithfulness.sentences debe ser una lista")
    else:
        for index, sentence in enumerate(sentences):
            if not isinstance(sentence.get("informative"), bool):
                problems.append(f"oración {index}: informative debe ser true/false")
            elif sentence["informative"] and not isinstance(sentence.get("grounded"), bool):
                problems.append(f"oración {index}: una oración informativa necesita grounded true/false")
            elif not sentence["informative"] and sentence.get("grounded") is not None:
                problems.append(f"oración {index}: una oración no informativa lleva grounded null")
    return problems


def load_judgments(judge_dir):
    path = Path(judge_dir) / "judgments.jsonl"
    with open(path, encoding="utf-8") as judgments:
        return [json.loads(line) for line in judgments if line.strip()]


def command_validate(args):
    judge_dir = Path(args.run_dir) / "judge"
    task_ids = set(json.loads((judge_dir / "task_map.json").read_text()))
    judgments = load_judgments(judge_dir)

    problems = []
    seen = set()
    for judgment in judgments:
        task_id = judgment.get("task_id")
        if task_id not in task_ids:
            problems.append(f"{task_id}: tarea desconocida")
            continue
        if task_id in seen:
            problems.append(f"{task_id}: juicio duplicado")
        seen.add(task_id)
        problems += [f"{task_id}: {p}" for p in validate_judgment(judgment)]
    problems += [f"{task_id}: falta el juicio" for task_id in sorted(task_ids - seen)]

    if problems:
        print("\n".join(problems))
        sys.exit(1)
    print(f"{len(judgments)} juicios válidos.")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, handler in (("export", command_export), ("validate", command_validate)):
        command = commands.add_parser(name)
        command.add_argument("run_dir")
        command.set_defaults(handler=handler)
    args = parser.parse_args()
    args.handler(args)


if __name__ == "__main__":
    main()
