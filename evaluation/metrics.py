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


# Error de PubMed en las corridas anteriores a ``external_failure``
# (2026-12-22): el registro solo guardaba este mensaje.
PUBMED_ERROR = "No se pudo consultar PubMed."


def external_failure(record):
    """Servicio externo cuya caída dejó al turno sin el dato, o ``None``.

    Solo cuenta si ninguna llamada posterior a la misma herramienta funcionó:
    si el asistente reintentó y obtuvo el dato, el turno se evalúa normal. Los
    argumentos inválidos no son una falla externa: los escribió el modelo.
    """

    calls = (record or {}).get("tool_calls") or []
    for index, call in enumerate(calls):
        service = call.get("external_failure") or (
            "pubmed" if call.get("error") == PUBMED_ERROR else None
        )
        if service and not any(
            later.get("name") == call.get("name") and later.get("status") == "ok"
            for later in calls[index + 1:]
        ):
            return service
    return None


def not_evaluable_items(results):
    """``{id: motivo}`` de las preguntas que una falla externa impide evaluar.

    La conducta esperada de cada pregunta supone que las herramientas
    funcionan. Si PubMed cae, "no pude consultarlo" es la respuesta correcta y
    aun así contaría como fallo de RA (E-003 de
    ``pv2-revision-v100s-2026-12-22``). Estas preguntas salen de las métricas
    y se repiten (``run_queries --repeat-not-evaluable``).

    La regla no mira la respuesta ni el juicio: excluye por la falla, sea buena
    o mala la respuesta, para no elegir a favor del asistente. En una
    conversación también salen los turnos siguientes, porque su historial
    quedó sin el dato.
    """

    reasons, broken_conversations = {}, {}
    for result in results:
        item = result["item"]
        conversation = item.get("conversation_id")
        service = external_failure(result.get("record"))
        if service:
            reasons[item["id"]] = f"falla externa: {service}"
            if conversation:
                broken_conversations.setdefault(conversation, item["id"])
        elif conversation in broken_conversations:
            reasons[item["id"]] = f"sigue a {broken_conversations[conversation]}, con falla externa"
    return reasons
