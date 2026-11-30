"""Búsqueda estructurada del catálogo de variantes de GenomIA."""

import re

import langextract as lx
import psycopg
from psycopg.rows import dict_row

from config import (
    DATABASE_URL,
    DB_CONNECT_TIMEOUT,
    EXTRACTION_MODEL,
    OLLAMA_BASE_URL,
    OLLAMA_TIMEOUT,
)


PROMPT = """
Analiza la pregunta y extrae únicamente los datos que permitan buscar variantes
en el catálogo estructurado de GenomIA.

Debes reconocer estas categorías:
1. rs_id: identificador dbSNP que comienza por rs y dígitos (ejemplo: rs328).
2. gene: símbolo de gen explícito (ejemplos: LPL, BRCA1, TP53).
3. chromosome: cromosoma explícito (ejemplos: cromosoma 8, chromosome 22, chr22).

Reglas:
- Extrae el texto exacto presente en la pregunta.
- No inventes identificadores, genes ni cromosomas.
- No interpretes los dígitos de un rs_id como un cromosoma.
- No extraigas números de posiciones genómicas como cromosomas.
- Si no hay información de estas categorías, no extraigas nada.
"""

EXAMPLES = [
    lx.data.ExampleData(
        text="¿En qué cromosoma está la variante rs328?",
        extractions=[lx.data.Extraction(extraction_class="rs_id", extraction_text="rs328")],
    ),
    lx.data.ExampleData(
        text="Busca las variantes del gen LPL.",
        extractions=[lx.data.Extraction(extraction_class="gene", extraction_text="LPL")],
    ),
    lx.data.ExampleData(
        text="¿Qué variantes hay en el cromosoma 22?",
        extractions=[lx.data.Extraction(extraction_class="chromosome", extraction_text="22")],
    ),
    lx.data.ExampleData(
        text="Busca las variantes del gen BRCA1 en el cromosoma 17.",
        extractions=[
            lx.data.Extraction(extraction_class="gene", extraction_text="BRCA1"),
            lx.data.Extraction(extraction_class="chromosome", extraction_text="17"),
        ],
    ),
]


def validate_question(question):
    """Normaliza la consulta y rechaza valores vacíos o que no sean texto."""

    if not isinstance(question, str) or not question.strip():
        raise ValueError("La consulta debe ser un texto no vacío.")

    return question.strip()


def connect():
    """Abre una conexión a GenomIA con filas como diccionarios."""

    return psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row,
        connect_timeout=DB_CONNECT_TIMEOUT,
    )


def build_variant_conditions(filters, variant_column):
    """Construye condiciones SQL para rs_id, gen y cromosoma.

    ``variant_column`` es la columna con el ``variant_id`` de la consulta
    externa (por ejemplo ``v.variant_id`` o ``af.variant_id``). Es siempre un
    literal del código, nunca texto del usuario; los valores van como
    parámetros para evitar inyección SQL.
    """

    conditions = []
    parameters = []

    if "rs_id" in filters:
        rs_number = filters["rs_id"][2:]
        conditions.append(
            f"""EXISTS (
                SELECT 1 FROM external_identifier ei_filter
                WHERE ei_filter.variant_id = {variant_column}
                  AND lower(ei_filter.namespace) = 'dbsnp'
                  AND lower(ei_filter.accession) IN (%s, %s)
            )"""
        )
        parameters.extend([filters["rs_id"].lower(), rs_number])

    if "gene" in filters:
        conditions.append(
            f"""EXISTS (
                SELECT 1 FROM variant_annotation va_filter
                WHERE va_filter.variant_id = {variant_column}
                  AND upper(va_filter.gene_symbol) = %s
            )"""
        )
        parameters.append(filters["gene"])

    if "chromosome" in filters:
        chromosome = filters["chromosome"]
        aliases = ["M", "MT"] if chromosome in {"M", "MT"} else [chromosome]
        conditions.append(
            f"""EXISTS (
                SELECT 1 FROM variant_placement vp_filter
                WHERE vp_filter.variant_id = {variant_column}
                  AND upper(regexp_replace(vp_filter.contig, '^chr', '', 'i')) = ANY(%s)
            )"""
        )
        parameters.append(aliases)

    return conditions, parameters


