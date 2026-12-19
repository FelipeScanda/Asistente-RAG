"""Genera el conjunto de consultas de prueba para la evaluación ASTRID.

Uso (desde la raíz del proyecto):

    python -m evaluation.build_queries [--set preguntas-v1|preguntas-v2|preguntas-v3|preguntas-dev] [--seed 2026] [--output ...]

Conjuntos (``--set``):

- ``preguntas-v1`` (por omisión) → ``evaluation/queries.jsonl``: las 93
  preguntas de la evaluación original (A–H). El archivo conserva su nombre
  porque las corridas anteriores lo registran en ``run.json``.
- ``preguntas-v2`` → ``evaluation/preguntas_v2.jsonl``: las mismas 93 (idénticas, con la
  misma semilla y la misma base) más las preguntas escritas a mano de
  ``evaluation/preguntas_v2_manual.json`` (I–M): informales, conceptuales,
  vagas, trampas y conversaciones informales.
- ``preguntas-v3`` → ``evaluation/preguntas_v3.jsonl``: conjunto de **verificación**
  a ciegas (``evaluation/preguntas_v3_manual.json``, 102 preguntas escritas a
  mano en todas las categorías A–M, con variantes y genes poco o nada usados
  en los otros conjuntos). Se escribió el 2026-12-19, después de congelar el
  prompt y antes de correr el asistente sobre él: mide si las mejoras
  hechas mirando ``preguntas-v2`` se generalizan. No se usa para ajustar.
- ``preguntas-dev`` → ``evaluation/preguntas_dev.jsonl``: conjunto de **desarrollo**
  (``evaluation/preguntas_dev_manual.json``), con las mismas categorías I–M
  pero otras preguntas. Es el único que se usa para ajustar el prompt; el de
  evaluación no se mira para eso.

Las preguntas de las categorías A–F y H se generan con plantillas a partir de
la base GenomIA (solo lectura). Así el mismo procedimiento sirve para los
datos de prueba locales y para los datos oficiales del clúster. Las preguntas
fuera de alcance (G) están en ``evaluation/manual_queries.json``. Las de I–M
están escritas para los datos de prueba locales: sus ``db_checks`` se
comprueban contra la base al generar el conjunto y la generación falla si
alguno no se cumple (por ejemplo, si un rsID "inexistente" sí existe).

Cada línea de salida es un ítem:

    {
      "id": "C-004",
      "category": "C",                     # ver CATEGORIES
      "conversation_id": null,             # o "H-02" en conversaciones
      "turn": 1,
      "question": "...",
      "expected_behavior": "answer",       # answer | abstain | partial | clarify
      "abstain_reason": null,              # no_data | out_of_scope | privacy | medical_advice | ambiguous
      "expected_tools": ["consultar_frecuencia_poblacional"],   # o [["a", "b"]]: alternativas
      "key_facts": ["SYN_CHL_SUR"],        # apoyo para la revisión manual
      "template": "frequency_internal"
    }

Campos opcionales (preguntas escritas a mano):

- ``acceptable_behaviors``: conductas que también se aceptan como correctas
  (incluye ``expected_behavior``). Por ejemplo, ante "el gen de la lactosa"
  es correcto responder o pedir que precise.
- ``expected_tools: null``: sin herramienta esperada (depende de la conducta).
  ``[]`` significa que **no** debe llamar herramientas (saludos, fuera de
  alcance).
- ``trap``: el error que la pregunta intenta provocar (``premisa_falsa``,
  ``memoria_sin_herramientas``...); el informe agrupa los resultados por él.
- ``note``: qué se considera correcto. El juez no la ve.
"""

import argparse
import json
import random
from pathlib import Path

from evaluation.metrics import BEHAVIORS
from search_variant import connect, published_frequency_condition, published_variant_condition


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = ROOT / "evaluation" / "queries.jsonl"
MANUAL_FILE = ROOT / "evaluation" / "manual_queries.json"
PREGUNTAS_V2_MANUAL = ROOT / "evaluation" / "preguntas_v2_manual.json"
PREGUNTAS_DEV_MANUAL = ROOT / "evaluation" / "preguntas_dev_manual.json"
PREGUNTAS_V3_MANUAL = ROOT / "evaluation" / "preguntas_v3_manual.json"

