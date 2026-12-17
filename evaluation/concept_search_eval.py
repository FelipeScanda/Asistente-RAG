"""Mide la búsqueda de conceptos con pares frase → término (etapa 3).

Uso (desde la raíz del proyecto, con Ollama y los modelos descargados):

    python -m evaluation.concept_search_eval check
    python -m evaluation.concept_search_eval run --run-id concept-search-<fecha> \\
        --models nomic-embed-text bge-m3

**Pares** (``evaluation/concept_pairs.jsonl``, escritos desde los glosarios,
no desde las preguntas de evaluación del asistente):

- 54 términos sorteados con semilla fija (``sample_terms``): 30 del NHGRI,
  15 tipos de variante de SO (los de ``seeds/so_variant_terms.json``) y 9
  de ClinVar. Por término, tres frases como las podría mandar el modelo:
  nombre en español informal (``es``), paráfrasis en español (``desc``) y
  otra forma en inglés (``en``). ``accept`` lista los términos aceptados: el
  sorteado y el mismo concepto en otra fuente (intron de SO e Intron del
  NHGRI).
- 37 negativos: conceptos que ningún glosario define (recursos como
  GRCh38 o gnomAD, conceptos vecinos como desequilibrio de ligamiento,
  temas clínicos y ajenos). Lo correcto es "no encontré".
- ``split``: la primera mitad de cada sorteo es ``dev`` y la segunda
  ``test`` (por término, para que sus tres frases queden juntas); los
  negativos se alternan. El umbral y el margen se eligen solo con ``dev``;
  ``test`` informa el resultado con esos valores.

**Resultado de cada par.** Positivos: ``correct`` (encontrado y es un término
aceptado), ``ambiguous_ok`` (candidatos y uno es aceptado), ``ambiguous_wrong``,
``wrong`` (encontrado pero es otro concepto: el error dañino, una definición
citada de otro concepto) y ``missed``. Negativos: ``rejected`` (correcto),
``false_positive`` (encontró algo: dañino) y ``false_ambiguous``.

**Regla de calibración** (solo con los pares de ``dev`` que llegan al paso
vectorial, lo único que depende del umbral; los errores léxicos se informan
aparte y se corrigen en el código). Entre las combinaciones de umbral y
margen se exigen dos condiciones:

1. precisión de lo encontrado (correct / (correct + wrong + false_positive))
   de al menos ``MIN_FOUND_PRECISION``;
2. negativos rechazados (``rejected``; un ``false_ambiguous`` también
   muestra definiciones de otros conceptos y cuenta como fallo) de al menos
   ``MIN_REJECTION``.

Entre las que cumplen, la de mayor ``score`` = correct + 0,5 × ambiguous_ok
(una lista de candidatos ayuda, pero menos que la respuesta correcta); en
empate, el umbral más alto y el margen más bajo (lo más conservador). Si
ninguna cumple, la que más se acerca (mínimo de las dos tasas).

Historia (2026-12-17): la primera versión exigía la precisión sobre todos
los pares de ``dev`` (con errores léxicos ningún umbral la cumplía); la
segunda maximizaba correct + ambiguous_ok sin exigir rechazo de negativos,
y con embeddinggemma eligió umbral 0,32 y margen 0,08: casi todo salía
ambiguo (útil 96 %, correcto 46 %, negativos rechazados 44 %). Las dos se
corrigieron después de ver ``test``: esa mitad ya no es totalmente a ciegas.

Los pasos léxicos no dependen del umbral: el ranking vectorial se calcula una
vez por frase y la calibración recalcula solo la decisión (``decide``).
"""

import argparse
import json
import math
import random
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

from concept_search import ConceptIndex, default_embedder, load_concept_glossary
from config import CONCEPT_VECTORS_DIR, SO_GLOSSARY_PATH


ROOT = Path(__file__).resolve().parent.parent
PAIRS_PATH = ROOT / "evaluation" / "concept_pairs.jsonl"
RUNS_DIR = ROOT / "evaluation" / "runs"

SAMPLE_SEED = 20261217
SAMPLE_SIZES = {"NHGRI": 30, "SO": 15, "ClinVar": 9}
MIN_FOUND_PRECISION = 0.90
MIN_REJECTION = 0.90
AMBIGUOUS_WEIGHT = 0.5
THRESHOLDS = [round(0.30 + step / 100, 2) for step in range(0, 66)]   # 0,30 … 0,95
MARGINS = [0.0, 0.01, 0.02, 0.03, 0.05, 0.08]
RANKING_LIMIT = 10
KINDS = ("es", "desc", "en", "negative")
# Valores provisionales de la etapa 2 (antes de calibrar), para comparar.
PROVISIONAL = (0.70, 0.03)


# --- Pares -------------------------------------------------------------------

