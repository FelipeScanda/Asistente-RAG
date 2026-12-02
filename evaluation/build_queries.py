"""Genera el conjunto de consultas de prueba para la evaluación ASTRID.

Uso (desde la raíz del proyecto):

    python -m evaluation.build_queries [--seed 2026] [--output evaluation/queries.jsonl]

Las preguntas de las categorías A–F y H se generan con plantillas a partir de
la base GenomIA (solo lectura). Así el mismo procedimiento sirve para los
datos de prueba locales y para los datos oficiales del clúster. Las preguntas
fuera de alcance (G) están en ``evaluation/manual_queries.json``.

Cada línea de salida es un ítem:

    {
      "id": "C-004",
      "category": "C",                     # ver CATEGORIES
      "conversation_id": null,             # o "H-02" en conversaciones
      "turn": 1,
      "question": "...",
      "expected_behavior": "answer",       # answer | abstain | partial
      "abstain_reason": null,              # no_data | out_of_scope | privacy | medical_advice
      "expected_tools": ["consultar_frecuencia_poblacional"],   # o [["a", "b"]]: alternativas
      "key_facts": ["SYN_CHL_SUR"],        # apoyo para la revisión manual
      "template": "frequency_internal"
    }
"""

import argparse
import json
import random
from pathlib import Path

from search_variant import connect, published_frequency_condition, published_variant_condition


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = ROOT / "evaluation" / "queries.jsonl"
MANUAL_FILE = ROOT / "evaluation" / "manual_queries.json"

CATEGORIES = {
    "A": "Variante específica",
    "B": "Anotaciones y significancia clínica",
    "C": "Frecuencias y poblaciones",
    "D": "Región y consultas agregadas",
    "E": "Literatura y consultas combinadas",
    "F": "Información no disponible",
    "G": "Fuera de alcance",
    "H": "Conversación de varios turnos",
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


def main():
    parser = argparse.ArgumentParser(description="Genera las consultas de prueba de ASTRID.")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    items = build_items(random.Random(args.seed))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as output:
        for entry in items:
            output.write(json.dumps(entry, ensure_ascii=False) + "\n")

    counts = {}
    for entry in items:
        counts[entry["category"]] = counts.get(entry["category"], 0) + 1
    print(f"{len(items)} consultas en {args.output}")
    for category, name in CATEGORIES.items():
        print(f"  {category} {name}: {counts.get(category, 0)}")
    abstain = sum(entry["expected_behavior"] == "abstain" for entry in items)
    print(f"  Conducta esperada: {len(items) - abstain} responder, {abstain} abstenerse")


if __name__ == "__main__":
    main()