def extract_filters(question):
    """Extrae filtros explícitos para las entidades del esquema GenomIA."""

    result = lx.extract(
        text_or_documents=validate_question(question),
        prompt_description=PROMPT,
        examples=EXAMPLES,
        model_id=EXTRACTION_MODEL,
        model_url=OLLAMA_BASE_URL,
        language_model_params={"timeout": int(OLLAMA_TIMEOUT)},
        show_progress=False,
    )
    filters = {}

    for extraction in result.extractions:
        category = extraction.extraction_class
        value = extraction.extraction_text.strip()

        if category == "rs_id":
            match = re.fullmatch(r"rs\s*0*(\d+)", value, re.IGNORECASE)
            if match:
                filters["rs_id"] = f"rs{int(match.group(1))}"
        elif category == "gene" and re.fullmatch(r"[A-Za-z0-9.-]+", value):
            filters["gene"] = value.upper()
        elif category == "chromosome":
            match = re.fullmatch(
                r"(?:chr(?:omosome)?\s*)?(\d{1,2}|X|Y|M|MT)",
                value,
                re.IGNORECASE,
            )
            if match:
                filters["chromosome"] = match.group(1).upper()

    return filters


def search_structured(question, k=5):
    """Busca variantes y anotaciones mediante filtros exactos en GenomIA.

    ``variant`` es la identidad principal. Los filtros usan ``EXISTS`` para no
    duplicar variantes cuando tienen múltiples identificadores, placements o
    anotaciones.
    """

    filters = extract_filters(question)
    if not filters:
        return filters, []

    conditions, parameters = build_variant_conditions(filters, "v.variant_id")

    sql = f"""
        SELECT
            v.variant_id, v.canonical_name, v.variant_type, v.vrs_id, v.status,
            COALESCE((
                SELECT jsonb_agg(DISTINCT jsonb_build_object(
                    'accession', ei.accession, 'version', ei.version,
                    'status', ei.status, 'is_primary', ei.is_primary
                ))
                FROM external_identifier ei
                WHERE ei.variant_id = v.variant_id
                  AND lower(ei.namespace) = 'dbsnp'
            ), '[]'::jsonb) AS dbsnp_identifiers,
            COALESCE((
                SELECT jsonb_agg(DISTINCT jsonb_build_object(
                    'assembly', vp.reference_assembly, 'contig', vp.contig,
                    'start_pos', vp.start_pos, 'end_pos', vp.end_pos,
                    'reference_allele', vp.reference_allele,
                    'alternate_allele', vp.alternate_allele,
                    'is_canonical', vp.is_canonical
                ))
                FROM variant_placement vp
                WHERE vp.variant_id = v.variant_id
            ), '[]'::jsonb) AS placements,
            COALESCE((
                SELECT jsonb_agg(DISTINCT jsonb_build_object(
                    'annotation_type', va.annotation_type,
                    'gene_symbol', va.gene_symbol, 'transcript_id', va.transcript_id,
                    'consequence', va.consequence,
                    'hgvs', va.payload->>'hgvs',
                    'protein_change', va.payload->>'protein_change',
                    'allele', va.payload->>'allele',
                    'clinical_significance', va.clinical_significance,
                    'conditions', va.payload->'conditions',
                    'evidence_level', va.evidence_level, 'citation_id', va.citation_id,
                    'source_name', va.source_name, 'source_version', va.source_version
                ))
                FROM variant_annotation va
                WHERE va.variant_id = v.variant_id
            ), '[]'::jsonb) AS annotations
        FROM variant v
        WHERE {' AND '.join(conditions)}
        ORDER BY v.canonical_name NULLS LAST, v.variant_id
        LIMIT %s
    """
    parameters.append(max(1, min(int(k), 50)))

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, parameters)
            rows = cur.fetchall()

    return filters, rows


if __name__ == "__main__":
    question = input("Pregunta: ")
    filters, rows = search_structured(question)
    print("\nFiltros identificados:")
    print(filters)
    print("\nResultados de PostgreSQL:")
    for row in rows:
        print(row)