def sample_terms(glossary, so_variant_ids, seed=SAMPLE_SEED, sizes=SAMPLE_SIZES):
    """Sorteo de los términos de los pares: {fuente: [ids en orden de sorteo]}."""

    ids = {term["id"] for term in glossary["terms"]}
    pools = {
        "NHGRI": sorted(term["id"] for term in glossary["terms"] if term["source"] == "NHGRI"),
        "SO": sorted(term_id for term_id in so_variant_ids if term_id in ids),
        "ClinVar": sorted(term["id"] for term in glossary["terms"] if term["source"] == "ClinVar"),
    }
    rng = random.Random(seed)
    return {source: rng.sample(pools[source], sizes[source]) for source in ("NHGRI", "SO", "ClinVar")}


def load_pairs(path=PAIRS_PATH):
    with open(path, encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


def check_pairs(pairs, glossary, so_variant_ids):
    """Errores del archivo de pares (lista vacía si está bien)."""

    errors = []
    ids = {term["id"] for term in glossary["terms"]}
    sample = sample_terms(glossary, so_variant_ids)
    expected_split = {}
    for source, terms in sample.items():
        for position, term_id in enumerate(terms):
            expected_split[term_id] = "dev" if position < math.ceil(len(terms) / 2) else "test"

    seen_ids = Counter(pair["id"] for pair in pairs)
    errors += [f"id repetido: {pair_id}" for pair_id, count in seen_ids.items() if count > 1]
    positives = [pair for pair in pairs if pair["kind"] != "negative"]
    if {pair["term"] for pair in positives} != set(expected_split):
        errors.append("los términos de los pares no coinciden con el sorteo (sample_terms)")
    for pair in pairs:
        if pair["kind"] not in KINDS or pair["split"] not in ("dev", "test"):
            errors.append(f"{pair['id']}: kind o split inválido")
        if pair["kind"] == "negative":
            if pair["term"] or pair["accept"]:
                errors.append(f"{pair['id']}: un negativo no lleva término")
            continue
        if pair["term"] not in pair["accept"]:
            errors.append(f"{pair['id']}: accept debe incluir el término sorteado")
        missing = [term_id for term_id in pair["accept"] if term_id not in ids]
        if missing:
            errors.append(f"{pair['id']}: términos inexistentes {missing}")
        if expected_split.get(pair["term"]) != pair["split"]:
            errors.append(f"{pair['id']}: split distinto del sorteo")
    for term_id in expected_split:
        kinds = sorted(pair["kind"] for pair in positives if pair["term"] == term_id)
        if kinds != ["desc", "en", "es"]:
            errors.append(f"{term_id}: debe tener una frase es, desc y en")
    return errors


# --- Resultado de un par -----------------------------------------------------

def search_row(index, pair):
    """Lo que hace la búsqueda con una frase, sin decidir el umbral."""

    lexical = index.lexical(pair["text"])
    if lexical:
        return {"id": pair["id"], "stage": "lexical", "method": lexical.method,
                "status": lexical.status, "ids": [match.term["id"] for match in lexical.matches]}
    start = time.perf_counter()
    ranking = index.vector_ranking(pair["text"], limit=RANKING_LIMIT)
    return {"id": pair["id"], "stage": "vector", "seconds": round(time.perf_counter() - start, 4),
            "ranking": [[term_id, round(score, 5)] for term_id, score in ranking]}


def outcome(index, row, pair, threshold, margin):
    """Clasifica un par con un umbral y un margen (ver el docstring del módulo)."""

    if row["stage"] == "lexical":
        status, ids = row["status"], row["ids"]
    else:
        status, matches, _ = index.decide([tuple(item) for item in row["ranking"]], threshold, margin)
        ids = [match.term["id"] for match in matches]

    if pair["kind"] == "negative":
        return {"not_found": "rejected", "found": "false_positive"}.get(status, "false_ambiguous")
    if status == "not_found":
        return "missed"
    hit = bool(set(pair["accept"]) & set(ids))
    if status == "found":
        return "correct" if hit else "wrong"
    return "ambiguous_ok" if hit else "ambiguous_wrong"


def metrics(outcomes):
    """Conteos y tasas de una lista de resultados."""

    counts = Counter(outcomes)
    positives = sum(counts[key] for key in ("correct", "ambiguous_ok", "ambiguous_wrong", "wrong", "missed"))
    negatives = sum(counts[key] for key in ("rejected", "false_positive", "false_ambiguous"))
    found = counts["correct"] + counts["wrong"] + counts["false_positive"]

    def rate(value, total):
        return round(value / total, 4) if total else None

    return {
        "counts": dict(counts), "positives": positives, "negatives": negatives,
        "accuracy": rate(counts["correct"], positives),
        "useful": rate(counts["correct"] + counts["ambiguous_ok"], positives),
        "wrong": rate(counts["wrong"], positives),
        "missed": rate(counts["missed"], positives),
        "rejection": rate(counts["rejected"], negatives),
        "false_positive": rate(counts["false_positive"], negatives),
        "found_precision": rate(counts["correct"], found),
        "harmful": counts["wrong"] + counts["false_positive"],
    }


def evaluate(index, rows, pairs, threshold, margin, split=None, kind=None, stage=None):
    by_id = {row["id"]: row for row in rows}
    selected = [pair for pair in pairs if (split is None or pair["split"] == split)
                and (kind is None or pair["kind"] == kind)
                and (stage is None or by_id[pair["id"]]["stage"] == stage)]
    return metrics([outcome(index, by_id[pair["id"]], pair, threshold, margin) for pair in selected])


def score(result):
    """correct + AMBIGUOUS_WEIGHT × ambiguous_ok, como fracción de los positivos."""

    counts, positives = result["counts"], result["positives"]
    if not positives:
        return 0.0
    return (counts.get("correct", 0) + AMBIGUOUS_WEIGHT * counts.get("ambiguous_ok", 0)) / positives


def calibrate(index, rows, pairs, min_precision=MIN_FOUND_PRECISION, min_rejection=MIN_REJECTION):
    """Umbral y margen según la regla del módulo, solo con ``dev``."""

    candidates = []
    for threshold in THRESHOLDS:
        for margin in MARGINS:
            result = evaluate(index, rows, pairs, threshold, margin, split="dev", stage="vector")
            # Sin encontrados no hay error de precisión; sin negativos, nada que rechazar.
            precision = 1.0 if result["found_precision"] is None else result["found_precision"]
            rejection = 1.0 if result["rejection"] is None else result["rejection"]
            meets = precision >= min_precision and rejection >= min_rejection
            objective = score(result) if meets else min(precision, rejection)
            candidates.append((meets, objective, threshold, -margin, result))
    best = max(candidates, key=lambda item: item[:4])
    return {"threshold": best[2], "margin": -best[3], "meets_precision": best[0], "dev_vector": best[4]}


# --- Ejecución ---------------------------------------------------------------

def run_model(model, glossary, digest, pairs):
    index = ConceptIndex(glossary, embedder=default_embedder(model), model_name=model,
                         vectors_dir=CONCEPT_VECTORS_DIR, glossary_digest=digest)
    start = time.perf_counter()
    index.build_vectors()
    build_seconds = round(time.perf_counter() - start, 2)
    rows = [search_row(index, pair) for pair in pairs]
    return index, rows, build_seconds


def summarize(model, index, rows, pairs, build_seconds):
    calibration = calibrate(index, rows, pairs)
    threshold, margin = calibration["threshold"], calibration["margin"]
    by_id = {pair["id"]: pair for pair in pairs}
    vector_seconds = [row["seconds"] for row in rows if row["stage"] == "vector"]
    errors = []
    for row in rows:
        pair = by_id[row["id"]]
        result = outcome(index, row, pair, threshold, margin)
        if result in ("wrong", "false_positive", "missed", "ambiguous_wrong", "false_ambiguous"):
            top = row.get("ids") or [item[0] for item in row.get("ranking", [])[:2]]
            errors.append({"id": pair["id"], "split": pair["split"], "kind": pair["kind"],
                           "text": pair["text"], "expected": pair["term"], "outcome": result,
                           "stage": row["stage"], "top": top,
                           "top_score": row["ranking"][0][1] if row.get("ranking") else None})
    return {
        "model": model,
        "vectors_build_seconds": build_seconds,
        "vector_query_seconds_mean": round(sum(vector_seconds) / len(vector_seconds), 4) if vector_seconds else None,
        "stages": dict(Counter(row["stage"] for row in rows)),
        "calibration": {key: calibration[key] for key in ("threshold", "margin", "meets_precision")},
        "dev": evaluate(index, rows, pairs, threshold, margin, split="dev"),
        "dev_vector": calibration["dev_vector"],
        "test": evaluate(index, rows, pairs, threshold, margin, split="test"),
        "test_vector": evaluate(index, rows, pairs, threshold, margin, split="test", stage="vector"),
        "test_by_kind": {kind: evaluate(index, rows, pairs, threshold, margin, split="test", kind=kind)
                         for kind in KINDS},
        "test_provisional": evaluate(index, rows, pairs, *PROVISIONAL, split="test"),
        "lexical_only_test": evaluate(index, rows, pairs, 2.0, 0.0, split="test"),
        "errors": errors,
    }


def percent(value):
    return "—" if value is None else f"{value * 100:.1f} %".replace(".", ",")


def report(summaries, pairs):
    lines = [
        "# Búsqueda de conceptos: pares frase → término", "",
        f"Pares: {len(pairs)} ({Counter(pair['split'] for pair in pairs)['dev']} dev, "
        f"{Counter(pair['split'] for pair in pairs)['test']} test). Umbral y margen elegidos con dev "
        f"(paso vectorial: precisión de lo encontrado ≥ {percent(MIN_FOUND_PRECISION)} y negativos "
        f"rechazados ≥ {percent(MIN_REJECTION)}; máximo correcto + {AMBIGUOUS_WEIGHT} × ambiguo con el "
        f"correcto); resultados en test.", "",
        "| Modelo | Umbral | Margen | Correcto | Útil | Equivocado | No encontró | Negativos rechazados | Dañinos | Precisión |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for summary in summaries:
        test, calibration = summary["test"], summary["calibration"]
        lines.append(
            f"| {summary['model']} | {calibration['threshold']:.2f} | {calibration['margin']:.2f} | "
            f"{percent(test['accuracy'])} | {percent(test['useful'])} | {percent(test['wrong'])} | "
            f"{percent(test['missed'])} | {percent(test['rejection'])} | {test['harmful']} | "
            f"{percent(test['found_precision'])} |"
        )
    lexical = summaries[0]["lexical_only_test"] if summaries else None
    if lexical:
        lines += ["", f"Solo pasos léxicos (sin vectores), test: correcto {percent(lexical['accuracy'])}, "
                      f"negativos rechazados {percent(lexical['rejection'])}, dañinos {lexical['harmful']}."]
    for summary in summaries:
        lines += [
            "", f"## {summary['model']}", "",
            f"Vectores del glosario: {summary['vectors_build_seconds']} s (0 si venían de la caché); "
            f"consulta vectorial media {summary['vector_query_seconds_mean']} s; pasos: {summary['stages']}. "
            f"Calibración cumple la precisión: {summary['calibration']['meets_precision']}.", "",
            "| Conjunto | Correcto | Útil | Equivocado | No encontró | Rechazo neg. | Dañinos | Precisión |",
            "|---|---|---|---|---|---|---|---|",
        ]
        rows = [("dev (calibrado)", summary["dev"]), ("dev · paso vectorial", summary["dev_vector"]),
                ("test", summary["test"]), ("test · paso vectorial", summary["test_vector"]),
                (f"test con {PROVISIONAL[0]}/{PROVISIONAL[1]} provisionales (etapa 2)", summary["test_provisional"])]
        rows += [(f"test · {kind}", summary["test_by_kind"][kind]) for kind in KINDS]
        for label, result in rows:
            lines.append(
                f"| {label} | {percent(result['accuracy'])} | {percent(result['useful'])} | "
                f"{percent(result['wrong'])} | {percent(result['missed'])} | {percent(result['rejection'])} | "
                f"{result['harmful']} | {percent(result['found_precision'])} |"
            )
        harmful = [error for error in summary["errors"]
                   if error["split"] == "test" and error["outcome"] in ("wrong", "false_positive")]
        if harmful:
            lines += ["", "Errores dañinos en test:", ""]
            lines += [f"- {error['text']!r} ({error['kind']}) → {error['top'][:1]} "
                      f"(esperado {error['expected']}, {error['stage']}, {error['top_score']})"
                      for error in harmful]
    return "\n".join(lines) + "\n"


def so_variant_ids():
    return [term["id"] for term in json.loads(Path(SO_GLOSSARY_PATH).read_text(encoding="utf-8"))["terms"]]


def main():
    parser = argparse.ArgumentParser(description="Mide la búsqueda de conceptos con pares frase → término.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="Verifica el archivo de pares (sin Ollama).")
    run = commands.add_parser("run", help="Mide uno o más modelos de embeddings.")
    run.add_argument("--run-id", default=f"concept-search-{date.today().isoformat()}")
    run.add_argument("--models", nargs="+", required=True)
    args = parser.parse_args()

    glossary, digest = load_concept_glossary()
    pairs = load_pairs()
    errors = check_pairs(pairs, glossary, so_variant_ids())
    if errors:
        print("\n".join(errors))
        return 1
    if args.command == "check":
        print(f"{len(pairs)} pares correctos ({Counter(pair['kind'] for pair in pairs)}).")
        return 0

    run_dir = RUNS_DIR / args.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    summaries = []
    for model in args.models:
        print(f"Midiendo {model}…", flush=True)
        index, rows, build_seconds = run_model(model, glossary, digest, pairs)
        (run_dir / f"{model.replace(':', '_')}.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        summaries.append(summarize(model, index, rows, pairs, build_seconds))
    (run_dir / "summary.json").write_text(json.dumps(summaries, ensure_ascii=False, indent=1), encoding="utf-8")
    text = report(summaries, pairs)
    (run_dir / "report.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"Resultados en {run_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
