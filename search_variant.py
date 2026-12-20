"""Búsqueda estructurada del catálogo de variantes de GenomIA."""

import re

import langextract as lx
import psycopg
from psycopg.rows import dict_row

from config import (
    DATABASE_URL,
    DB_CONNECT_TIMEOUT,
    DB_STATEMENT_TIMEOUT_MS,
    EXTRACTION_MODEL,
    OLLAMA_BASE_URL,
    OLLAMA_NUM_CTX,
    OLLAMA_TIMEOUT,
)


MAX_RESULTS = 50
# Tope de tokens de la respuesta de LangExtract (el JSON esperado usa < 100).
# Evita generaciones repetitivas que, con un contexto grande, podían durar
# minutos hasta agotar el timeout.
EXTRACTION_MAX_OUTPUT_TOKENS = 512
MAX_REGION_BP = 10_000_000   # Ventana máxima de una búsqueda por región.
MAX_TEXT_FILTER_CHARS = 128

CHROMOSOME_PATTERN = re.compile(
    r"(?:chr(?:omosome)?|cromosoma)?\s*(\d{1,2}|X|Y|M|MT)", re.IGNORECASE
)
GENE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,63}")
# Etiqueta con que las evidencias nombran una variante: "<nombre canónico>
# (rs1, rs2)" (ver evidence.py). En la evaluación (M-05-T3 de preguntas-v2) el
# modelo copió la etiqueta completa como identificador y la búsqueda no
# encontró nada, porque la etiqueta no es un identificador de la base.
VARIANT_LABEL_PATTERN = re.compile(
    r"(?P<name>.+?)\s*\((?P<rs_ids>rs\d+(?:\s*,\s*rs\d+)*)\)", re.IGNORECASE
)

# Términos de significancia clínica de ClinVar (como los publica dbSNP) que se
# aceptan como filtro. Cualquier otro valor se rechaza con un mensaje que
# indica omitir el filtro: el modelo tendía a usarlo para *preguntar* la
# significancia ("clinical-significance") y obtenía cero resultados.
CLINICAL_SIGNIFICANCE_TERMS = {
    "pathogenic", "likely-pathogenic", "pathogenic-low-penetrance", "low-penetrance",
    "benign", "likely-benign", "uncertain-significance", "conflicting-interpretations-of-pathogenicity",
    "risk-factor", "likely-risk-allele", "drug-response", "association", "protective", "affects",
}
CLINICAL_SIGNIFICANCE_SYNONYMS = {
    "vus": "uncertain-significance",
    "uncertain": "uncertain-significance",
    "conflicting": "conflicting-interpretations-of-pathogenicity",
}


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


def normalize_chromosome(value):
    """'chr8', 'cromosoma 8', '8' -> '8'; 'MT' y 'M' se conservan."""

    match = CHROMOSOME_PATTERN.fullmatch(str(value).strip())
    if not match:
        return None
    chromosome = match.group(1).upper()
    if chromosome.isdigit() and not 1 <= int(chromosome) <= 22:
        return None
    return chromosome


def _clean_text(value, name):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} debe ser texto.")
    value = value.strip()
    if len(value) > MAX_TEXT_FILTER_CHARS:
        raise ValueError(f"{name} es demasiado largo.")
    return value or None


