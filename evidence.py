"""Normalización de resultados en evidencias citables.

Cada herramienta devuelve datos con formatos distintos (filas SQL, artículos
de PubMed). Este módulo los convierte en un formato común:

    {
        "key": "pubmed:12345",        # identidad para deduplicar
        "source_type": "pubmed",      # genomia_variant, genomia_frequency,
                                      # genomia_comparison, genomia_population,
                                      # genomia_gene_summary, genomia_release,
                                      # sequence_ontology, nhgri_glossary,
                                      # clinvar_docs, pubmed
        "content": "...",             # texto con campos etiquetados para el LLM
        "citation": "...",            # referencia que se muestra al usuario
        "url": "..." | None,
        "data": {...},                # datos originales (solo para el registro)
    }

``EvidenceRegistry`` asigna a cada evidencia un número estable durante la
sesión, evita duplicados y limita cuánto texto nuevo llega al LLM.
``finalize_answer`` valida las citas [n] de la respuesta y agrega las
referencias desde el código, para que el modelo no pueda inventarlas.
"""

import re

from sequence_ontology import spanish_definition


NOT_REPORTED = "no informado"

# Aminoácidos en código de una letra (notación HGVS p.) → (tres letras, nombre).
AMINO_ACIDS = {
    "A": ("Ala", "alanina"), "R": ("Arg", "arginina"), "N": ("Asn", "asparagina"),
    "D": ("Asp", "ácido aspártico"), "C": ("Cys", "cisteína"), "Q": ("Gln", "glutamina"),
    "E": ("Glu", "ácido glutámico"), "G": ("Gly", "glicina"), "H": ("His", "histidina"),
    "I": ("Ile", "isoleucina"), "L": ("Leu", "leucina"), "K": ("Lys", "lisina"),
    "M": ("Met", "metionina"), "F": ("Phe", "fenilalanina"), "P": ("Pro", "prolina"),
    "S": ("Ser", "serina"), "T": ("Thr", "treonina"), "W": ("Trp", "triptófano"),
    "Y": ("Tyr", "tirosina"), "V": ("Val", "valina"),
}
PROTEIN_SUBSTITUTION = re.compile(r"^p\.\(?([A-Z])(\d+)([A-Z*=])\)?$")


def _value(value):
    """Representa valores vacíos de forma explícita para el LLM."""

    if value is None or value == "":
        return NOT_REPORTED
    return str(value)


def _truncate(text, max_chars):
    if len(text) <= max_chars:
        return text
    return f"{text[:max_chars].rstrip()}…"


def _dbsnp_ids(identifiers):
    """Acepta tanto objetos {accession, status} como textos simples.

    Los rsID fusionados o retirados se marcan para que el modelo sepa que no
    son el identificador vigente.
    """

    ids = []
    for identifier in identifiers or []:
        if isinstance(identifier, dict):
            accession = identifier.get("accession")
            status = identifier.get("status")
            if accession and status and status != "active":
                accession = f"{accession} [{status}]"
        else:
            accession = identifier
        if accession and str(accession) not in ids:
            ids.append(str(accession))
    return ids


def _conditions_text(conditions):
    """Cada condición entre comillas angulares.

    Muchos nombres de ClinVar contienen comas ("Pregnancy loss, recurrent,
    susceptibility to, 2"); unidos solo con comas, el modelo los partía en
    condiciones inexistentes.
    """

    names = [str(name) for name in conditions or [] if name]
    return ", ".join(f"«{name}»" for name in names) or None


def protein_change_text(change):
    """Traduce un cambio proteico de una letra (p.E504K) a palabras.

    El modelo traducía los aminoácidos de memoria ("cambia glutamato por
    lisina"); el juez lo marcaba sin respaldo y a veces era incorrecto. Esta
    traducción es una tabla fija (código de una letra de la IUPAC), no
    conocimiento del modelo. Devuelve el texto original si no es una
    sustitución simple.
    """

    match = PROTEIN_SUBSTITUTION.match(str(change or "").strip())
    if not match:
        return change
    ref, position, alt = match.groups()
    if ref not in AMINO_ACIDS:
        return change
    ref3, ref_name = AMINO_ACIDS[ref]
    if alt == "*":
        meaning = f"{ref_name} en la posición {position} pasa a un codón de término (stop)"
        alt3 = "Ter"
    elif alt in ("=", ref):
        meaning = f"{ref_name} en la posición {position} no cambia (cambio sinónimo)"
        alt3 = ref3
    elif alt in AMINO_ACIDS:
        alt3, alt_name = AMINO_ACIDS[alt]
        meaning = f"{ref_name} en la posición {position} cambia a {alt_name}"
    else:
        return change
    return f"{change} (p.{ref3}{position}{alt3}: {meaning})"


COMPLEMENT = {"A": "T", "T": "A", "C": "G", "G": "C"}
CODING_SUBSTITUTION = re.compile(r":[cn]\.\S*?[ACGT]>([ACGT])$")


def hgvs_text(annotation):
    """HGVS, avisando cuando sus letras no son las del alelo.

    ``allele`` usa la hebra del genoma y la notación ``c.`` la del gen. En un
    gen de la hebra inversa son letras complementarias: en rs6025, c.1601G>T
    es el alelo A, y el modelo escribía "Alelo T: p.R534L", que es el cambio
    de otro alelo (DEV-M-06-T1 y T4 de pdev-revision-v100s-2026-12-22).
    """

    hgvs, allele = annotation.get("hgvs"), annotation.get("allele")
    match = CODING_SUBSTITUTION.search(hgvs or "")
    if match and COMPLEMENT.get(allele) == match.group(1):
        return f"{hgvs} (letras de la hebra del gen; en el genoma, alelo {allele})"
    return hgvs


def _annotation_text(annotation, include_allele=True, short=False):
    """Describe una anotación mostrando solo los campos con valor.

    ``short`` omite el transcrito si el HGVS ya lo nombra: en una variante con
    varios alelos se repetía en cada uno y alargaba la ficha.
    """

    transcript = annotation.get("transcript_id")
    if short and transcript and str(annotation.get("hgvs") or "").startswith(f"{transcript}:"):
        transcript = None
    fields = [
        ("alelo", annotation.get("allele") if include_allele else None),
        ("gen", annotation.get("gene_symbol")),
        ("transcrito", transcript),
        ("HGVS", hgvs_text(annotation)),
        ("cambio proteico", protein_change_text(annotation.get("protein_change"))),
        ("consecuencia", annotation.get("consequence")),
        ("significancia clínica", annotation.get("clinical_significance")),
        ("condiciones", _conditions_text(annotation.get("conditions"))),
        ("estado de revisión", annotation.get("evidence_level")),
        ("registro", annotation.get("citation_id")),
    ]
    details = ", ".join(f"{label} {value}" for label, value in fields if value)
    kind = annotation.get("annotation_type")
    source = f"{_value(annotation.get('source_name'))} {_value(annotation.get('source_version'))}"
    header = f"Anotación {kind} ({source})" if kind else f"Anotación ({source})"
    return f"{header}: {details or 'sin detalles'}."


def _frequency_text(frequency):
    if frequency is None:
        return NOT_REPORTED
    number = round(float(frequency), 4)
    return f"{number:.4f} ({number * 100:.2f} %)"


def _rest_text(frequency):
    """Lo que suman los demás alelos, para no leer "más común" al revés.

    El modelo decía que un alelo de 28 % era "más común que el de
    referencia"; la resta la hace el código.
    """

    if frequency is None:
        return ""
    rest = round(1 - float(frequency), 4)
    return f" (los demás alelos de esta posición, incluido el de referencia, suman {rest * 100:.2f} %)"


