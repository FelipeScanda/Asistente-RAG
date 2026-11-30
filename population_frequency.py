"""Consultas de frecuencia alélica poblacional para GenomIA."""

import psycopg
from psycopg.rows import dict_row

from search_variant import DATABASE_URL, extract_filters


def search_population_frequencies(question, population=None, k=20):
    """Busca frecuencias alélicas por variante y población.

    ``population`` acepta opcionalmente un código estable (por ejemplo, CHL)
    o el nombre de una población. Si se omite, busca en todas las poblaciones
    disponibles para las variantes encontradas.
    """

    filters = extract_filters(question)
    if not filters:
        return filters, []

    conditions = []
    parameters = []

    if "rs_id" in filters:
        rs_number = filters["rs_id"][2:]
        conditions.append(
            """EXISTS (
                SELECT 1 FROM external_identifier ei_filter
                WHERE ei_filter.variant_id = af.variant_id
                  AND lower(ei_filter.namespace) = 'dbsnp'
                  AND lower(ei_filter.accession) IN (%s, %s)
            )"""
        )
        parameters.extend([filters["rs_id"].lower(), rs_number])

    if "gene" in filters:
        conditions.append(
            """EXISTS (
                SELECT 1 FROM variant_annotation va_filter
                WHERE va_filter.variant_id = af.variant_id
                  AND upper(va_filter.gene_symbol) = %s
            )"""
        )
        parameters.append(filters["gene"])

    if "chromosome" in filters:
        chromosome = filters["chromosome"]
        aliases = ["M", "MT"] if chromosome in {"M", "MT"} else [chromosome]
        conditions.append(
            """EXISTS (
                SELECT 1 FROM variant_placement vp_filter
                WHERE vp_filter.variant_id = af.variant_id
                  AND upper(regexp_replace(vp_filter.contig, '^chr', '', 'i')) = ANY(%s)
            )"""
        )
        parameters.append(aliases)

    population_value = population.strip() if population else ""
    if population_value:
        conditions.append("(upper(p.code) = upper(%s) OR lower(p.name) = lower(%s))")
        parameters.extend([population_value, population_value])

    sql = f"""
        SELECT
            af.frequency_id,
            af.variant_id,
            v.canonical_name,
            v.variant_type,
            COALESCE((
                SELECT jsonb_agg(DISTINCT ei.accession)
                FROM external_identifier ei
                WHERE ei.variant_id = af.variant_id
                  AND lower(ei.namespace) = 'dbsnp'
            ), '[]'::jsonb) AS dbsnp_identifiers,
            p.code AS population_code,
            p.name AS population_name,
            p.geographic_region,
            p.is_internal AS is_internal_population,
            p.is_masked AS is_masked_population,
            af.source_name,
            af.source_version,
            af.allele,
            af.allele_count,
            af.allele_number,
            af.allele_frequency,
            af.homozygote_count,
            af.heterozygote_count,
            af.sample_count,
            dr.name AS release_name,
            dr.version AS release_version
        FROM allele_frequency af
        JOIN population p ON p.population_id = af.population_id
        JOIN variant v ON v.variant_id = af.variant_id
        LEFT JOIN data_release dr ON dr.release_id = af.release_id
        WHERE {' AND '.join(conditions)}
        ORDER BY p.code, af.source_name, af.source_version, af.allele
        LIMIT %s
    """
    parameters.append(max(1, min(int(k), 100)))

    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, parameters)
            rows = cur.fetchall()

    return filters, rows