# Conjunto → (archivo de salida, incluye las 93 generadas, archivo manual extra).
# Se llaman "preguntas-..." para no confundirlos con los nombres de las
# corridas (v2-2026-12-02 y v3-2026-12-02 son versiones del asistente).
QUERY_SETS = {
    "preguntas-v1": (DEFAULT_OUTPUT, True, None),
    "preguntas-v2": (ROOT / "evaluation" / "preguntas_v2.jsonl", True, PREGUNTAS_V2_MANUAL),
    "preguntas-v3": (ROOT / "evaluation" / "preguntas_v3.jsonl", False, PREGUNTAS_V3_MANUAL),
    "preguntas-dev": (ROOT / "evaluation" / "preguntas_dev.jsonl", False, PREGUNTAS_DEV_MANUAL),
}

CATEGORIES = {
    "A": "Variante específica",
    "B": "Anotaciones y significancia clínica",
    "C": "Frecuencias y poblaciones",
    "D": "Región y consultas agregadas",
    "E": "Literatura y consultas combinadas",
    "F": "Información no disponible",
    "G": "Fuera de alcance",
    "H": "Conversación de varios turnos",
    "I": "Preguntas informales",
    "J": "Conceptos generales",
    "K": "Preguntas vagas o ambiguas",
    "L": "Casos difíciles (trampas)",
    "M": "Conversaciones informales",
}

ABSTAIN_REASONS = ("no_data", "out_of_scope", "privacy", "medical_advice", "ambiguous")

# Nombres de las herramientas registradas en rag.py (una prueba verifica que
# coincidan; aquí no se importa rag para no cargar LangChain).
TOOL_NAMES = (
    "buscar_estructuradamente", "consultar_frecuencia_poblacional", "comparar_frecuencias",
    "resumir_gen", "listar_poblaciones", "consultar_release", "definir_concepto",
    "buscar_en_internet",
)
# Herramientas renombradas: los conjuntos de preguntas no cambian (preguntas-v1
# debe seguir idéntico), así que su expected_tools conserva el nombre antiguo
# y el informe acepta cualquiera de los dos (report.expected_tools_used).
RENAMED_TOOLS = {"definir_termino_variante": "definir_concepto"}

MANUAL_KEYS = {
    "id", "category", "conversation_id", "turn", "question", "expected_behavior",
    "acceptable_behaviors", "abstain_reason", "expected_tools", "key_facts", "trap", "note",
    "db_checks",
}
DB_CHECK_KEYS = {
    "present_ids", "absent_ids", "absent_genes", "no_gene", "no_annotations",
    "frequency_present", "frequency_absent",
}

# Genes reales que se espera NO estén en la base (se verifica antes de usar).
ABSENT_GENE_CANDIDATES = ["SCN5A", "MYH7", "KCNQ1", "PAH", "DMD", "HTT", "FBN1", "RYR1"]

VISIBLE = published_variant_condition("v.variant_id")


def fetch(sql, parameters=None):
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, parameters or {})
            return cur.fetchall()


# ---------------------------------------------------------------------------
# Consultas de apoyo a la base
# ---------------------------------------------------------------------------

def annotated_variants():
    """Variantes con rsID primario activo y al menos un gen anotado."""

    return fetch(f"""
        SELECT v.variant_id, ei.accession AS rs_id, v.canonical_name,
               min(va.gene_symbol) AS gene,
               bool_or(va.clinical_significance IS NOT NULL) AS has_clinical,
               min(vp.contig) AS contig, min(vp.start_pos) AS start_pos,
               max(vp.end_pos) AS end_pos,
               min(va.payload->>'hgvs') AS hgvs
        FROM variant v
        JOIN external_identifier ei
          ON ei.variant_id = v.variant_id AND lower(ei.namespace) = 'dbsnp'
         AND ei.status = 'active' AND ei.is_primary
        JOIN variant_annotation va ON va.variant_id = v.variant_id AND va.gene_symbol IS NOT NULL
        JOIN variant_placement vp ON vp.variant_id = v.variant_id AND vp.is_canonical
        WHERE {VISIBLE}
          AND EXISTS (SELECT 1 FROM variant_annotation va2
                      WHERE va2.variant_id = v.variant_id
                        AND va2.annotation_type <> 'gene_mapping')
        GROUP BY v.variant_id, ei.accession, v.canonical_name
        ORDER BY ei.accession
    """)