def normalize_explicit_filters(
    gene=None, chromosome=None, start=None, end=None, identifier=None,
    clinical_significance=None, condition=None, consequence=None,
):
    """Valida los filtros que el LLM entrega como argumentos explícitos.

    Lanza ``ValueError`` con un mensaje claro si algún valor no es válido.
    """

    filters = {}

    gene = _clean_text(gene, "gen")
    if gene:
        if not GENE_PATTERN.fullmatch(gene):
            raise ValueError(f"'{gene}' no es un símbolo de gen válido.")
        filters["gene"] = gene.upper()

    chromosome = _clean_text(None if chromosome is None else str(chromosome), "cromosoma")
    if chromosome:
        normalized = normalize_chromosome(chromosome)
        if normalized is None:
            raise ValueError(f"'{chromosome}' no es un cromosoma válido.")
        filters["chromosome"] = normalized

    if start is not None or end is not None:
        if "chromosome" not in filters:
            raise ValueError("Una búsqueda por región necesita el cromosoma.")
        start = int(start if start is not None else end)
        end = int(end if end is not None else start)
        if start < 1 or end < start:
            raise ValueError("La región debe cumplir 1 <= inicio <= fin.")
        if end - start > MAX_REGION_BP:
            raise ValueError(f"La región no puede superar {MAX_REGION_BP:,} pares de bases.")
        filters["start"], filters["end"] = start, end

    identifier = _clean_text(identifier, "identificador")
    if identifier:
        label = VARIANT_LABEL_PATTERN.fullmatch(identifier)
        if label:
            # Etiqueta copiada de una evidencia: con un solo rsID se busca por
            # él; con varios, por el nombre canónico que los precede.
            rs_ids = re.split(r"\s*,\s*", label.group("rs_ids"))
            identifier = rs_ids[0] if len(rs_ids) == 1 else label.group("name").strip()
        match = re.fullmatch(r"rs\s*0*(\d+)", identifier, re.IGNORECASE)
        if match:
            filters["rs_id"] = f"rs{int(match.group(1))}"
        else:
            filters["identifier"] = identifier

    clinical_significance = _clean_text(clinical_significance, "significancia clínica")
    if clinical_significance and re.search(r"[,;/]|\s(y|o|and|or)\s", clinical_significance):
        raise ValueError(
            "significancia_clinica acepta un solo término y sirve solo para filtrar "
            "variantes (por ejemplo, 'variantes patogénicas'). Para conocer la "
            "significancia clínica de una variante, omite este filtro y usa identificador."
        )
    if clinical_significance:
        term = re.sub(r"[\s_]+", "-", clinical_significance.lower())
        term = CLINICAL_SIGNIFICANCE_SYNONYMS.get(term, term)
        if term not in CLINICAL_SIGNIFICANCE_TERMS:
            raise ValueError(
                f"'{clinical_significance}' no es un término de significancia clínica de "
                f"ClinVar ({', '.join(sorted(CLINICAL_SIGNIFICANCE_TERMS))}). Este filtro "
                "solo sirve para filtrar variantes; para conocer la significancia "
                "clínica de una variante, omite este filtro y usa identificador."
            )
        filters["clinical_significance"] = term

    for key, value, name in (
        ("condition", condition, "condición"),
        ("consequence", consequence, "consecuencia"),
    ):
        value = _clean_text(value, name)
        if value:
            filters[key] = value

    if "condition" in filters and not looks_like_condition(filters["condition"]):
        # En la verificación, el modelo llenó condicion con el rsID consultado
        # o con "pathogenic" al preguntar por la significancia de una variante.
        raise ValueError(
            f"'{filters['condition']}' no es una condición (enfermedad o rasgo). Para "
            "conocer la significancia clínica o las condiciones de una variante, omite "
            "condicion y significancia_clinica y usa solo identificador."
        )

    return filters


IDENTIFIER_LIKE = re.compile(r"^(rs\s*\d+|[A-Z]{2}_\d+(\.\d+)?:[cgnmpr]\..+)$", re.IGNORECASE)


def looks_like_condition(text):
    """False si el texto es un identificador o un término de significancia."""

    term = re.sub(r"[\s_]+", "-", text.strip().lower())
    if IDENTIFIER_LIKE.match(text.strip()):
        return False
    return CLINICAL_SIGNIFICANCE_SYNONYMS.get(term, term) not in CLINICAL_SIGNIFICANCE_TERMS


IDENTIFIER_KEYS = ("rs_id", "identifier")


def identifier_only(filters):
    """Filtros reducidos al identificador, o None si no aplica relajarlos.

    Sirve cuando se pidió una variante concreta con filtros adicionales que
    no dejaron resultados: buscar solo por el identificador permite informar
    que la variante existe y mostrar sus anotaciones reales.
    """

    kept = {key: filters[key] for key in IDENTIFIER_KEYS if key in (filters or {})}
    if kept and len(kept) < len(filters):
        return kept
    return None


