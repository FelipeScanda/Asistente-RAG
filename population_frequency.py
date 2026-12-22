"""Consultas de frecuencia alélica poblacional para GenomIA."""

from search_variant import (
    build_variant_conditions,
    connect,
    merge_filters,
    published_frequency_condition,
    published_variant_condition,
)


MAX_POPULATION_CHARS = 128  # Largo máximo de population.name en el esquema.
MAX_FREQUENCY_ROWS = 100
MAX_COMPARISON_ROWS = 50


def build_privacy_notice(rows):
    """Genera un aviso cuando hay frecuencias de poblaciones enmascaradas.

    En el esquema GenomIA, ``population.is_masked`` indica que las frecuencias
    provienen de genomas enmascarados o procesados para preservar la
    privacidad. Esas filas se pueden mostrar, pero el asistente debe
    advertirlo explícitamente al usuario.
    """

    masked = set()
    for row in rows:
        if row.get("is_masked_population"):
            masked.add(row["population_code"])
        # Filas de comparación: una columna por población.
        for side in ("a", "b"):
            if row.get(f"{side}_is_masked"):
                masked.add(row[f"{side}_code"])
    masked = sorted(masked)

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


def population_catalog():
    """Descripción de cada población con datos agregados de cobertura.

    No consulta participantes: solo la tabla population y los conteos de
    frecuencias publicadas.
    """

    sql = f"""
        SELECT
            p.code, p.name, p.description, p.geographic_region,
            p.is_internal, p.is_masked,
            parent.code AS parent_code,
            count(DISTINCT af.variant_id) AS variants_with_frequency,
            max(af.sample_count) AS max_sample_count,
            COALESCE(
                array_agg(DISTINCT af.source_name) FILTER (WHERE af.source_name IS NOT NULL),
                ARRAY[]::text[]
            ) AS sources
        FROM population p
        LEFT JOIN population parent ON parent.population_id = p.parent_population_id
        LEFT JOIN allele_frequency af
               ON af.population_id = p.population_id
              AND {published_frequency_condition("af")}
        GROUP BY p.population_id, parent.code
        ORDER BY p.code
    """
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()


def population_labels(rows):
    """Nombres legibles de poblaciones, agrupados por cohorte.

    ``rows`` son filas del catálogo (``code``, ``name``). Los nombres "X - Y"
    se juntan: "Cohorte chilena sintética (Centro, Norte, Sur, Total)". Los
    códigos (SYN_CHL_CENTRO) no le dicen nada al usuario.
    """

    groups = {}
    for row in rows:
        name = row.get("name") or row["code"]
        base, separator, part = name.partition(" - ")
        parts = groups.setdefault(base.strip(), [])
        if separator and part.strip() not in parts:
            parts.append(part.strip())
    return [f"{base} ({', '.join(parts)})" if parts else base for base, parts in groups.items()]


def population_summary(rows, others=3):
    """Frase corta sobre las poblaciones de la base, sin listarlas todas.

    Nombra la cohorte interna con más variantes (con sus subgrupos) y las
    ``others`` poblaciones externas con más variantes. ``rows`` es
    ``population_catalog()``; sin datos publicados, una población no cuenta.
    """

    def coverage(row):
        return -(row.get("variants_with_frequency") or 0)

    rows = sorted((row for row in rows if row.get("variants_with_frequency")), key=coverage)
    internal = [row for row in rows if row.get("is_internal") and not row.get("is_masked")]
    external = [row for row in rows if not row.get("is_internal")]
    named = []
    if internal:
        root = internal[0].get("parent_code") or internal[0]["code"]
        family = [row for row in internal if root in (row["code"], row.get("parent_code"))]
        named += population_labels(sorted(family, key=lambda row: row["code"]))
    if external:
        shown = ", ".join(population_labels(external[:others]))
        named.append(f"otras, como {shown}" if named else shown)
    return " y ".join(named)


def available_populations(filters):
    """Códigos de población con frecuencias para las variantes filtradas."""

    conditions, parameters = build_variant_conditions(filters, "af.variant_id")
    if not conditions:
        return []
    conditions.append(published_frequency_condition("af"))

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


def published_variant_exists(filters):
    """Indica si alguna variante publicada cumple los filtros.

    Distingue "la variante no existe en GenomIA" de "la variante existe pero
    no tiene frecuencias": sin esta distinción, un identificador no
    reconocido se informaba como "ninguna población tiene datos".
    """

    conditions, parameters = build_variant_conditions(filters, "v.variant_id")
    if not conditions:
        return False
    conditions.append(published_variant_condition("v.variant_id"))

    sql = f"""
        SELECT EXISTS (
            SELECT 1 FROM variant v
            WHERE {' AND '.join(conditions)}
        ) AS found
    """

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, parameters)
            return bool(cur.fetchone()["found"])


