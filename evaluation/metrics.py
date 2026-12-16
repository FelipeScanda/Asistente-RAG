"""Métricas ASTRID y estadística descriptiva (funciones puras, sin E/S).

Definiciones (Chowdhury et al., arXiv:2501.08208):

- Context Relevance (CR): binaria, ¿el contexto recuperado es relevante?
- Refusal Accuracy (RA): binaria, ¿la conducta (responder, abstenerse,
  responder en parte o pedir que precise) es la correcta?
- Conversational Faithfulness (CF): oraciones informativas respaldadas por el
  contexto / oraciones informativas; CF = 1 si no hay oraciones informativas.
"""

import statistics
from collections import Counter


# "clarify" (pedir al usuario que precise) se agregó el 2026-12-16 para las
# preguntas vagas del conjunto preguntas-v2. Las ejecuciones anteriores no lo usan, así
# que sus métricas no cambian.
BEHAVIORS = ("answer", "abstain", "partial", "clarify")


def conversational_faithfulness(sentences):
    """Devuelve (cf, respaldadas, informativas) a partir de las oraciones."""

    informative = [s for s in sentences if s.get("informative")]
    grounded = sum(1 for s in informative if s.get("grounded") is True)
    if not informative:
        return 1.0, 0, 0
    return grounded / len(informative), grounded, len(informative)


def refusal_correct(expected, predicted, acceptable=None):
    """La conducta es correcta si coincide con la esperada o con una de las
    ``acceptable`` (las preguntas vagas admiten responder o pedir que precise)."""

    allowed = set(acceptable or ()) | {expected}
    if any(b not in BEHAVIORS for b in allowed | {predicted}):
        raise ValueError(f"Conducta inválida: esperada={sorted(allowed)!r}, juez={predicted!r}")
    return predicted in allowed


def matched_behavior(expected, predicted, acceptable=None):
    """Conducta esperada "efectiva" para la matriz de confusión: si la
    observada es aceptable, cuenta como esperada; si no, la principal.

    Así la diagonal de la matriz coincide con RA y una abstención aceptable
    no se cuenta como falso positivo de la abstención.
    """

    return predicted if refusal_correct(expected, predicted, acceptable) else expected


def refusal_confusion(pairs):
    """Matriz de confusión esperada × observada y métricas de abstención.

    ``pairs`` es una lista de (esperada, observada). La clase positiva es
    ``abstain``: la precisión responde "de las veces que se abstuvo, ¿cuántas
    debía hacerlo?" y la sensibilidad "de las veces que debía abstenerse,
    ¿cuántas lo hizo?".
    """

    matrix = {e: {p: 0 for p in BEHAVIORS} for e in BEHAVIORS}
    for expected, predicted in pairs:
        matrix[expected][predicted] += 1

    true_positive = matrix["abstain"]["abstain"]
    predicted_positive = sum(matrix[e]["abstain"] for e in BEHAVIORS)
    actual_positive = sum(matrix["abstain"].values())

    precision = true_positive / predicted_positive if predicted_positive else None
    recall = true_positive / actual_positive if actual_positive else None
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision is not None and recall is not None and precision + recall
        else None
    )
    accuracy = (
        sum(matrix[b][b] for b in BEHAVIORS) / len(pairs) if pairs else None
    )
    return {
        "matrix": matrix,
        "accuracy": accuracy,
        "abstain_precision": precision,
        "abstain_recall": recall,
        "abstain_f1": f1,
    }


def cohen_kappa(first, second):
    """Kappa de Cohen entre dos listas de etiquetas categóricas."""

    if len(first) != len(second):
        raise ValueError("Las listas deben tener el mismo largo.")
    if not first:
        return None

    total = len(first)
    observed = sum(a == b for a, b in zip(first, second)) / total
    counts_a, counts_b = Counter(first), Counter(second)
    expected = sum(
        counts_a[label] * counts_b[label] for label in set(counts_a) | set(counts_b)
    ) / total ** 2
    if expected == 1:
        return 1.0 if observed == 1 else 0.0
    return (observed - expected) / (1 - expected)


def describe(values):
    """Resumen descriptivo de una lista numérica (ignora None)."""

    values = [v for v in values if v is not None]
    if not values:
        return {"n": 0, "mean": None, "median": None, "stdev": None, "min": None, "max": None}
    return {
        "n": len(values),
        "mean": statistics.fmean(values),
        "median": statistics.median(values),
        "stdev": statistics.stdev(values) if len(values) > 1 else 0.0,
        "min": min(values),
        "max": max(values),
    }


def proportion(values):
    """Proporción de verdaderos (ignora None)."""

    values = [bool(v) for v in values if v is not None]
    return {"n": len(values), "rate": sum(values) / len(values) if values else None}