# Filtros que ubican variantes por sí solos (sin ellos, quitar la condición
# devolvería variantes cualesquiera).
LOCATING_KEYS = ("gene", "chromosome")


def without_condition(filters):
    """Filtros sin la condición, o None si no aplica relajarlos.

    En la evaluación (B-001 de ``pv2-prompt3`` y ``pv2-check``), a "¿qué
    variantes patogénicas del gen HBB hay?" el modelo agregó por su cuenta
    ``condicion=beta-thalassemia``; sin resultados, respondió que no había
    variantes patogénicas de HBB. Solo se relaja si queda un gen o un
    cromosoma: con solo una significancia ("drug-response" + "diabetes"),
    quitar la condición mostraría variantes no relacionadas.
    """

    if "condition" not in (filters or {}):
        return None
    kept = {key: value for key, value in filters.items() if key != "condition"}
    return kept if any(key in kept for key in LOCATING_KEYS) else None


CONDITION_STOPWORDS = {
    "a", "an", "and", "by", "due", "for", "in", "of", "on", "or", "the", "to", "with",
    "con", "de", "del", "el", "en", "la", "las", "los", "por", "y",
}


def condition_patterns(text):
    """Patrones de palabra para buscar una condición sin exigir la frase exacta.

    Cada palabra se reduce a un prefijo (se quitan hasta 3 letras finales,
    mínimo 5) y debe aparecer al inicio de una palabra del nombre de la
    condición. Así "familial hyperinsulinism" encuentra "Hyperinsulinemic
    hypoglycemia, familial, 2". Las palabras solo contienen [a-z0-9], por lo
    que los patrones son seguros como expresión regular.
    """

    patterns = []
    for token in re.findall(r"[a-z0-9]+", text.lower()):
        if token in CONDITION_STOPWORDS:
            continue
        if token.isdigit():
            patterns.append(rf"\m{token}\M")
        else:
            prefix = token if len(token) < 6 else token[:max(5, len(token) - 3)]
            patterns.append(rf"\m{prefix}")
    return patterns


def similar_conditions(text, limit=5):
    """Condiciones de la base parecidas a ``text`` (para sugerirlas al LLM)."""

    import difflib

    patterns = condition_patterns(text) or [re.escape(text.lower())]
    visible = published_variant_condition("va.variant_id")
    sql = f"""
        SELECT DISTINCT condition_name
        FROM variant_annotation va
        CROSS JOIN LATERAL jsonb_array_elements_text(
            CASE WHEN jsonb_typeof(va.payload->'conditions') = 'array'
                 THEN va.payload->'conditions' ELSE '[]'::jsonb END
        ) AS condition_name
        WHERE condition_name ~* ANY(%s) AND {visible}
        LIMIT 2000
    """
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, [patterns])
            candidates = [row["condition_name"] for row in cur.fetchall()]

    query = text.lower()
    # \\m y \\M son límites de palabra de PostgreSQL; en Python es \\b.
    python_patterns = [re.compile(p.replace("\\m", r"\b").replace("\\M", r"\b"), re.IGNORECASE)
                       for p in patterns]
    candidates.sort(
        key=lambda name: (
            -sum(bool(pattern.search(name)) for pattern in python_patterns),
            -difflib.SequenceMatcher(None, query, name.lower()).ratio(),
        )
    )
    return candidates[:limit]


def like_pattern(text):
    """Patrón ILIKE que trata %, _ y \\ del usuario como texto literal."""

    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def published_variant_condition(variant_column):
    """La variante es visible si no pertenece a ningún release o si al menos
    uno de sus releases está publicado (excluye datos en borrador)."""

    return f"""(
        NOT EXISTS (
            SELECT 1 FROM release_variant rv_pub
            WHERE rv_pub.variant_id = {variant_column}
        )
        OR EXISTS (
            SELECT 1 FROM release_variant rv_pub
            JOIN data_release dr_pub ON dr_pub.release_id = rv_pub.release_id
            WHERE rv_pub.variant_id = {variant_column}
              AND dr_pub.status = 'published'
        )
    )"""