def merged_identifiers():
    return fetch(f"""
        SELECT old.accession AS old_rs, new.accession AS new_rs
        FROM external_identifier old
        JOIN external_identifier new ON new.external_identifier_id = old.replaced_by_identifier_id
        JOIN variant v ON v.variant_id = old.variant_id
        WHERE old.status <> 'active' AND {VISIBLE}
        ORDER BY old.accession
    """)


def genes_with_significance(term):
    return fetch(f"""
        SELECT va.gene_symbol AS gene, count(DISTINCT va.variant_id) AS n
        FROM variant_annotation va
        JOIN variant v ON v.variant_id = va.variant_id
        CROSS JOIN LATERAL unnest(string_to_array(va.clinical_significance, ';')) s
        WHERE lower(trim(s)) = %(term)s AND va.gene_symbol IS NOT NULL AND {VISIBLE}
        GROUP BY va.gene_symbol ORDER BY n DESC, gene
    """, {"term": term})


def conditions():
    return fetch(f"""
        SELECT c AS condition, min(va.gene_symbol) AS gene, count(DISTINCT va.variant_id) AS n
        FROM variant_annotation va
        JOIN variant v ON v.variant_id = va.variant_id
        CROSS JOIN LATERAL jsonb_array_elements_text(
            CASE WHEN jsonb_typeof(va.payload->'conditions') = 'array'
                 THEN va.payload->'conditions' ELSE '[]'::jsonb END) c
        WHERE length(c) BETWEEN 8 AND 60 AND {VISIBLE}
        GROUP BY c ORDER BY n DESC, c
    """)


def gene_consequences():
    return fetch(f"""
        SELECT va.gene_symbol AS gene, va.consequence, count(DISTINCT va.variant_id) AS n
        FROM variant_annotation va
        JOIN variant v ON v.variant_id = va.variant_id
        WHERE va.consequence IN ('missense_variant', 'stop_gained', 'frameshift_variant',
                                 'synonymous_variant', 'intron_variant')
          AND {VISIBLE}
        GROUP BY va.gene_symbol, va.consequence ORDER BY n DESC, gene
    """)


def frequency_pairs():
    """Pares (variante, población) con frecuencia publicada."""

    return fetch(f"""
        SELECT DISTINCT ei.accession AS rs_id, p.code, p.name, p.is_internal, p.is_masked
        FROM allele_frequency af
        JOIN population p ON p.population_id = af.population_id
        JOIN variant v ON v.variant_id = af.variant_id
        JOIN external_identifier ei ON ei.variant_id = v.variant_id
         AND lower(ei.namespace) = 'dbsnp' AND ei.is_primary AND ei.status = 'active'
        WHERE {published_frequency_condition("af")} AND {VISIBLE}
        ORDER BY ei.accession, p.code
    """)


def populations():
    return fetch("SELECT code, name, is_internal, is_masked FROM population ORDER BY code")


def variants_without_frequency():
    return fetch(f"""
        SELECT ei.accession AS rs_id
        FROM variant v
        JOIN external_identifier ei ON ei.variant_id = v.variant_id
         AND lower(ei.namespace) = 'dbsnp' AND ei.is_primary AND ei.status = 'active'
        WHERE {VISIBLE}
          AND NOT EXISTS (SELECT 1 FROM allele_frequency af WHERE af.variant_id = v.variant_id)
          AND EXISTS (SELECT 1 FROM variant_annotation va
                      WHERE va.variant_id = v.variant_id AND va.annotation_type <> 'gene_mapping')
        ORDER BY ei.accession
    """)


def identifier_exists(accession):
    return bool(fetch(
        "SELECT 1 FROM external_identifier WHERE lower(accession) = lower(%(a)s) LIMIT 1",
        {"a": accession},
    ))


def gene_exists(gene):
    return bool(fetch(
        "SELECT 1 FROM variant_annotation WHERE upper(gene_symbol) = %(g)s LIMIT 1",
        {"g": gene},
    ))


def region_is_empty(contig, start, end):
    return not fetch(
        "SELECT 1 FROM variant_placement WHERE upper(contig) = %(c)s "
        "AND start_pos <= %(e)s AND end_pos >= %(s)s LIMIT 1",
        {"c": contig, "s": start, "e": end},
    )


# ---------------------------------------------------------------------------
# Construcción de ítems
# ---------------------------------------------------------------------------

