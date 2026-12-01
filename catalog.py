"""Consultas agregadas del catálogo GenomIA: resumen por gen y releases.

Solo usan tablas de información genética (variant, variant_annotation,
variant_placement, allele_frequency, population, data_release,
release_variant). No consultan participantes, muestras ni genotipos.
"""

from search_variant import (
    GENE_PATTERN,
    connect,
    published_frequency_condition,
    published_variant_condition,
)


MAX_EXAMPLE_VARIANTS = 10
MAX_TOP_CONDITIONS = 10


def normalize_gene(gene):
    if not isinstance(gene, str) or not GENE_PATTERN.fullmatch(gene.strip()):
        raise ValueError("Debes indicar un símbolo de gen válido, por ejemplo LPL.")
    return gene.strip().upper()


def gene_summary(gene):
    """Resumen agregado de las variantes de un gen.

    Devuelve ``None`` si el gen no tiene variantes visibles en GenomIA.
    """

    gene = normalize_gene(gene)
    visible = published_variant_condition("va.variant_id")
    gene_variants = f"""
        SELECT DISTINCT va.variant_id
        FROM variant_annotation va
        WHERE upper(va.gene_symbol) = %(gene)s AND {visible}
    """

    queries = {
        "total": f"SELECT count(*) AS n FROM ({gene_variants}) g",
        "location": f"""
            SELECT vp.reference_assembly, vp.contig,
                   min(vp.start_pos) AS start_pos, max(vp.end_pos) AS end_pos
            FROM variant_placement vp
            WHERE vp.variant_id IN ({gene_variants})
            GROUP BY vp.reference_assembly, vp.contig
            ORDER BY count(*) DESC
        """,
        "types": f"""
            SELECT v.variant_type AS label, count(*) AS n
            FROM variant v WHERE v.variant_id IN ({gene_variants})
            GROUP BY v.variant_type ORDER BY n DESC
        """,
        "consequences": f"""
            SELECT va.consequence AS label, count(DISTINCT va.variant_id) AS n
            FROM variant_annotation va
            WHERE upper(va.gene_symbol) = %(gene)s AND va.consequence IS NOT NULL
              AND va.variant_id IN ({gene_variants})
            GROUP BY va.consequence ORDER BY n DESC
        """,
        "significances": f"""
            SELECT trim(label) AS label, count(DISTINCT va.variant_id) AS n
            FROM variant_annotation va
            CROSS JOIN LATERAL unnest(string_to_array(va.clinical_significance, ';')) AS label
            WHERE va.variant_id IN ({gene_variants})
            GROUP BY trim(label) ORDER BY n DESC
        """,
        "conditions": f"""
            SELECT condition_name AS label, count(DISTINCT va.variant_id) AS n
            FROM variant_annotation va
            CROSS JOIN LATERAL jsonb_array_elements_text(
                CASE WHEN jsonb_typeof(va.payload->'conditions') = 'array'
                     THEN va.payload->'conditions' ELSE '[]'::jsonb END
            ) AS condition_name
            WHERE va.variant_id IN ({gene_variants})
            GROUP BY condition_name ORDER BY n DESC, condition_name
            LIMIT {MAX_TOP_CONDITIONS}
        """,
        "frequency": f"""
            SELECT count(DISTINCT af.variant_id) AS variants_with_frequency,
                   COALESCE(array_agg(DISTINCT p.code) FILTER (WHERE p.code IS NOT NULL),
                            ARRAY[]::text[]) AS populations
            FROM allele_frequency af
            JOIN population p ON p.population_id = af.population_id
            WHERE af.variant_id IN ({gene_variants})
              AND {published_frequency_condition("af")}
        """,
        "examples": f"""
            SELECT v.canonical_name,
                   (SELECT ei.accession FROM external_identifier ei
                    WHERE ei.variant_id = v.variant_id AND lower(ei.namespace) = 'dbsnp'
                    ORDER BY ei.is_primary DESC LIMIT 1) AS rs_id
            FROM variant v WHERE v.variant_id IN ({gene_variants})
            ORDER BY v.canonical_name NULLS LAST
            LIMIT {MAX_EXAMPLE_VARIANTS}
        """,
    }

    summary = {"gene": gene}
    with connect() as conn:
        with conn.cursor() as cur:
            for name, sql in queries.items():
                cur.execute(sql, {"gene": gene})
                summary[name] = cur.fetchall()

    summary["total"] = summary["total"][0]["n"]
    if summary["total"] == 0:
        return None
    summary["frequency"] = summary["frequency"][0]
    return summary


def published_releases():
    """Releases publicados con su tamaño (variantes y frecuencias)."""

    sql = """
        SELECT dr.release_id, dr.name, dr.version, dr.status, dr.reference_assembly,
               dr.description, dr.frozen_at, dr.created_at,
               (SELECT count(*) FROM release_variant rv
                WHERE rv.release_id = dr.release_id) AS variant_count,
               (SELECT count(*) FROM allele_frequency af
                WHERE af.release_id = dr.release_id) AS frequency_count
        FROM data_release dr
        WHERE dr.status = 'published'
        ORDER BY dr.created_at DESC, dr.name
    """
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()