def published_frequency_condition(frequency_alias):
    """Frecuencias externas (sin release) o de un release publicado."""

    return f"""(
        {frequency_alias}.release_id IS NULL
        OR EXISTS (
            SELECT 1 FROM data_release dr_pub
            WHERE dr_pub.release_id = {frequency_alias}.release_id
              AND dr_pub.status = 'published'
        )
    )"""


def connection_options(conninfo, statement_timeout_ms):
    """Parámetro ``options`` de libpq con ``statement_timeout`` agregado.

    Conserva las opciones que ya traiga la cadena de conexión (por ejemplo un
    ``search_path``): pasar ``options`` a ``psycopg.connect`` reemplaza el de
    la cadena, no lo combina.
    """

    existing = psycopg.conninfo.conninfo_to_dict(conninfo).get("options", "")
    return f"{existing} -c statement_timeout={int(statement_timeout_ms)}".strip()


def connect():
    """Abre una conexión de SOLO LECTURA a GenomIA, con filas como diccionarios.

    El asistente, la evaluación y el chequeo del clúster solo consultan: con
    ``read_only`` PostgreSQL rechaza cualquier INSERT, UPDATE, DELETE o DDL en
    esta conexión, aunque el usuario de la base tuviera permisos de escritura.

    Cada consulta tiene un tiempo máximo (``GENOMIA_DB_STATEMENT_TIMEOUT_MS``):
    si lo supera, PostgreSQL la cancela (``QueryCanceled``) y la herramienta
    devuelve un error al LLM (``rag.run_tool``) en vez de dejarla corriendo.
    """

    conn = psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row,
        connect_timeout=DB_CONNECT_TIMEOUT,
        options=connection_options(DATABASE_URL, DB_STATEMENT_TIMEOUT_MS),
    )
    conn.read_only = True
    return conn