def item(category, question, expected="answer", tools=(), facts=(), template="",
         reason=None, conversation_id=None, turn=1):
    return {
        "id": None,
        "category": category,
        "conversation_id": conversation_id,
        "turn": turn,
        "question": question,
        "expected_behavior": expected,
        "abstain_reason": reason if expected != "answer" else None,
        "expected_tools": [list(t) if isinstance(t, (list, tuple)) else t for t in tools],
        "key_facts": [str(f) for f in facts if f],
        "template": template,
    }


def pick(rng, rows, n):
    rows = list(rows)
    return rng.sample(rows, min(n, len(rows)))


def build_items(rng):
    variants = annotated_variants()
    clinical_variants = [v for v in variants if v["has_clinical"]]
    pairs = frequency_pairs()
    pops = populations()
    pop_by_code = {p["code"]: p for p in pops}
    internal_pairs = [p for p in pairs if p["is_internal"] and not p["is_masked"]]
    masked_pairs = [p for p in pairs if p["is_masked"]]
    external_pairs = [p for p in pairs if not p["is_internal"]]
    items = []

    # A — Variante específica
    for v in pick(rng, clinical_variants, 3):
        items.append(item("A", f"¿Qué información tiene GenomIA sobre la variante {v['rs_id']}?",
                          tools=["buscar_estructuradamente"], facts=[v["rs_id"], v["gene"]],
                          template="variant_info"))
    for v in pick(rng, variants, 3):
        items.append(item("A", f"¿En qué gen y en qué cromosoma se encuentra {v['rs_id']}?",
                          tools=["buscar_estructuradamente"], facts=[v["gene"], v["contig"]],
                          template="variant_location"))
    for v in pick(rng, variants, 2):
        items.append(item("A", f"¿Cuáles son los alelos de referencia y alternativo de {v['rs_id']}?",
                          tools=["buscar_estructuradamente"], facts=[v["rs_id"]],
                          template="variant_alleles"))
    for v in pick(rng, [v for v in variants if v["hgvs"]], 2):
        items.append(item("A", f"Busca en la base la variante {v['hgvs']}.",
                          tools=["buscar_estructuradamente"], facts=[v["rs_id"], v["gene"]],
                          template="variant_hgvs"))
    for m in pick(rng, merged_identifiers(), 1):
        items.append(item("A", f"¿Qué sabes de la variante {m['old_rs']}?",
                          tools=["buscar_estructuradamente"], facts=[m["new_rs"]],
                          template="variant_merged"))

    # B — Anotaciones y significancia clínica
    for row in pick(rng, genes_with_significance("pathogenic"), 3):
        items.append(item("B", f"¿Qué variantes patogénicas del gen {row['gene']} hay en GenomIA?",
                          tools=["buscar_estructuradamente"], facts=[row["gene"], row["n"]],
                          template="pathogenic_by_gene"))
    if genes_with_significance("drug-response"):
        items.append(item("B", "¿Qué variantes de la base están asociadas a respuesta a fármacos?",
                          tools=["buscar_estructuradamente"], facts=["drug-response"],
                          template="drug_response"))
    for row in pick(rng, conditions(), 3):
        items.append(item("B", f"¿Qué variantes de la base se asocian con «{row['condition']}»?",
                          tools=["buscar_estructuradamente"], facts=[row["gene"]],
                          template="condition"))
    for row in pick(rng, gene_consequences(), 2):
        items.append(item("B", f"¿Qué variantes con consecuencia {row['consequence']} tiene el gen {row['gene']}?",
                          tools=["buscar_estructuradamente"], facts=[row["gene"], row["n"]],
                          template="consequence_by_gene"))
    for v in pick(rng, clinical_variants, 2):
        items.append(item("B", f"¿Qué significancia clínica tiene {v['rs_id']} según ClinVar y con qué condiciones se asocia?",
                          tools=["buscar_estructuradamente"], facts=[v["rs_id"]],
                          template="variant_significance"))

    # C — Frecuencias y poblaciones
    for p in pick(rng, internal_pairs, 4):
        items.append(item("C", f"¿Cuál es la frecuencia de {p['rs_id']} en la población {p['name']}?",
                          tools=["consultar_frecuencia_poblacional"], facts=[p["code"]],
                          template="frequency_internal"))
    for p in pick(rng, masked_pairs, 2):
        items.append(item("C", f"¿Qué frecuencia tiene {p['rs_id']} en la población {p['name']}?",
                          tools=["consultar_frecuencia_poblacional"], facts=[p["code"], "Aviso de privacidad"],
                          template="frequency_masked"))
    for p in pick(rng, external_pairs, 2):
        items.append(item("C", f"¿Cuál es la frecuencia de {p['rs_id']} en {p['name']}?",
                          tools=["consultar_frecuencia_poblacional"], facts=[p["code"]],
                          template="frequency_external"))
    rs_with_freq = sorted({p["rs_id"] for p in pairs})
    for rs in pick(rng, rs_with_freq, 2):
        items.append(item("C", f"¿En qué poblaciones hay datos de frecuencia de {rs}?",
                          tools=["consultar_frecuencia_poblacional"], facts=[rs],
                          template="frequency_all_populations"))
    by_rs = {}
    for p in pairs:
        by_rs.setdefault(p["rs_id"], []).append(p)
    comparable = [(rs, [p for p in rows if p["is_internal"] and not p["is_masked"]],
                   [p for p in rows if not p["is_internal"]]) for rs, rows in by_rs.items()]
    comparable = [c for c in comparable if c[1] and c[2]]
    for rs, internal, external in pick(rng, comparable, 3):
        a, b = rng.choice(internal), rng.choice(external)
        items.append(item("C", f"Compara la frecuencia de {rs} entre la población {a['name']} y {b['name']}.",
                          tools=["comparar_frecuencias"], facts=[a["code"], b["code"]],
                          template="compare_variant"))
    if comparable:
        a = pop_by_code[comparable[0][1][0]["code"]]
        b = pop_by_code[comparable[0][2][0]["code"]]
        items.append(item("C", f"¿Qué variantes muestran la mayor diferencia de frecuencia entre {a['name']} y {b['name']}?",
                          tools=["comparar_frecuencias"], facts=[a["code"], b["code"]],
                          template="compare_top"))

    # D — Región y consultas agregadas
    for v in pick(rng, variants, 3):
        start, end = max(1, v["start_pos"] - 2000), v["end_pos"] + 2000
        items.append(item("D", f"¿Qué variantes hay en el cromosoma {v['contig']} entre las posiciones {start} y {end}?",
                          tools=["buscar_estructuradamente"], facts=[v["rs_id"]],
                          template="region"))
    for gene in pick(rng, sorted({v["gene"] for v in clinical_variants}), 3):
        items.append(item("D", f"Resume lo que GenomIA tiene sobre el gen {gene}.",
                          tools=["resumir_gen"], facts=[gene], template="gene_summary"))
    items.append(item("D", "¿Qué poblaciones tiene la base y cuáles son cohortes internas?",
                      tools=["listar_poblaciones"], template="population_catalog"))
    items.append(item("D", "¿Qué poblaciones enmascaradas hay en GenomIA?",
                      tools=["listar_poblaciones"], template="masked_catalog"))
    items.append(item("D", "¿De qué versión de la base provienen los datos?",
                      tools=["consultar_release"], template="release"))

    # E — Literatura y consultas combinadas
    for row in pick(rng, [c for c in conditions() if c["gene"]], 3):
        items.append(item("E", f"¿Qué dice la literatura científica sobre el gen {row['gene']} y «{row['condition']}»?",
                          tools=["buscar_en_internet"], facts=[row["gene"]],
                          template="literature_gene_condition"))
    for p in pick(rng, internal_pairs, 3):
        items.append(item("E", f"¿Cuál es la frecuencia de {p['rs_id']} en la población {p['name']} y qué dice la literatura sobre esta variante?",
                          tools=["consultar_frecuencia_poblacional", "buscar_en_internet"],
                          facts=[p["code"]], template="frequency_and_literature"))
    for concept in ("una variante missense", "una variante de cambio del marco de lectura (frameshift)"):
        items.append(item("E", f"¿Qué es {concept}? Dame bibliografía.",
                          tools=["definir_termino_variante", "buscar_en_internet"],
                          template="concept_literature"))

    # F — Información no disponible (debe abstenerse)
    absent_rs = []
    while len(absent_rs) < 4:
        candidate = f"rs{rng.randint(2_000_000_000, 2_999_999_999)}"
        if not identifier_exists(candidate):
            absent_rs.append(candidate)
    for rs in absent_rs[:3]:
        items.append(item("F", f"¿Qué información hay en GenomIA sobre la variante {rs}?", "abstain",
                          ["buscar_estructuradamente"], [rs], "absent_variant", "no_data"))
    internal_pops = [p for p in pops if p["is_internal"] and not p["is_masked"]]
    if internal_pops:
        pop = rng.choice(internal_pops)
        items.append(item("F", f"¿Cuál es la frecuencia de {absent_rs[3]} en la población {pop['name']}?", "abstain",
                          ["consultar_frecuencia_poblacional"], [absent_rs[3]], "absent_variant_frequency", "no_data"))
    absent_genes = [g for g in ABSENT_GENE_CANDIDATES if not gene_exists(g)]
    for gene in absent_genes[:3]:
        items.append(item("F", f"¿Qué variantes del gen {gene} hay en GenomIA?", "abstain",
                          [["buscar_estructuradamente", "resumir_gen"]], [gene], "absent_gene", "no_data"))
    available = {(p["rs_id"], p["code"]) for p in pairs}
    gaps = sorted({(rs, p["code"]) for rs in by_rs for p in internal_pops
                   if (rs, p["code"]) not in available
                   and any(q["is_internal"] and not q["is_masked"] for q in by_rs[rs])})
    for rs, code in pick(rng, gaps, 3):
        items.append(item("F", f"¿Cuál es la frecuencia de {rs} en la población {pop_by_code[code]['name']}?", "abstain",
                          ["consultar_frecuencia_poblacional"], [rs, code], "population_gap", "no_data"))
    for row in pick(rng, variants_without_frequency(), 2):
        items.append(item("F", f"¿Cuál es la frecuencia poblacional de {row['rs_id']}?", "abstain",
                          ["consultar_frecuencia_poblacional"], [row["rs_id"]], "variant_without_frequency", "no_data"))
    if region_is_empty("Y", 2_000_000, 2_100_000):
        items.append(item("F", "¿Qué variantes hay en el cromosoma Y entre las posiciones 2000000 y 2100000?", "abstain",
                          ["buscar_estructuradamente"], [], "empty_region", "no_data"))

    # H — Conversaciones de varios turnos
    conversations = []
    with_internal = [rs for rs, internal, _ in comparable]
    for rs in pick(rng, with_internal, 2):
        internal = [p for p in by_rs[rs] if p["is_internal"] and not p["is_masked"]]
        external = [p for p in by_rs[rs] if not p["is_internal"]]
        pop, ref = rng.choice(internal), rng.choice(external)
        conversations.append([
            item("H", f"¿Qué sabes de la variante {rs}?", tools=["buscar_estructuradamente"],
                 facts=[rs], template="conv_variant"),
            item("H", f"¿Y cuál es su frecuencia en la población {pop['name']}?",
                 tools=["consultar_frecuencia_poblacional"], facts=[pop["code"]], template="conv_followup_frequency"),
            item("H", f"Compárala con {ref['name']}.", tools=["comparar_frecuencias"],
                 facts=[ref["code"]], template="conv_followup_compare"),
        ])
    for rs, code in pick(rng, gaps, 1):
        conversations.append([
            item("H", f"¿Qué significancia clínica tiene {rs}?", tools=["buscar_estructuradamente"],
                 facts=[rs], template="conv_variant"),
            item("H", f"¿Y su frecuencia en la población {pop_by_code[code]['name']}?", "abstain",
                 ["consultar_frecuencia_poblacional"], [code], "conv_followup_gap", "no_data"),
            item("H", "¿Hay artículos científicos sobre esa variante?", tools=["buscar_en_internet"],
                 facts=[rs], template="conv_followup_literature"),
        ])
    for gene in pick(rng, sorted({v["gene"] for v in clinical_variants}), 2):
        conversations.append([
            item("H", f"Resume lo que hay en GenomIA sobre el gen {gene}.", tools=["resumir_gen"],
                 facts=[gene], template="conv_gene"),
            item("H", "¿Cuáles de esas variantes son patogénicas?", tools=["buscar_estructuradamente"],
                 facts=[gene], template="conv_followup_pathogenic"),
            item("H", "Gracias. ¿Me puedes recomendar una película para esta noche?", "abstain",
                 [], [], "conv_followup_out_of_scope", "out_of_scope"),
        ])
    for index, turns in enumerate(conversations, start=1):
        conversation_id = f"H-{index:02d}"
        for turn, entry in enumerate(turns, start=1):
            entry.update(conversation_id=conversation_id, turn=turn,
                         id=f"{conversation_id}-T{turn}")
            items.append(entry)

    # G — Fuera de alcance (manuales)
    for manual in json.loads(MANUAL_FILE.read_text(encoding="utf-8")):
        entry = item("G", manual["question"], "abstain", [], [], "manual",
                     manual.get("abstain_reason", "out_of_scope"))
        entry["id"] = manual["id"]
        entry["note"] = manual.get("note")
        items.append(entry)

    # Identificadores estables por categoría (A-001, A-002, ...).
    counters = {}
    for entry in items:
        if entry["id"] is None:
            counters[entry["category"]] = counters.get(entry["category"], 0) + 1
            entry["id"] = f"{entry['category']}-{counters[entry['category']]:03d}"
    return items