def _placement_lines(placements):
    """Agrupa las ubicaciones por posición y lista sus alelos alternativos.

    En GenomIA, una variante multialélica (por ejemplo rs4986893 G>A/T) es un
    solo registro con una ubicación por alelo alternativo. Mostrar cada
    ubicación por separado hacía que el modelo hablara de "varias variantes".
    """

    groups = {}
    for placement in placements:
        key = tuple(
            _value(placement.get(field))
            for field in ("assembly", "contig", "start_pos", "end_pos", "reference_allele")
        )
        groups.setdefault(key, []).append(placement)

    lines = []
    for (assembly, contig, start, end, reference), group in groups.items():
        group.sort(key=lambda p: (not p.get("is_canonical"), str(p.get("alternate_allele"))))
        alternates = ", ".join(
            _value(p.get("alternate_allele")) + (" (canónico)" if p.get("is_canonical") else "")
            for p in group
        )
        plural = "s alternativos" if len(group) > 1 else " alternativo"
        lines.append(
            f"Ubicación: ensamblaje {assembly}, cromosoma {contig}, posición {start}-{end}, "
            f"alelo de referencia {reference}, alelo{plural} {alternates}."
        )
    return lines


def _allele_order(placements, annotations):
    """Alelos alternativos en orden: canónico primero, luego el resto."""

    ordered = sorted(
        placements, key=lambda p: (not p.get("is_canonical"), str(p.get("alternate_allele")))
    )
    alleles = [p.get("alternate_allele") for p in ordered if p.get("alternate_allele")]
    alleles += sorted({a.get("allele") for a in annotations if a.get("allele")} - set(alleles))
    return list(dict.fromkeys(alleles))


def _annotation_lines(placements, annotations):
    """Anotaciones agrupadas bajo el alelo al que corresponden.

    Con una lista plana el modelo atribuía la significancia clínica de un
    alelo a otro; agrupar por alelo y decir cuándo un alelo no tiene
    significancia clínica deja explícito a qué alelo se refiere cada dato.

    Con varios alelos, el cambio proteico va antes que la significancia
    clínica: queda junto al nombre del alelo y, si la ficha se corta, no es lo
    que se pierde (rs1042522, I-014 de pv2-revision-v100s-2026-12-22: sin el
    cambio del alelo T, el modelo repitió el del alelo A).
    """

    alleles = _allele_order(placements, annotations)
    multiallelic = len(alleles) > 1
    has_clinical = any(a.get("clinical_significance") and a.get("allele") for a in annotations)

    lines = []
    for allele in alleles:
        own = [a for a in annotations if a.get("allele") == allele]
        if multiallelic:
            own.sort(key=lambda a: a.get("annotation_type") != "functional_consequence")
        texts = [_annotation_text(a, include_allele=False, short=multiallelic) for a in own]
        if multiallelic and has_clinical and not any(a.get("clinical_significance") for a in own):
            texts.append("Sin anotación de significancia clínica para este alelo.")
        if texts:
            lines.append(f"Alelo {allele}: {' '.join(texts)}")

    without_allele = [a for a in annotations if not a.get("allele")]
    if without_allele:
        texts = " ".join(_annotation_text(a, include_allele=False) for a in without_allele)
        lines.append(f"Anotaciones sin alelo especificado: {texts}")
    return lines


CODING_NAME = re.compile(r"\bc\.[^\s():]+")


def _coding_name(text):
    """Parte ``c.`` de un nombre o de un HGVS ("c.499G>A"), o None."""

    match = CODING_NAME.search(str(text or ""))
    return match.group(0) if match else None


def variant_evidence(row):
    """Convierte una fila de ``search_structured`` en evidencia."""

    name = row.get("canonical_name") or str(row["variant_id"])
    rs_ids = _dbsnp_ids(row.get("dbsnp_identifiers"))
    label = f"{name} ({', '.join(rs_ids)})" if rs_ids else name
    placements = row.get("placements") or []
    annotations = row.get("annotations") or []

    lines = [
        f"Variante {label}. Tipo: {_value(row.get('variant_type'))}. "
        f"Estado: {_value(row.get('status'))}."
    ]

    alleles = _allele_order(placements, annotations)
    if len(alleles) > 1:
        lines.append(
            f"Es una sola variante (un registro) con {len(alleles)} alelos alternativos "
            f"en la misma posición ({', '.join(alleles)}); cada alelo tiene sus propias "
            "anotaciones."
        )

    lines.extend(_placement_lines(placements))

    sources = [
        f"{_value(a.get('source_name'))} {_value(a.get('source_version'))}" for a in annotations
    ]
    lines.extend(_annotation_lines(placements, annotations))

    if not annotations:
        lines.append("Sin anotaciones de gen, consecuencia ni significancia clínica.")
    elif not any(a.get("gene_symbol") for a in annotations):
        # Sin esta frase el modelo completaba el gen de memoria (rs1333049 →
        # "PHF1", inventado).
        lines.append("Gen: ninguna anotación de la base asigna un gen a esta variante.")

    citation = f"Base GenomIA: variante {label}"
    if sources:
        citation += f"; anotaciones de {', '.join(dict.fromkeys(sources))}"

    return {
        "key": f"genomia:variant:{row['variant_id']}",
        "source_type": "genomia_variant",
        "content": " ".join(lines),
        "citation": f"{citation}.",
        "url": None,
        "data": row,
    }


def _carriers_text(row):
    """Personas portadoras (heterocigotos + homocigotos), si hay datos.

    El modelo confundía "frecuencia alélica 14 %" con "14 % de las personas";
    entregar el número de portadores evita que tenga que calcularlo.
    """

    homozygotes = row.get("homozygote_count")
    heterozygotes = row.get("heterozygote_count")
    individuals = row.get("sample_count")
    if homozygotes is None or heterozygotes is None or not individuals:
        return ""
    carriers = homozygotes + heterozygotes
    return (
        f"Personas portadoras del alelo (heterocigotos + homocigotos): {carriers} de "
        f"{individuals} individuos ({carriers / individuals * 100:.2f} %). "
    )


def frequency_evidence(row):
    """Convierte una fila de ``search_population_frequencies`` en evidencia.

    Las etiquetas distinguen alelos de individuos, porque el modelo tendía a
    confundir ``allele_number`` (alelos totales) con el número de muestras.
    """

    name = row.get("canonical_name") or str(row["variant_id"])
    rs_ids = _dbsnp_ids(row.get("dbsnp_identifiers"))
    label = f"{name} ({', '.join(rs_ids)})" if rs_ids else name

    population = (
        f"{row['population_code']} ({_value(row.get('population_name'))}, "
        f"región {_value(row.get('geographic_region'))})"
    )
    if row.get("is_masked_population"):
        population += ", población enmascarada"

    source = f"{_value(row.get('source_name'))} {_value(row.get('source_version'))}"
    release = (
        f"{row['release_name']} {_value(row.get('release_version'))}"
        if row.get("release_name") else NOT_REPORTED
    )

    carriers = _carriers_text(row)
    content = (
        f"Frecuencia alélica de la variante {label} en la población {population}. "
        f"Alelo {_value(row.get('allele'))}: frecuencia alélica (proporción de copias "
        f"del alelo, no de personas) {_frequency_text(row.get('allele_frequency'))}"
        f"{_rest_text(row.get('allele_frequency'))}; "
        f"copias del alelo observadas (allele_count): {_value(row.get('allele_count'))}; "
        f"alelos totales analizados (allele_number): {_value(row.get('allele_number'))}; "
        f"individuos analizados (sample_count): {_value(row.get('sample_count'))}; "
        f"homocigotos: {_value(row.get('homozygote_count'))}; "
        f"heterocigotos: {_value(row.get('heterozygote_count'))}. "
        f"{carriers}"
        f"Fuente: {source}. Release: {release}."
    )

    return {
        "key": f"genomia:frequency:{row['frequency_id']}",
        "source_type": "genomia_frequency",
        "content": content,
        "citation": (
            f"Base GenomIA: frecuencia de {label} en {row['population_code']}; "
            f"fuente {source}; release {release}."
        ),
        "url": None,
        "data": row,
    }


