"""Mide la recuperación en preguntas de condiciones por concepto o en español.

Uso (desde la raíz del proyecto):

    python -m evaluation.run_queries --queries evaluation/condition_queries.jsonl --run-id <nombre>
    python -m evaluation.probe_conditions evaluation/runs/<nombre>

``evaluation/condition_queries.jsonl`` es un conjunto de desarrollo para la
base LOCAL: ``key_facts`` contiene los rsID que tienen en esa base una
condición equivalente a la pregunta (vacío en los controles negativos, cuya
condición no existe en la base). Sirve para decidir si hace falta una
búsqueda semántica de condiciones; no forma parte de la evaluación ASTRID.

Métricas por pregunta (solo evidencias de variantes de GenomIA):

- acierto: se recuperó al menos una variante esperada;
- cobertura: variantes esperadas recuperadas / esperadas;
- en la respuesta: variantes esperadas que la respuesta menciona;
- en los controles negativos, cualquier variante recuperada es un falso positivo.
"""

import argparse
import json
import re
import sys
from pathlib import Path

RS_PATTERN = re.compile(r"\brs\d+\b")


def retrieved_variants(record):
    found = set()
    for evidence in record.get("evidence", []):
        if evidence.get("source_type") == "genomia_variant":
            found.update(RS_PATTERN.findall(evidence.get("content", "")))
    return found


def condition_arguments(record):
    return [
        call["args"].get("condicion") or call["args"].get("consulta") or ""
        for call in record.get("tool_calls", [])
        if call["name"] == "buscar_estructuradamente"
    ]


def analyze(result):
    item, record = result["item"], result.get("record") or {}
    expected = set(item["key_facts"])
    retrieved = retrieved_variants(record)
    mentioned = set(RS_PATTERN.findall(record.get("answer") or ""))
    return {
        "id": item["id"],
        "kind": item["template"].removeprefix("condition_"),
        "question": item["question"],
        "arguments": condition_arguments(record),
        "tools": [call["name"] for call in record.get("tool_calls", [])],
        "expected": expected,
        "retrieved": retrieved,
        "hit": bool(expected & retrieved) if expected else not retrieved,
        "recall": len(expected & retrieved) / len(expected) if expected else None,
        "answer_recall": len(expected & mentioned) / len(expected) if expected else None,
        "error": result.get("error"),
    }


def summarize(rows):
    lines = [
        "| Id | Tipo | Argumento de condición | Acierto | Cobertura | En la respuesta | Recuperadas no esperadas |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        recall = "—" if row["recall"] is None else f"{row['recall']:.0%}"
        answer = "—" if row["answer_recall"] is None else f"{row['answer_recall']:.0%}"
        extra = ", ".join(sorted(row["retrieved"] - row["expected"])) or "—"
        arguments = "; ".join(row["arguments"]) or f"(sin búsqueda: {', '.join(row['tools']) or 'ninguna'})"
        lines.append(
            f"| {row['id']} | {row['kind']} | {arguments} | {'sí' if row['hit'] else 'NO'} "
            f"| {recall} | {answer} | {extra} |"
        )

    lines.append("")
    for kind in ("traduccion", "concepto", "negativo"):
        group = [row for row in rows if row["kind"] == kind]
        if not group:
            continue
        hits = sum(row["hit"] for row in group)
        summary = f"- {kind}: aciertos {hits}/{len(group)}"
        recalls = [row["recall"] for row in group if row["recall"] is not None]
        if recalls:
            summary += f", cobertura media {sum(recalls) / len(recalls):.0%}"
        lines.append(summary)
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args(argv)

    path = args.run_dir / "results.jsonl"
    if not path.exists():
        sys.exit(f"No existe {path}.")
    rows = [analyze(json.loads(line)) for line in path.read_text().splitlines() if line.strip()]
    rows.sort(key=lambda row: row["id"])
    text = summarize(rows)
    (args.run_dir / "probe.md").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