def build_variant_conditions(filters, variant_column):
    """Construye condiciones SQL a partir de los filtros normalizados.

    Filtros: rs_id, identifier (cualquier catálogo o HGVS), gene, chromosome,
    start/end (región, requiere chromosome), clinical_significance,
    condition y consequence.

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

    if "start" in filters:
        chromosome = filters["chromosome"]
        aliases = ["M", "MT"] if chromosome in {"M", "MT"} else [chromosome]
        conditions.append(
            f"""EXISTS (
                SELECT 1 FROM variant_placement vp_region
                WHERE vp_region.variant_id = {variant_column}
                  AND upper(regexp_replace(vp_region.contig, '^chr', '', 'i')) = ANY(%s)
                  AND vp_region.start_pos <= %s
                  AND vp_region.end_pos >= %s
            )"""
        )
        parameters.extend([aliases, filters["end"], filters["start"]])

    if "identifier" in filters:
        conditions.append(
            f"""(
                EXISTS (
                    SELECT 1 FROM external_identifier ei_any
                    WHERE ei_any.variant_id = {variant_column}
                      AND lower(ei_any.accession) = lower(%s)
                )
                OR EXISTS (
                    SELECT 1 FROM variant_annotation va_hgvs
                    WHERE va_hgvs.variant_id = {variant_column}
                      AND lower(va_hgvs.payload->>'hgvs') = lower(%s)
                )
                OR EXISTS (
                    SELECT 1 FROM variant v_name
                    WHERE v_name.variant_id = {variant_column}
                      AND (lower(v_name.canonical_name) = lower(%s)
                           OR lower(v_name.vrs_id) = lower(%s))
                )
            )"""
        )
        parameters.extend([filters["identifier"]] * 4)

    if "clinical_significance" in filters:
        # Coincidencia por palabras completas dentro de cada etiqueta: el
        # término "pathogenic" encuentra "pathogenic" y "likely-pathogenic",
        # pero no "conflicting-interpretations-of-pathogenicity". El término
        # ya fue validado como [a-z-], por lo que es seguro en la regex.
        conditions.append(
            f"""EXISTS (
                SELECT 1 FROM variant_annotation va_clin
                CROSS JOIN LATERAL unnest(
                    string_to_array(va_clin.clinical_significance, ';')
                ) AS significance_label
                WHERE va_clin.variant_id = {variant_column}
                  AND lower(trim(significance_label)) ~ %s
            )"""
        )
        parameters.append(f"(^|-){filters['clinical_significance']}(-|$)")

    if "condition" in filters:
        conditions.append(
            f"""EXISTS (
                SELECT 1 FROM variant_annotation va_cond
                CROSS JOIN LATERAL jsonb_array_elements_text(
                    CASE WHEN jsonb_typeof(va_cond.payload->'conditions') = 'array'
                         THEN va_cond.payload->'conditions' ELSE '[]'::jsonb END
                ) AS condition_name
                WHERE va_cond.variant_id = {variant_column}
                  AND condition_name ~* ALL(%s)
            )"""
        )
        parameters.append(
            condition_patterns(filters["condition"]) or [re.escape(filters["condition"].lower())]
        )

    if "consequence" in filters:
        conditions.append(
            f"""EXISTS (
                SELECT 1 FROM variant_annotation va_cons
                WHERE va_cons.variant_id = {variant_column}
                  AND va_cons.consequence ILIKE %s
            )"""
        )
        parameters.append(like_pattern(filters["consequence"]))

    return conditions, parameters


def extract_filters(question):
    """Extrae filtros explícitos para las entidades del esquema GenomIA."""

    result = lx.extract(
        text_or_documents=validate_question(question),
        prompt_description=PROMPT,
        examples=EXAMPLES,
        model_id=EXTRACTION_MODEL,
        model_url=OLLAMA_BASE_URL,
        language_model_params={
            "timeout": int(OLLAMA_TIMEOUT),
            "num_ctx": OLLAMA_NUM_CTX,
            "max_output_tokens": EXTRACTION_MAX_OUTPUT_TOKENS,
        },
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
        elif category == "gene" and GENE_PATTERN.fullmatch(value):
            filters["gene"] = value.upper()
        elif category == "chromosome":
            chromosome = normalize_chromosome(value)
            if chromosome:
                filters["chromosome"] = chromosome

    return filters


def merge_filters(question, explicit=None):
    """Combina lo que LangExtract extrae de la pregunta con los filtros
    explícitos del LLM. Los explícitos tienen prioridad."""

    explicit = explicit or {}
    # Sin texto de pregunta (el LLM entregó solo filtros explícitos) no hay
    # nada que extraer con LangExtract.
    has_question = isinstance(question, str) and question.strip()
    filters = extract_filters(question) if has_question else {}

    # Si el LLM entrega un identificador o una región, el rsID o cromosoma que
    # LangExtract encuentre en la pregunta podría contradecirlos.
    if "identifier" in explicit:
        filters.pop("rs_id", None)
    filters.update(explicit)
    return filters


def search_structured(question, k=5, explicit=None):
    """Busca variantes y anotaciones mediante filtros exactos en GenomIA.

    ``explicit`` contiene filtros ya validados por
    ``normalize_explicit_filters``. ``variant`` es la identidad principal; los
    filtros usan ``EXISTS`` para no duplicar variantes con múltiples
    identificadores, ubicaciones o anotaciones. Cada fila incluye
    ``total_matches`` con el total de coincidencias antes del límite.
    """

    filters = merge_filters(question, explicit)
    if not filters:
        return filters, []

    conditions, parameters = build_variant_conditions(filters, "v.variant_id")
    conditions.append(published_variant_condition("v.variant_id"))

    if "start" in filters:
        order_by = """(
            SELECT min(vp_order.start_pos) FROM variant_placement vp_order
            WHERE vp_order.variant_id = v.variant_id
        ), v.variant_id"""
    else:
        order_by = "v.canonical_name NULLS LAST, v.variant_id"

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
            ), '[]'::jsonb) AS annotations,
            count(*) OVER () AS total_matches
        FROM variant v
        WHERE {' AND '.join(conditions)}
        ORDER BY {order_by}
        LIMIT %s
    """
    parameters.append(max(1, min(int(k), MAX_RESULTS)))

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