def search_population_frequencies(question, population=None, k=20, explicit=None):
    """Busca frecuencias alélicas por variante y población.

    ``population`` acepta opcionalmente un código estable (por ejemplo,
    SYN_CHL_SUR) o el nombre de una población. Si se omite, busca en todas las
    poblaciones disponibles para las variantes encontradas. ``explicit``
    contiene filtros validados (por ejemplo, la variante de un turno anterior
    que el LLM entrega en una pregunta de seguimiento).
    """

    filters = merge_filters(question, explicit)
    if not filters:
        return filters, []

    conditions, parameters = build_variant_conditions(filters, "af.variant_id")
    conditions.append(published_frequency_condition("af"))
    conditions.append(published_variant_condition("af.variant_id"))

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
    parameters.append(max(1, min(int(k), MAX_FREQUENCY_ROWS)))

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, parameters)
            rows = cur.fetchall()

    return filters, rows


def _population_side(alias, code_parameter):
    """Subconsulta con las frecuencias publicadas de una población."""

    return f"""
        SELECT af.variant_id, af.allele, af.allele_count, af.allele_number,
               af.allele_frequency, af.sample_count, af.source_name,
               af.source_version, p.code, p.name, p.is_masked
        FROM allele_frequency af
        JOIN population p ON p.population_id = af.population_id
        WHERE upper(p.code) = upper({code_parameter})
          AND af.allele_frequency IS NOT NULL
          AND {published_frequency_condition("af")}
    """


def compare_frequencies(question, population_a, population_b, explicit=None, k=10):
    """Compara la frecuencia de cada alelo entre dos poblaciones.

    Devuelve (filtros, filas, códigos_inexistentes). Las filas se ordenan por
    la diferencia absoluta de frecuencia, de mayor a menor. Si la consulta no
    tiene filtros de variante, compara todas las variantes con datos en ambas
    poblaciones.
    """

    codes = []
    for value in (population_a, population_b):
        code = value.strip() if isinstance(value, str) else ""
        if not code or len(code) > MAX_POPULATION_CHARS:
            raise ValueError("Debes indicar dos códigos de población válidos.")
        codes.append(code)

    known = {row["code"].upper() for row in list_populations()}
    missing = [code for code in codes if code.upper() not in known]
    filters = merge_filters(question, explicit)
    if missing:
        return filters, [], missing

    conditions, parameters = build_variant_conditions(filters, "v.variant_id")
    conditions.append(published_variant_condition("v.variant_id"))

    sql = f"""
        WITH side_a AS ({_population_side("a", "%s")}),
             side_b AS ({_population_side("b", "%s")})
        SELECT
            v.variant_id, v.canonical_name,
            COALESCE((
                SELECT jsonb_agg(DISTINCT ei.accession)
                FROM external_identifier ei
                WHERE ei.variant_id = v.variant_id AND lower(ei.namespace) = 'dbsnp'
            ), '[]'::jsonb) AS dbsnp_identifiers,
            a.allele,
            a.code AS a_code, a.name AS a_name, a.is_masked AS a_is_masked,
            a.allele_count AS a_allele_count, a.allele_number AS a_allele_number,
            a.allele_frequency AS a_frequency, a.sample_count AS a_sample_count,
            a.source_name AS a_source, a.source_version AS a_source_version,
            b.code AS b_code, b.name AS b_name, b.is_masked AS b_is_masked,
            b.allele_count AS b_allele_count, b.allele_number AS b_allele_number,
            b.allele_frequency AS b_frequency, b.sample_count AS b_sample_count,
            b.source_name AS b_source, b.source_version AS b_source_version,
            a.allele_frequency - b.allele_frequency AS difference,
            count(*) OVER () AS total_matches
        FROM side_a a
        JOIN side_b b ON b.variant_id = a.variant_id AND b.allele = a.allele
        JOIN variant v ON v.variant_id = a.variant_id
        WHERE {' AND '.join(conditions) if conditions else 'TRUE'}
        ORDER BY abs(a.allele_frequency - b.allele_frequency) DESC, v.canonical_name
        LIMIT %s
    """
    all_parameters = [codes[0], codes[1], *parameters, max(1, min(int(k), MAX_COMPARISON_ROWS))]

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, all_parameters)
            rows = cur.fetchall()

    return filters, rows, []