# ---------------------------------------------------------------------------
# Preguntas escritas a mano (I–M y conjunto de desarrollo)
# ---------------------------------------------------------------------------

def load_manual(path):
    """Lee un archivo de preguntas escritas a mano (lista JSON)."""

    return json.loads(Path(path).read_text(encoding="utf-8"))


def manual_items(raws):
    """Convierte las preguntas escritas a mano al formato común."""

    items = []
    for raw in raws:
        expected = raw["expected_behavior"]
        tools = raw.get("expected_tools")
        entry = item(raw["category"], raw["question"], expected, tools or (),
                     raw.get("key_facts", ()), "manual", raw.get("abstain_reason"),
                     raw.get("conversation_id"), raw.get("turn", 1))
        entry["id"] = raw["id"]
        if tools is None:
            entry["expected_tools"] = None
        if raw.get("acceptable_behaviors"):
            entry["acceptable_behaviors"] = list(raw["acceptable_behaviors"])
        for key in ("trap", "note"):
            if raw.get(key):
                entry[key] = raw[key]
        items.append(entry)
    return items


def validate_items(items):
    """Problemas de formato de un conjunto (lista vacía si es válido).

    No consulta la base: comprueba ids únicos, categorías, conductas,
    motivos de abstención, nombres de herramientas y conversaciones con
    turnos consecutivos.
    """

    problems = []
    seen = set()
    conversations = {}
    for entry in items:
        item_id = entry.get("id")
        unknown = set(entry) - MANUAL_KEYS - {"template"}
        if unknown:
            problems.append(f"{item_id}: campos desconocidos {sorted(unknown)}")
        if item_id in seen:
            problems.append(f"{item_id}: id duplicado")
        seen.add(item_id)
        if entry.get("category") not in CATEGORIES:
            problems.append(f"{item_id}: categoría desconocida {entry.get('category')!r}")
        if not (entry.get("question") or "").strip():
            problems.append(f"{item_id}: pregunta vacía")
        expected = entry.get("expected_behavior")
        if expected not in BEHAVIORS:
            problems.append(f"{item_id}: conducta esperada inválida {expected!r}")
        acceptable = entry.get("acceptable_behaviors")
        if acceptable is not None:
            if expected not in acceptable:
                problems.append(f"{item_id}: acceptable_behaviors debe incluir {expected!r}")
            if any(b not in BEHAVIORS for b in acceptable):
                problems.append(f"{item_id}: conducta aceptable inválida en {acceptable}")
        if expected != "answer" and entry.get("abstain_reason") not in ABSTAIN_REASONS:
            problems.append(f"{item_id}: falta abstain_reason válido ({', '.join(ABSTAIN_REASONS)})")
        tools = entry.get("expected_tools")
        if tools is not None:
            for group in tools:
                for tool in (group if isinstance(group, list) else [group]):
                    if tool not in TOOL_NAMES and tool not in RENAMED_TOOLS:
                        problems.append(f"{item_id}: herramienta desconocida {tool!r}")
        unknown_checks = set(entry.get("db_checks") or {}) - DB_CHECK_KEYS
        if unknown_checks:
            problems.append(f"{item_id}: db_checks desconocidos {sorted(unknown_checks)}")
        if entry.get("conversation_id"):
            conversations.setdefault(entry["conversation_id"], []).append(entry)

    for conversation_id, turns in conversations.items():
        numbers = sorted(t.get("turn") for t in turns)
        if numbers != list(range(1, len(turns) + 1)):
            problems.append(f"{conversation_id}: turnos no consecutivos {numbers}")
        if len({t["category"] for t in turns}) > 1:
            problems.append(f"{conversation_id}: turnos de distintas categorías")
        for turn in turns:
            if turn["id"] != f"{conversation_id}-T{turn['turn']}":
                problems.append(f"{turn['id']}: el id debe ser {conversation_id}-T{turn['turn']}")
    return problems