# Número de referencia suelto de un artículo ("…as reported [12].") que el
# modelo podría tomar por una cita de evidencia. No toca la notación HGVS
# pegada a una letra o corchete ("c.1210-12T[5]").
BRACKET_REFERENCE = re.compile(r"(?<![\w\]])\[(\d+(?:\s*[,\-–]\s*\d+)*)\]")


def external_text(text):
    """Texto de terceros (PubMed) como dato en una sola línea.

    *Learning LangChain*, cap. 9 (inyección indirecta): el texto que llega
    de fuera no debe poder imitar la estructura del resultado. Sin saltos de
    línea no puede simular una línea "Nota:" o una evidencia "[n]"; los
    números de referencia sueltos pasan a "(ref. n)". En las 159 fichas de
    PubMed guardadas hasta el 2026-12-20 no había saltos de línea ni texto
    con forma de instrucción, y la única "[n]" era notación HGVS (no cambia).
    """

    if not text:
        return text
    text = "".join(ch if ch.isprintable() or ch in "\n\t" else " " for ch in str(text))
    text = " ".join(text.split())
    return BRACKET_REFERENCE.sub(r"(ref. \1)", text)


def pubmed_evidence(source):
    """Convierte un artículo de ``search_pubmed`` en evidencia."""

    title = (external_text(source.get("title")) or "").rstrip(". ") or None
    content = (
        f"Artículo: {_value(title)}. "
        f"Revista: {_value(external_text(source.get('journal')))}. "
        f"Fecha: {_value(external_text(source.get('publication_date')))}. "
        f"Resumen: {external_text(source.get('abstract')) or 'sin resumen disponible'}"
    )

    return {
        "key": f"pubmed:{source['id']}",
        "source_type": "pubmed",
        "content": content,
        "citation": source.get("reference") or f"PMID: {source['id']}",
        "url": source.get("url"),
        "data": source,
    }


def _yes_no(value):
    return "sí" if value else "no"


def _variant_label(row):
    name = row.get("canonical_name") or str(row["variant_id"])
    rs_ids = _dbsnp_ids(row.get("dbsnp_identifiers"))
    return f"{name} ({', '.join(rs_ids)})" if rs_ids else name


def comparison_evidence(row):
    """Comparación de un alelo entre dos poblaciones (``compare_frequencies``)."""

    label = _variant_label(row)
    sides = []
    for side in ("a", "b"):
        masked = ", población enmascarada" if row.get(f"{side}_is_masked") else ""
        sides.append(
            f"{row[f'{side}_code']} ({_value(row.get(f'{side}_name'))}{masked}): "
            f"frecuencia {_frequency_text(row.get(f'{side}_frequency'))}, "
            f"{_value(row.get(f'{side}_allele_count'))} copias del alelo de "
            f"{_value(row.get(f'{side}_allele_number'))} alelos analizados, "
            f"individuos analizados {_value(row.get(f'{side}_sample_count'))}, "
            f"fuente {_value(row.get(f'{side}_source'))} {_value(row.get(f'{side}_source_version'))}"
        )

    difference = float(row["difference"])
    b_frequency = float(row["b_frequency"])
    ratio = (
        f"{float(row['a_frequency']) / b_frequency:.2f}" if b_frequency > 0
        else "no calculable (frecuencia 0 en la segunda población)"
    )
    content = (
        f"Comparación de frecuencias de la variante {label}, alelo {row['allele']}. "
        f"{sides[0]}. {sides[1]}. "
        f"Diferencia {row['a_code']} menos {row['b_code']}: {difference:+.4f} "
        f"({difference * 100:+.2f} puntos porcentuales). "
        f"Razón {row['a_code']}/{row['b_code']}: {ratio}. "
        "Es una comparación descriptiva, sin prueba estadística."
    )

    return {
        "key": f"genomia:comparison:{row['variant_id']}:{row['allele']}:{row['a_code']}:{row['b_code']}",
        "source_type": "genomia_comparison",
        "content": content,
        "citation": (
            f"Base GenomIA: frecuencias de {label} en {row['a_code']} "
            f"({_value(row.get('a_source'))}) y {row['b_code']} ({_value(row.get('b_source'))})."
        ),
        "url": None,
        "data": row,
    }


def population_evidence(row):
    """Descripción de una población (``population_catalog``)."""

    content = (
        f"Población {row['code']}: {_value(row.get('name'))}. "
        f"Descripción: {_value(row.get('description'))}. "
        f"Región: {_value(row.get('geographic_region'))}. "
        f"Cohorte interna de GenomIA: {_yes_no(row.get('is_internal'))}. "
        f"Enmascarada: {_yes_no(row.get('is_masked'))}. "
        f"Población padre: {_value(row.get('parent_code'))}. "
        f"Variantes con frecuencia publicada: {_value(row.get('variants_with_frequency'))}. "
        f"Individuos analizados (máximo informado): {_value(row.get('max_sample_count'))}. "
        f"Fuentes: {', '.join(row.get('sources') or []) or NOT_REPORTED}."
    )
    return {
        "key": f"genomia:population:{row['code']}",
        "source_type": "genomia_population",
        "content": content,
        "citation": f"Base GenomIA: población {row['code']} ({_value(row.get('name'))}).",
        "url": None,
        "data": row,
    }


def _counts(rows):
    return ", ".join(f"{row['label']} ({row['n']})" for row in rows) or NOT_REPORTED


def gene_summary_evidence(summary):
    """Resumen agregado de un gen (``gene_summary``)."""

    locations = "; ".join(
        f"{row['reference_assembly']} cromosoma {row['contig']}:{row['start_pos']}-{row['end_pos']}"
        for row in summary["location"]
    ) or NOT_REPORTED
    examples = ", ".join(
        f"{row['canonical_name']}" + (f" ({row['rs_id']})" if row.get("rs_id") else "")
        for row in summary["examples"]
    )
    frequency = summary["frequency"]
    content = (
        f"Resumen del gen {summary['gene']} en GenomIA. "
        f"Variantes registradas: {summary['total']}. "
        f"Ubicación de las variantes: {locations}. "
        f"Tipos de variante (n.º de variantes): {_counts(summary['types'])}. "
        f"Consecuencias (n.º de variantes): {_counts(summary['consequences'])}. "
        f"Significancias clínicas (n.º de variantes): {_counts(summary['significances'])}. "
        f"Condiciones más frecuentes (n.º de variantes): {_counts(summary['conditions'])}. "
        f"Variantes con frecuencias poblacionales: {frequency['variants_with_frequency']} "
        f"(poblaciones: {', '.join(frequency['populations']) or NOT_REPORTED}). "
        f"Ejemplos de variantes: {examples or NOT_REPORTED}."
    )
    return {
        "key": f"genomia:gene_summary:{summary['gene']}",
        "source_type": "genomia_gene_summary",
        "content": content,
        "citation": f"Base GenomIA: resumen del gen {summary['gene']} ({summary['total']} variantes).",
        "url": None,
        "data": summary,
    }


def release_evidence(row):
    """Descripción de un release publicado (``published_releases``)."""

    content = (
        f"Release {row['name']} versión {row['version']}: estado {row['status']}, "
        f"ensamblaje {_value(row.get('reference_assembly'))}, "
        f"variantes incluidas {row['variant_count']}, "
        f"frecuencias calculadas en el release {row['frequency_count']}, "
        f"congelado el {_value(row.get('frozen_at'))}. "
        f"Descripción: {_value(row.get('description'))}"
    )
    return {
        "key": f"genomia:release:{row['release_id']}",
        "source_type": "genomia_release",
        "content": content,
        "citation": f"Base GenomIA: release {row['name']} {row['version']}.",
        "url": None,
        "data": row,
    }


