"""Consultas de frecuencia alélica poblacional para GenomIA."""

from search_variant import build_variant_conditions, connect, extract_filters


MAX_POPULATION_CHARS = 128  # Largo máximo de population.name en el esquema.


def build_privacy_notice(rows):
    """Genera un aviso cuando hay frecuencias de poblaciones enmascaradas.

    En el esquema GenomIA, ``population.is_masked`` indica que las frecuencias
    provienen de genomas enmascarados o procesados para preservar la
    privacidad. Esas filas se pueden mostrar, pero el asistente debe
    advertirlo explícitamente al usuario.
    """

    masked = sorted({
        row["population_code"] for row in rows if row.get("is_masked_population")
    })

    if not masked:
        return None

    return (
        "Las frecuencias de las poblaciones "
        f"{', '.join(masked)} provienen de genomas enmascarados o procesados "
        "para preservar la privacidad. Son datos agregados: indícalo al "
        "usuario y no intentes inferir información sobre individuos."
    )


def list_populations():
    """Catálogo de poblaciones (código y nombre) para orientar al LLM."""

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT code, name FROM population ORDER BY code")
            return cur.fetchall()


def available_populations(filters):
    """Códigos de población con frecuencias para las variantes filtradas."""

    conditions, parameters = build_variant_conditions(filters, "af.variant_id")
    if not conditions:
        return []

    sql = f"""
        SELECT DISTINCT p.code
        FROM allele_frequency af
        JOIN population p ON p.population_id = af.population_id
        WHERE {' AND '.join(conditions)}
        ORDER BY p.code
    """

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, parameters)
            return [row["code"] for row in cur.fetchall()]


def search_population_frequencies(question, population=None, k=20):
    """Busca frecuencias alélicas por variante y población.

    ``population`` acepta opcionalmente un código estable (por ejemplo, CHL)
    o el nombre de una población. Si se omite, busca en todas las poblaciones
    disponibles para las variantes encontradas.
    """

    filters = extract_filters(question)
    if not filters:
        return filters, []

    conditions, parameters = build_variant_conditions(filters, "af.variant_id")

    population_value = population.strip() if isinstance(population, str) else ""
    if len(population_value) > MAX_POPULATION_CHARS:
        raise ValueError("El nombre o código de población es demasiado largo.")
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

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, parameters)
            rows = cur.fetchall()

    return filters, rows