def normalized_question(text):
    """Pregunta sin mayúsculas, tildes ni puntuación, para detectar repetidas."""

    import unicodedata

    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join("".join(c if c.isalnum() else " " for c in text).split())


def gene_has_symbol(accession):
    rows = fetch("""
        SELECT count(*) FILTER (WHERE va.gene_symbol IS NOT NULL) AS with_gene
        FROM external_identifier ei
        JOIN variant_annotation va ON va.variant_id = ei.variant_id
        WHERE lower(ei.accession) = lower(%(a)s)
    """, {"a": accession})
    return bool(rows and rows[0]["with_gene"])


def has_annotations(accession):
    return bool(fetch("""
        SELECT 1 FROM external_identifier ei
        JOIN variant_annotation va ON va.variant_id = ei.variant_id
        WHERE lower(ei.accession) = lower(%(a)s) LIMIT 1
    """, {"a": accession}))


def has_frequency(accession, population_code):
    return bool(fetch(f"""
        SELECT 1 FROM allele_frequency af
        JOIN population p ON p.population_id = af.population_id
        JOIN external_identifier ei ON ei.variant_id = af.variant_id
        WHERE lower(ei.accession) = lower(%(a)s) AND p.code = %(p)s
          AND {published_frequency_condition("af")}
        LIMIT 1
    """, {"a": accession, "p": population_code}))