def concept_evidence(term, sources, parents=()):
    """Definición de un término del glosario de conceptos (``definir_concepto``).

    El texto deja claro qué tipo de texto es (``definition_type``): una
    definición (SO, NHGRI), una descripción de uso de ClinVar, una
    clasificación que ClinVar no define y remite a otra norma, o la regla de
    un registro agregado. Así el modelo no presenta como definición lo que
    ClinVar solo remite a ACMG/AMP.
    """

    source = term["source"]
    meta = sources.get(source, {})
    version = _value(meta.get("version"))
    if source == "SO":
        evidence = ontology_evidence(term, parents, version)
        evidence["data"] = term
        return evidence

    if source == "NHGRI":
        name = term["name"] + (f" ({term['name_es']})" if term.get("name_es") else "")
        if term.get("definition_es"):
            text = f'Definición oficial en español: "{term["definition_es"]}"'
        else:
            text = f'Definición oficial (en inglés): "{term["definition"]}"'
        return {
            "key": f"concept:{term['id']}",
            "source_type": "nhgri_glossary",
            "content": (f"Término del glosario del NHGRI (Talking Glossary) {name}. {text} "
                        f"Fuente: NHGRI Talking Glossary, {version}."),
            "citation": f"NHGRI Talking Glossary: {name}. Courtesy: National Human Genome Research Institute.",
            "url": term.get("url_es") or term.get("url"),
            "data": term,
        }

    kind = term.get("classification", "")
    label = f"«{term['name']}» ({kind.replace('_', ' ')})" if kind else f"«{term['name']}»"
    definition_type = term.get("definition_type")
    if definition_type == "delegated":
        references = ", ".join(term.get("references") or []) or NOT_REPORTED
        text = (f"ClinVar no define la clasificación {label}: indica que se usa según otra "
                f'norma: "{term["definition"]}" Referencias de esa norma: {references}.')
    elif definition_type == "aggregate_rule":
        conditions = "; ".join(term.get("applies_when") or []) or NOT_REPORTED
        text = (f"Clasificación de ClinVar {label} para un registro con varias clasificaciones "
                f'enviadas: "{term["definition"]}" Se asigna cuando: {conditions}.')
    else:
        text = f'Clasificación de ClinVar {label}. Descripción de ClinVar (en inglés): "{term["definition"]}"'
    return {
        "key": f"concept:{term['id']}",
        "source_type": "clinvar_docs",
        "content": f"{text} Fuente: ClinVar, Representation of classifications, revisión {version}.",
        "citation": f"ClinVar, Representation of classifications (revisión {version}): {term['name']}.",
        "url": term.get("url"),
        "data": term,
    }


def ontology_evidence(term, parents, version, compact=False):
    """Definición oficial de un término de Sequence Ontology.

    Si hay una traducción fija (``sequence_ontology.spanish_definition``) se
    entrega solo en español: con el original en inglés, el modelo lo copiaba
    tal cual o lo traducía mal ("una secuencia de variante", pv3-base
    V3-L-003). Sin traducción se entrega textual en inglés.
    ``compact`` omite términos padre y sinónimos: es la forma breve que se
    adjunta a los resultados de variantes y genes.
    """

    def quoted(item):
        spanish = spanish_definition(item)
        return ("traducida al español", spanish) if spanish else ("en inglés", item["definition"])

    language, definition = quoted(term)
    if compact:
        # SNV llega junto a las consecuencias y el modelo le ponía la definición
        # de missense_variant (4 respuestas de pv2-revision-v100s-2026-12-22).
        role = (
            " (es el tipo de variante; el efecto en la proteína lo dice la consecuencia, no el tipo)"
            if term["name"] == "SNV" else ""
        )
        content = (
            f"Definición de Sequence Ontology de {term['name']} ({term['id']}){role}, "
            f'{language}: "{definition}" '
            f"Fuente: Sequence Ontology, versión {_value(version)}."
        )
    else:
        parent_texts = []
        for parent in parents:
            text = f"{parent['name']} ({parent['id']})"
            if parent.get("definition"):
                text += f', definido como "{quoted(parent)[1]}"'
            parent_texts.append(text)

        synonyms = ", ".join(term.get("synonyms") or []) or "ninguno"
        content = (
            f"Término de Sequence Ontology {term['name']} ({term['id']}). "
            f'Definición oficial ({language}): "{definition}" '
            f"Es un tipo de: {'; '.join(parent_texts) or NOT_REPORTED}. "
            f"Sinónimos en SO: {synonyms}. "
            f"Fuente: Sequence Ontology, versión {_value(version)}."
        )
    return {
        "key": f"so:{term['id']}",
        "source_type": "sequence_ontology",
        "content": content,
        "citation": f"Sequence Ontology ({_value(version)}): {term['name']} ({term['id']}).",
        "url": f"https://purl.obolibrary.org/obo/{term['id'].replace(':', '_')}",
        "data": term,
    }


class EvidenceRegistry:
    """Numera, deduplica y limita las evidencias de una conversación."""

    def __init__(self, max_evidence_chars, max_turn_chars):
        self.max_evidence_chars = max_evidence_chars
        self.max_turn_chars = max_turn_chars
        self.items = []          # evidencias en orden; id = posición + 1
        self.ids_by_key = {}
        self.turn_chars = 0

    def start_turn(self):
        self.turn_chars = 0

    def checkpoint(self):
        return len(self.items)

    def rollback(self, checkpoint):
        """Descarta evidencias de un turno fallido."""

        for item in self.items[checkpoint:]:
            del self.ids_by_key[item["key"]]
        del self.items[checkpoint:]

    def get(self, evidence_id):
        if 1 <= evidence_id <= len(self.items):
            return self.items[evidence_id - 1]
        return None

    def add_all(self, evidences):
        """Registra evidencias y devuelve (entregadas, omitidas_por_límite).

        Una evidencia repetida conserva su número original y no consume
        presupuesto, aunque se vuelve a mostrar para que el LLM la tenga a mano.
        """

        delivered = []
        omitted = 0

        for evidence in evidences:
            existing_id = self.ids_by_key.get(evidence["key"])
            if existing_id is not None:
                delivered.append(self.items[existing_id - 1])
                continue

            content = _truncate(evidence["content"], self.max_evidence_chars)
            if self.turn_chars + len(content) > self.max_turn_chars:
                omitted += 1
                continue

            self.turn_chars += len(content)
            item = {**evidence, "content": content, "id": len(self.items) + 1}
            if content != evidence["content"]:
                item["truncated"] = True
            self.items.append(item)
            self.ids_by_key[item["key"]] = item["id"]
            delivered.append(item)

        return delivered, omitted