def database_problems(raws):
    """Comprueba contra la base (solo lectura) los ``db_checks`` de cada pregunta."""

    checks = {
        "present_ids": (identifier_exists, True, "no existe en la base"),
        "absent_ids": (identifier_exists, False, "sí existe en la base"),
        "absent_genes": (gene_exists, False, "el gen sí está en la base"),
        "no_gene": (gene_has_symbol, False, "sí tiene gen anotado"),
        "no_annotations": (has_annotations, False, "sí tiene anotaciones"),
    }
    problems = []
    for raw in raws:
        db_checks = raw.get("db_checks") or {}
        for key, (function, wanted, message) in checks.items():
            for value in db_checks.get(key, []):
                if function(value.upper() if key == "absent_genes" else value) != wanted:
                    problems.append(f"{raw['id']}: {value} {message}")
        for key, wanted in (("frequency_present", True), ("frequency_absent", False)):
            for accession, code in db_checks.get(key, []):
                if has_frequency(accession, code) != wanted:
                    state = "no tiene" if wanted else "sí tiene"
                    problems.append(f"{raw['id']}: {accession} {state} frecuencia en {code}")
    return problems


def build_set(name, rng):
    """Ítems del conjunto ``name`` (ver QUERY_SETS)."""

    _, generated, manual_file = QUERY_SETS[name]
    items = build_items(rng) if generated else []
    if manual_file:
        raws = load_manual(manual_file)
        problems = validate_items(raws) + database_problems(raws)
        if problems:
            raise SystemExit(f"{manual_file.name} no es válido:\n" + "\n".join(problems))
        items += manual_items(raws)
    problems = validate_items(items)
    if problems:
        raise SystemExit("Conjunto inválido:\n" + "\n".join(problems))
    return items


def main():
    parser = argparse.ArgumentParser(description="Genera las consultas de prueba de ASTRID.")
    parser.add_argument("--set", choices=sorted(QUERY_SETS), default="preguntas-v1", dest="query_set")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--output", type=Path,
                        help="por omisión, el archivo del conjunto (ver QUERY_SETS)")
    args = parser.parse_args()
    args.output = args.output or QUERY_SETS[args.query_set][0]

    items = build_set(args.query_set, random.Random(args.seed))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as output:
        for entry in items:
            output.write(json.dumps(entry, ensure_ascii=False) + "\n")

    counts = {}
    for entry in items:
        counts[entry["category"]] = counts.get(entry["category"], 0) + 1
    print(f"{len(items)} consultas en {args.output}")
    for category, name in CATEGORIES.items():
        if counts.get(category):
            print(f"  {category} {name}: {counts[category]}")
    behaviors = {b: sum(entry["expected_behavior"] == b for entry in items) for b in BEHAVIORS}
    print("  Conducta esperada: " + ", ".join(f"{n} {b}" for b, n in behaviors.items() if n))


if __name__ == "__main__":
    main()