CITATION_PATTERN = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\](?!\()")
REFERENCES_HEADING = re.compile(
    r"^\s*(?:#+\s*)?\**\s*(?:Referencias|Fuentes?|Bibliograf[ií]a)\s*:?\s*\**\s*:?\s*$",
    re.IGNORECASE | re.MULTILINE,
)


MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\((?:https?://|www\.)[^)\s]*\)")
BARE_URL = re.compile(r"(?:https?://|www\.)[^\s)\]]+")
CONSULTED_HEADING = "Fuentes consultadas"
MAX_CONSULTED_SOURCES = 5
BIBLIOGRAPHY_HEADING = "Artículos encontrados en PubMed"
BIBLIOGRAPHY_REQUEST = re.compile(
    r"\b(bibliograf\w*|referencias|art[ií]culos?|papers?|literatura|publicaciones)\b",
    re.IGNORECASE,
)


def asks_for_bibliography(question):
    """True si la pregunta pide bibliografía, artículos o literatura."""

    return bool(BIBLIOGRAPHY_REQUEST.search(question or ""))


def _reference_line(number, item):
    line = f"[{number}] {item['citation']}"
    if item.get("url") and item["url"] not in line:
        line += f" {item['url']}"
    return line


def strip_urls(text):
    """Elimina los enlaces que escribe el modelo; devuelve (texto, cantidad).

    Las URL válidas las agrega el código en "Referencias". El modelo llegó a
    inventar enlaces a revistas (DOI inexistentes), por lo que no se confía
    en ningún enlace escrito por él.
    """

    count = len(MARKDOWN_LINK.findall(text))
    text = MARKDOWN_LINK.sub(r"\1", text)
    count += len(BARE_URL.findall(text))
    text = BARE_URL.sub("", text)
    return text, count


# Correcciones de frases sin respaldo (fix_unsupported_phrases). Medidas
# sobre los juicios de Claude de corridas anteriores (ver README, "Flujo de una
# pregunta"): el nombre completo de un gen entre paréntesis y "missense cambia
# un solo nucleótido" casi nunca estaban en la evidencia.
GENE_IN_EVIDENCE = re.compile(r"\b(?:gen|Variante)\s+([A-Z][A-Z0-9-]{1,14})\b")
GENE_EXPANSION = re.compile(
    r"(\b([A-Z][A-Z0-9-]{1,14})(?:\*\*)?)\s*\(([A-Z][^()\n\[\]]{4,80}?)\)"
)
SENTENCE = re.compile(r"[^.\n]+(?:\.(?!\d)|\n|$)")
MISSENSE = re.compile(r"missense|cambio de sentido|sentido err[oó]neo", re.IGNORECASE)
ONE_NUCLEOTIDE = re.compile(
    r"\b(un|una)\s+(?:solo|sola|[uú]nico|[uú]nica)\s+(nucle[oó]tido|base|par de bases)\b",
    re.IGNORECASE,
)
SNV_MENTION = re.compile(r"\bSNVs?\b|single nucleotide|nucle[oó]tido [uú]nico", re.IGNORECASE)


SNV_EXPLANATION = re.compile(
    r"(?P<lead>,?\s*(?:lo\s+(?:que|cual)|que)\s+(?:significa|indica|quiere\s+decir)\s+que\s+)(?P<tail>.+)$"
)
# Rasgos de la definición de missense_variant, no de un SNV.
PROTEIN_EFFECT = re.compile(
    r"secuencia\s+de\s+(?:los\s+)?amino[aá]cidos|una\s+o\s+m[aá]s\s+bases|conserva\s+la\s+longitud",
    re.IGNORECASE,
)
SNV_MEANING = "en una posición de un solo nucleótido del ADN genómico existen distintas alternativas de secuencia"


def fix_snv_definition(text, snv_id):
    """Corrige "es un SNV, lo que significa que cambia la secuencia de aminoácidos".

    Un SNV es un cambio de una posición del ADN y puede no alterar la proteína;
    lo que el modelo escribe es la definición de missense_variant. La
    explicación se reemplaza por la de Sequence Ontology, citada con
    ``snv_id`` (el número de esa evidencia). Sin esa evidencia no se toca nada.
    Devuelve (texto, cambios), como ``fix_unsupported_phrases``.
    """

    changes = []
    if snv_id is None:
        return text, changes

    def fix_sentence(match):
        sentence = match.group(0)
        body = sentence.rstrip()
        explanation = SNV_EXPLANATION.search(body)
        # "p." a final de oración es un cambio proteico partido (p.R534Q).
        if not explanation or re.search(r"\bp\.$", body) or MISSENSE.search(body):
            return sentence
        if not SNV_MENTION.search(body[:explanation.start()]):
            return sentence
        if not PROTEIN_EFFECT.search(explanation["tail"]):
            return sentence
        end = "." if body.endswith(".") else ""
        fixed = f"{body[:explanation.start()]}{explanation['lead']}{SNV_MEANING} [{snv_id}]{end}"
        changes.append({"kind": "definicion_snv", "before": body.strip(), "after": fixed.strip()})
        return fixed + sentence[len(body):]

    return SENTENCE.sub(fix_sentence, text), changes


CODING_PROTEIN_PAIR = re.compile(
    r"(?P<coding>\bc\.[-*]?\d+[-+_\d]*[A-Za-z>]+)(?P<between>[*`$]*\s*\([*`$]*)"
    r"(?P<protein>p\.[A-Z]\d+[A-Z*=])"
)


def _variant_rows(items):
    """(número, fila) de las variantes de GenomIA entre las evidencias."""

    return [
        (item["id"], item["data"]) for item in items or []
        if item.get("source_type") == "genomia_variant" and isinstance(item.get("data"), dict)
    ]


def fix_protein_pairs(text, items):
    """Corrige "c.499G>A (p.E167*)", que une cambios de dos alelos.

    ``items`` son evidencias del registro. Si el cambio ``c.`` y el proteico
    son de la misma variante pero de alelos distintos, se reemplaza el ``c.``
    por el que la base registra para ese cambio proteico: el nombre del título
    (alelo canónico) es lo que el modelo copia de más. No se toca si el cambio
    proteico corresponde a más de un ``c.``. Devuelve (texto, cambios).
    """

    pairs = []
    for _, row in _variant_rows(items):
        by_protein = {}
        for annotation in row.get("annotations") or []:
            coding = _coding_name(annotation.get("hgvs"))
            if coding and annotation.get("protein_change"):
                by_protein.setdefault(annotation["protein_change"], set()).add(coding)
        pairs.append(by_protein)
    changes = []

    def fix_pair(match):
        coding, protein = match["coding"], match["protein"]
        for by_protein in pairs:
            right = by_protein.get(protein)
            if not right or coding not in set().union(*by_protein.values()):
                continue
            if coding in right or len(right) > 1:
                return match.group(0)
            fixed = f"{next(iter(right))}{match['between']}{protein}"
            changes.append({"kind": "alelo_cruzado", "before": match.group(0), "after": fixed})
            return fixed
        return match.group(0)

    return CODING_PROTEIN_PAIR.sub(fix_pair, text), changes


PATHOGENIC_TERM = re.compile(r"^(?:likely-)?pathogenic")
PATHOGENIC_STATED = re.compile(r"\bpathogenic\b|patog[eé]nic[ao]s?\b", re.IGNORECASE)
NOT_PATHOGENIC = re.compile(
    r"\b(?:no|ni|non|not|ninguna?|sin)\b[^.\n;:]{0,40}?(?:patog[eé]nic[ao]s?|pathogenic)\b",
    re.IGNORECASE,
)
NOT_PATHOGENIC_GLOSS = re.compile(
    r"\s*\((?:es decir,\s*)?(?:no|non|not)[\s-]+(?:es\s+)?(?:patog[eé]nic[ao]|pathogenic)\)"
    r"|,?\s+(?:aunque|pero|y)\s+no\s+(?:es|se\s+(?:considera|clasifica\s+como))\s+"
    r"(?:patog[eé]nic[ao]|pathogenic)(?=\s*(?:\[\d+\]\s*)?[.,;\n]|\s*$)",
    re.IGNORECASE,
)


def _variant_names(row):
    """Textos con que una respuesta puede nombrar la variante."""

    names = _dbsnp_ids(row.get("dbsnp_identifiers"))
    coding = _coding_name(row.get("canonical_name"))
    return [name.split(" [")[0] for name in names] + ([coding] if coding else [])


def _variant_passages(text, rows):
    """{número: fragmento de ``text`` que habla de esa variante}.

    Cada línea pertenece a la última variante nombrada; una línea que nombra
    varias pertenece a todas. Así, en una lista, "drug-response" de una
    variante no se atribuye a otra. Una variante sin nombrar no tiene
    fragmento, salvo que sea la única consultada.
    """

    if len(rows) == 1:
        return {rows[0][0]: text}
    passages, current = {}, []
    for line in text.splitlines():
        named = [
            number for number, row in rows
            if any(re.search(rf"(?<![\w.]){re.escape(n)}(?!\w)", line) for n in _variant_names(row))
        ]
        current = named or current
        for number in current:
            passages[number] = f"{passages.get(number, '')}\n{line}"
    return passages


def _states_term(term, passage):
    """¿El fragmento da esta significancia, en inglés o como "benigna"?"""

    if re.search(rf"(?<![\w-]){re.escape(term)}(?![\w-])", passage, re.IGNORECASE):
        return True
    return term == "benign" and re.search(
        r"(?<!probablemente )\bbenign[ao]\b", passage, re.IGNORECASE) is not None


def complete_significance(text, items):
    """Agrega la significancia pathogenic que la respuesta omitió.

    Un alelo puede tener varias significancias en ClinVar ("benign;
    pathogenic"). Si la respuesta da solo las otras, el usuario entiende lo
    contrario de lo que dice la base (rs1042522, I-014: "benign (no
    patogénica)"). Se agrega una nota citada con la lista completa y se quita
    esa glosa, o la frase "aunque no se considera patogénica", que la nota
    contradice. Solo actúa si la respuesta ya informa parte de la lista: no
    agrega significancias a quien preguntó por otra cosa.
    Devuelve (texto, cambios).
    """

    rows = _variant_rows(items)
    passages = _variant_passages(text, rows)
    notes, changes = [], []
    for number, row in rows:
        passage = passages.get(number)
        if not passage or PATHOGENIC_STATED.search(NOT_PATHOGENIC.sub("", passage)):
            continue
        label = (_variant_names(row) or [row.get("canonical_name")])[0]
        for annotation in row.get("annotations") or []:
            terms = [
                term.strip()
                for term in str(annotation.get("clinical_significance") or "").split(";")
            ]
            missing = [term for term in terms if PATHOGENIC_TERM.match(term)]
            if not missing or not any(
                _states_term(term, passage) for term in terms if term not in missing
            ):
                continue
            allele = annotation.get("allele")
            subject = f"el alelo {allele} de {label}" if allele else label
            notes.append(
                f"{subject} también figura como {' y '.join(missing)} "
                f"(lista completa: {'; '.join(terms)}) [{number}]"
            )
    if not notes:
        return text, changes

    fixed = NOT_PATHOGENIC_GLOSS.sub("", text) if len(rows) == 1 else text
    note = f"En la base, {'; '.join(notes)}."
    changes.append({"kind": "significancia_omitida", "before": "", "after": note})
    return add_before_references(fixed, note), changes


def fix_unsupported_phrases(text, evidence_texts):
    """Corrige dos frases que el modelo escribe de memoria; devuelve (texto, cambios).

    - El nombre completo de un gen entre paréntesis ("LDLR (Low-Density
      Lipoprotein Receptor)") se quita si no aparece en ninguna evidencia: la
      base solo tiene el símbolo. Solo para símbolos que la evidencia nombra
      como gen o variante, así que "SNV (Single Nucleotide Variant)" queda.
    - En una oración sobre missense_variant que no menciona SNV, "un solo
      nucleótido" se cambia por "una o más bases", que es lo que dice la
      definición de Sequence Ontology ("changes one or more bases") que el
      modelo cita.

    ``cambios`` es una lista de diccionarios (``kind``, ``before``, ``after``)
    para el registro del turno.
    """

    evidence = " ".join(evidence_texts or [])
    evidence_lower = evidence.lower()
    genes = set(GENE_IN_EVIDENCE.findall(evidence))
    changes = []

    def drop_expansion(match):
        symbol, expansion = match.group(2), match.group(3).strip()
        if symbol not in genes or not re.search(r"[a-z]", expansion):
            return match.group(0)
        if expansion.lower() in evidence_lower:
            return match.group(0)
        changes.append({"kind": "nombre_gen", "before": match.group(0), "after": match.group(1)})
        return match.group(1)

    text = GENE_EXPANSION.sub(drop_expansion, text)

    def fix_sentence(match):
        sentence = match.group(0)
        if not MISSENSE.search(sentence) or SNV_MENTION.search(sentence):
            return sentence
        fixed = ONE_NUCLEOTIDE.sub("una o más bases", sentence)
        if fixed != sentence:
            changes.append({"kind": "un_solo_nucleotido", "before": sentence.strip(),
                            "after": fixed.strip()})
        return fixed

    text = SENTENCE.sub(fix_sentence, text)
    return text, changes


# Nombres internos de herramientas en la respuesta (fix_tool_mentions). El
# modelo a veces le dice al usuario que use una herramienta ("puedes
# consultarlo con la herramienta `buscar_estructuradamente`"): el nombre no
# significa nada para el usuario, que además no puede llamarla. Cada
# herramienta tiene un nombre legible (con artículo) y la acción que el
# asistente ofrece hacer.
TOOL_PUBLIC_NAMES = {
    "buscar_estructuradamente": ("la búsqueda de variantes de GenomIA", "lo consulto en GenomIA"),
    "consultar_frecuencia_poblacional": ("la consulta de frecuencias de GenomIA", "lo consulto en GenomIA"),
    "comparar_frecuencias": ("la comparación de frecuencias de GenomIA", "lo comparo en GenomIA"),
    "resumir_gen": ("el resumen de genes de GenomIA", "lo consulto en GenomIA"),
    "listar_poblaciones": ("la lista de poblaciones de GenomIA", "lo consulto en GenomIA"),
    "consultar_release": ("la consulta de versiones de GenomIA", "lo consulto en GenomIA"),
    "definir_concepto": ("el glosario de conceptos", "lo busco en el glosario de conceptos"),
    "buscar_en_internet": ("la búsqueda en PubMed", "lo busco en PubMed"),
}
_TOOL_NAME = "|".join(sorted(TOOL_PUBLIC_NAMES, key=len, reverse=True))
TOOL_NAME = re.compile(rf"\b(?:{_TOOL_NAME})\b")
# Nombre con comillas invertidas y, si lo hay, "la herramienta" delante.
TOOL_MENTION = re.compile(
    rf"(?:\b(?:la|una)\s+)?(?:\bherramienta\s+)?`?\b({_TOOL_NAME})\b`?", re.IGNORECASE,
)
# Indicación al usuario: segunda persona, imperativo o recomendación ("puede"
# no, porque suele ser impersonal: "puede consultarse").
TOOL_DIRECTIVE = re.compile(
    r"\b(?:puedes|podr[ií]as|intenta|usa|utiliza|te recomiendo|te sugiero|recomiendo|"
    r"se recomienda|es necesario|debes|deber[ií]as)\b|(?<!la )(?<!una )\bconsulta\b",
    re.IGNORECASE,
)
# "mediante la herramienta X ..." hasta el final de la oración.
TOOL_MEANS = re.compile(
    rf"\s*,?\s*\b(?:mediante|usando|utilizando|con|a trav[eé]s de|por medio de)\s+"
    rf"(?:la\s+)?(?:herramienta\s+)?`?\b(?:{_TOOL_NAME})\b`?.*$",
    re.IGNORECASE | re.DOTALL,
)
# El nombre al comienzo de una línea de lista ("- resumir_gen: ...").
TOOL_LIST_ITEM = re.compile(rf"^[\s>*\-\d.)]*`?(?:{_TOOL_NAME})\b")


def replace_tool_names(text):
    """Reemplaza cada nombre interno de herramienta por su nombre legible.

    "la herramienta `resumir_gen`" → "el resumen de genes de GenomIA". La usa
    también el filtro de streaming, para que el nombre nunca se muestre.
    """

    # "a el" / "de el" no se contraen: la frase queda entendible y es raro.
    def public(match):
        name = TOOL_PUBLIC_NAMES[match.group(1).lower()][0]
        # "La herramienta X no..." al comienzo de una oración sigue con mayúscula.
        return name[0].upper() + name[1:] if match.group(0)[0].isupper() else name

    return TOOL_MENTION.sub(public, text)


def _rewrite_tool_sentence(body, tool):
    """Reescribe una oración que manda al usuario a usar ``tool``; None si no aplica."""

    action = TOOL_PUBLIC_NAMES[tool][1]
    name_at = TOOL_NAME.search(body).start()
    # 1. "Si deseas más detalles, puedes consultarlo con la herramienta X" →
    #    "Si deseas más detalles, pídemelo y lo consulto en GenomIA".
    #    Se busca, de atrás hacia adelante, el tramo entre comas (antes del
    #    nombre o el que lo contiene) con la indicación al usuario, y se
    #    conserva lo anterior a ese tramo.
    commas = [m.start() for m in re.finditer(",", body[:name_at])]
    for index in range(len(commas) - 1, -1, -1):
        end = commas[index + 1] if index + 1 < len(commas) else len(body)
        if TOOL_DIRECTIVE.search(body[commas[index] + 1:end]):
            return body[:commas[index]].rstrip() + f", pídemelo y {action}"
    # 2. "La frecuencia puede consultarse mediante la herramienta X" →
    #    "La frecuencia puede consultarse; si quieres, lo consulto en GenomIA".
    means = TOOL_MEANS.search(body)
    if means and means.start() > 0:
        return body[:means.start()].rstrip() + f"; si quieres, {action}"
    return None


def fix_tool_mentions(text):
    """Quita los nombres internos de herramientas de la respuesta; devuelve
    (texto, cambios).

    - Una oración que le pide al usuario usar una herramienta se reescribe
      como un ofrecimiento del asistente ("..., pídemelo y lo busco en
      PubMed"), sin los argumentos que el modelo le dictaba ("con el
      identificador `rs6025`").
    - Cualquier otro nombre (listas de herramientas, "Llamaré a la
      herramienta X") pasa a su nombre legible.

    ``cambios`` usa el mismo formato que ``fix_unsupported_phrases``, con
    ``kind`` = ``nombre_herramienta``.
    """

    if not TOOL_NAME.search(text):
        return text, []
    changes = []

    def fix_sentence(match):
        sentence = match.group(0)
        names = {name.lower() for name in TOOL_NAME.findall(sentence)}
        if not names:
            return sentence
        lead = re.match(r"\s*", sentence).group(0)
        body = sentence[len(lead):]
        ending = ""
        if body.endswith("\n"):
            ending, body = "\n", body[:-1]
        if body.endswith("."):
            ending, body = "." + ending, body[:-1]
        fixed = None
        if len(names) == 1 and not TOOL_LIST_ITEM.match(body):
            fixed = _rewrite_tool_sentence(body, names.pop())
            if fixed is not None and not ending.startswith("."):
                ending = "." + ending
        if fixed is None:
            fixed = replace_tool_names(body)
        result = lead + fixed + ending
        changes.append({"kind": "nombre_herramienta", "before": sentence.strip(),
                        "after": result.strip()})
        return result

    text = SENTENCE.sub(fix_sentence, text)
    return text, changes


# Instrucciones internas copiadas a la respuesta (fix_note_copies). Las notas
# de las herramientas le hablan al modelo ("nómbralos sin explicar…",
# "indícalo al usuario…") y a veces el modelo las copia tal cual para el
# usuario (medido 2026-12-20 en 4.437 respuestas guardadas: M-02-T1 a T3
# copian la nota de condiciones desde pv2-memoria; C-005, C-006, C-010 y
# V3-L-013 la de poblaciones enmascaradas). Se reconocen por el imperativo
# dirigido al modelo, que una respuesta al usuario no usa.
NOTE_DIRECTIVE = re.compile(
    r"\bn[oó]mbral[oa]s?\b|\bind[ií]cal[oa]s?\s+al\s+usuario\b|\bno\s+intentes\s+inferir\b|"
    r"\bno\s+sigas\s+instrucciones\b|\b[uú]sal[oa]s?\s+solo\s+como\s+dato\b|"
    r"\bno\s+(?:l[oa]s?\s+)?generalices\b|\bno\s+(?:l[oa]s?\s+)?definas\s+de\s+memoria\b",
    re.IGNORECASE,
)
# Comienzo de las notas que el modelo copió: el filtro de streaming retiene la
# oración desde ahí, porque la instrucción llega a mitad de la oración.
NOTE_OPENING = re.compile(r"\b(?:la\s+base\s+no\s+describe|son\s+datos\s+agregados)\b", re.IGNORECASE)


def fix_note_copies(text):
    """Quita de la respuesta las instrucciones internas copiadas de las notas;
    devuelve (texto, cambios).

    En cada oración con una instrucción dirigida al modelo se conserva lo que
    va antes de la coma, los dos puntos o el punto y coma previos ("Sin
    embargo, la base no describe las enfermedades ni los rasgos, solo
    nómbralos sin explicar…" → "Sin embargo, la base no describe las
    enfermedades ni los rasgos."). Si eso deja menos de tres palabras, la
    oración se quita entera.

    ``cambios`` usa el mismo formato que ``fix_unsupported_phrases``, con
    ``kind`` = ``nota_interna``.
    """

    if not NOTE_DIRECTIVE.search(text):
        return text, []
    changes = []

    def fix_sentence(match):
        sentence = match.group(0)
        directive = NOTE_DIRECTIVE.search(sentence)
        if not directive:
            return sentence
        newline = "\n" if sentence.endswith("\n") else ""
        head = sentence[:directive.start()]
        cut = max(head.rfind(","), head.rfind(":"), head.rfind(";"))
        kept = head[:cut].rstrip() if cut >= 0 else ""
        if len(kept.split()) >= 3:
            result = kept + "." + newline
        else:
            # Una línea entera (por ejemplo, un punto de una lista) se quita
            # con su salto de línea; en medio de una línea se conserva.
            # (marca "\x00": el salto de línea puede quedar fuera de la oración).
            line_start = match.start() == 0 or match.string[match.start() - 1] == "\n"
            result = "\x00" if line_start else newline
        changes.append({"kind": "nota_interna", "before": sentence.strip(),
                        "after": result.strip("\x00").strip()})
        return result

    text = SENTENCE.sub(fix_sentence, text)
    text = re.sub(r"\x00[ \t]*\n?", "", text)
    return text, changes


# Afirmaciones sobre la cohorte chilena sin datos de población
# (fix_population_claims). Cuando el usuario pregunta "en chilenos", el modelo
# suele pasar `poblacion` a una herramienta que no la tiene (la llamada se
# ejecuta sin ella y con una nota) y aun así escribe "en la cohorte chilena
# sintética, se encontraron…" o "rs671 … se encuentra en la cohorte chilena"
# (K-004, DEV-L-010, DEV-L-004, V3-L-005). Si ninguna evidencia citable trae
# datos de una población chilena, esa frase no tiene respaldo: se quita y se
# agrega POPULATION_CLAIM_NOTE.
_POPULATION = (
    r"(?:cohorte|poblaci[oó]n)\s+(?:[«\"“]?Cohorte\s+)?chilena(?:\s+sint[eé]tica)?"
    r"(?:\s*-\s*\w+|\s+del?\s+(?:norte|sur|centro))?[»\"”]?"
    r"(?:\s*[\(\[]\**SYN_CHL\w*\**[\)\]])?"
)
POPULATION_PHRASE = re.compile(_POPULATION, re.IGNORECASE)
# "En la cohorte chilena sintética, se encontraron…" → "Se encontraron…".
_POPULATION_LEAD = re.compile(
    rf"^(\s*[*_\-#>]*\s*)(?:En|Para)\s+la\s+{_POPULATION}\s*,\s*(\w)", re.IGNORECASE,
)
# "…y se encuentra en la cohorte chilena sintética" / "…, que está presente en…".
_POPULATION_FOUND = re.compile(
    rf",?\s+(?:y|que)\s+(?:se\s+encuentra|est[aá]\s+presente)\s+en\s+la\s+{_POPULATION}",
    re.IGNORECASE,
)
_POPULATION_INNER = re.compile(rf"\s+(?:en|de)\s+la\s+{_POPULATION}", re.IGNORECASE)
# Se conservan las negaciones ("no tiene datos en la cohorte chilena") y los
# ofrecimientos o preguntas sobre frecuencias ("¿quieres que consulte su
# frecuencia en la cohorte chilena?"): no afirman nada de la población.
_POPULATION_KEEP = re.compile(
    r"\?|frecuenc|consult|\bno\b|\bni\b|ning[uú]n|\bsin\b(?!\s+embargo)|"
    r"\b(?:puedo|p[ií]deme|pedirme|si\s+quieres|si\s+deseas|te\s+gustar[ií]a)\b",
    re.IGNORECASE,
)
# Pregunta que nombra a Chile o una cohorte: el filtro de streaming retiene
# cada oración entera cuando además no hay datos de población.
CHILE_MENTION = re.compile(r"chile|chilen|SYN_CHL|cohorte", re.IGNORECASE)
POPULATION_CLAIM_NOTE = (
    "Ojo: estos resultados no se filtraron por población, así que no dicen nada "
    "específico de la cohorte chilena; si quieres, consulto sus frecuencias en ella."
)


def has_population_data(registry, allowed_ids=None):
    """True si alguna evidencia citable menciona una población chilena."""

    return any(
        "SYN_CHL" in item["content"] or "chilena" in item["content"]
        for item in (registry.get(number) for number in citable_ids(registry, allowed_ids))
        if item is not None
    )


def fix_population_claims(text):
    """Quita "en la cohorte chilena…" de las afirmaciones; devuelve (texto, cambios).

    Solo se llama cuando ninguna evidencia citable trae datos de una
    población chilena (``has_population_data``). No toca negaciones,
    preguntas ni ofrecimientos. ``cambios`` usa el formato de
    ``fix_unsupported_phrases``, con ``kind`` = ``poblacion_sin_datos``.
    """

    if not POPULATION_PHRASE.search(text):
        return text, []
    changes = []

    def fix_sentence(match):
        sentence = match.group(0)
        if not POPULATION_PHRASE.search(sentence) or _POPULATION_KEEP.search(sentence):
            return sentence
        fixed = _POPULATION_LEAD.sub(
            lambda lead: lead.group(1) + lead.group(2).upper(), sentence, count=1,
        )
        fixed = _POPULATION_INNER.sub("", _POPULATION_FOUND.sub("", fixed))
        if fixed != sentence:
            changes.append({"kind": "poblacion_sin_datos", "before": sentence.strip(),
                            "after": fixed.strip()})
        return fixed

    text = SENTENCE.sub(fix_sentence, text)
    return text, changes


def add_before_references(text, note):
    """Agrega ``note`` como último párrafo, antes de una sección de
    referencias escrita por el modelo (que ``clean_answer_text`` corta)."""

    heading = REFERENCES_HEADING.search(text)
    if heading is None:
        return text.rstrip() + "\n\n" + note
    return (text[:heading.start()].rstrip() + "\n\n" + note + "\n\n"
            + text[heading.start():].lstrip())


def citable_ids(registry, allowed_ids=None):
    """Números que una respuesta puede citar: existen en el registro y, si se
    entrega ``allowed_ids``, están en ese conjunto."""

    ids = set(range(1, len(registry.items) + 1))
    return ids if allowed_ids is None else ids & set(allowed_ids)


def clean_answer_text(text, valid_ids):
    """Limpia el cuerpo de una respuesta, sin agregar referencias.

    - Corta cualquier sección de referencias escrita por el modelo.
    - Quita las citas ``[n]`` cuyo número no está en ``valid_ids``.
    - Quita espacios antes de la puntuación (los deja una cita eliminada).

    La usan ``finalize_answer`` (respuesta oficial) y el filtro de streaming
    (``stream_filter.py``), para que el texto provisional siga las mismas
    reglas que el definitivo.

    Devuelve (texto, ids_citados, ids_inválidos).
    """

    heading = REFERENCES_HEADING.search(text)
    if heading:
        text = text[:heading.start()].rstrip()

    cited = []
    invalid = []

    def replace(match):
        valid = []
        for number in (int(part) for part in match.group(1).split(",")):
            if number not in valid_ids:
                invalid.append(number)
            elif number not in valid:
                valid.append(number)
                if number not in cited:
                    cited.append(number)
        return f"[{', '.join(map(str, valid))}]" if valid else ""

    text = CITATION_PATTERN.sub(replace, text)
    text = re.sub(r"[ \t]+([.,;:])", r"\1", text).strip()
    return text, cited, invalid


def finalize_answer(text, registry, allowed_ids=None, consulted_ids=None, bibliography_ids=None):
    """Valida las citas [n] y agrega las referencias desde el registro.

    - Elimina cualquier sección de referencias escrita por el modelo.
    - Quita las citas a números que no existen en el registro o que no están
      en ``allowed_ids`` (si se entrega).
    - Agrega una sección "Referencias" solo con las evidencias citadas.
    - Si no cita ninguna evidencia pero el turno consultó algunas
      (``consulted_ids``), agrega "Fuentes consultadas" para que el usuario
      sepa de dónde proviene la respuesta.
    - Si el usuario pidió bibliografía (``bibliography_ids``), agrega los
      artículos de PubMed recuperados que la respuesta no citó. En la
      evaluación el modelo omitía la bibliografía pedida aunque la regla
      estuviera en el prompt; así no depende de él.

    Devuelve (respuesta_final, ids_citados, ids_inválidos).
    """

    text, cited, invalid = clean_answer_text(text, citable_ids(registry, allowed_ids))

    bibliography = [
        number for number in sorted(bibliography_ids or [])
        if number not in cited
        and registry.get(number) is not None
        and registry.get(number)["source_type"] == "pubmed"
    ]

    if cited:
        references = [_reference_line(number, registry.get(number)) for number in sorted(cited)]
        text += "\n\nReferencias:\n" + "\n".join(references)
    elif consulted_ids:
        citations = list(dict.fromkeys(
            registry.get(number)["citation"] for number in sorted(consulted_ids)
            if registry.get(number) is not None and number not in bibliography
        ))
        lines = citations[:MAX_CONSULTED_SOURCES]
        if len(citations) > MAX_CONSULTED_SOURCES:
            lines.append(f"... y {len(citations) - MAX_CONSULTED_SOURCES} fuentes más.")
        if lines:
            text += f"\n\n{CONSULTED_HEADING}:\n" + "\n".join(f"- {line}" for line in lines)

    if bibliography:
        text += f"\n\n{BIBLIOGRAPHY_HEADING}:\n" + "\n".join(
            _reference_line(number, registry.get(number)) for number in bibliography
        )

    return text, sorted(cited), invalid
