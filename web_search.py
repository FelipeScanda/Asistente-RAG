"""Búsqueda bibliográfica en PubMed mediante las E-utilities de NCBI."""

import xml.etree.ElementTree as element_tree

import requests


EUTILS_BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
PUBMED_URL = "https://pubmed.ncbi.nlm.nih.gov"
REQUEST_TIMEOUT = 15
MAX_RESULTS = 3
MAX_ABSTRACT_CHARS = 1500
# Orden de prioridad de las secciones de un resumen estructurado. Las
# conclusiones y resultados van primero: si el resumen se corta, el modelo
# debe conocer los hallazgos y no solo el objetivo o los métodos.
SECTION_PRIORITY = ["CONCLUSIONS", "RESULTS", "OBJECTIVE", "BACKGROUND", "UNASSIGNED", "METHODS"]
OMITTED = "[…]"
HEADERS = {"User-Agent": "GenomIA-RAG/1.0"}


def get_text(element):
    """Extrae texto de un elemento XML, incluyendo etiquetas internas."""

    if element is None:
        return ""

    return " ".join("".join(element.itertext()).split())


def get_publication_date(article):
    """Obtiene la fecha de publicación disponible en el registro de PubMed."""

    # Se compara con None: evaluar un Element como booleano está obsoleto.
    date = article.find(".//ArticleDate")
    if date is None:
        date = article.find(".//PubDate")

    if date is None:
        return ""

    parts = [
        get_text(date.find(part))
        for part in ("Year", "Month", "Day", "MedlineDate")
    ]

    return " ".join(part for part in parts if part)


LABEL_CATEGORIES = [
    ("CONCLUSION", "CONCLUSIONS"), ("INTERPRETATION", "CONCLUSIONS"),
    ("RESULT", "RESULTS"), ("FINDING", "RESULTS"),
    ("OBJECTIVE", "OBJECTIVE"), ("AIM", "OBJECTIVE"), ("PURPOSE", "OBJECTIVE"),
    ("BACKGROUND", "BACKGROUND"), ("INTRODUCTION", "BACKGROUND"), ("CONTEXT", "BACKGROUND"),
    ("METHOD", "METHODS"), ("DESIGN", "METHODS"), ("MATERIAL", "METHODS"),
]


def section_category(nlm_category, label):
    """Categoría de una sección; si PubMed no la asignó, se infiere de la etiqueta."""

    nlm_category = (nlm_category or "").upper()
    if nlm_category and nlm_category != "UNASSIGNED":
        return nlm_category
    label = (label or "").upper()
    for keyword, category in LABEL_CATEGORIES:
        if keyword in label:
            return category
    return "UNASSIGNED" if label else ""


def compact_abstract(parts, max_chars=MAX_ABSTRACT_CHARS):
    """Reduce un resumen a ``max_chars`` conservando sus hallazgos.

    ``parts`` es una lista de (categoría, etiqueta, texto). En resúmenes
    estructurados se eligen secciones por prioridad (conclusiones, resultados,
    objetivo...) y se muestran en su orden original, marcando las omitidas con
    "[…]". En resúmenes sin secciones se conservan el inicio y el final, donde
    suelen estar el contexto y la conclusión.
    """

    def render(label, text):
        return f"{label}: {text}" if label else text

    full = " ".join(render(label, text) for _, label, text in parts)
    if len(full) <= max_chars:
        return full

    if len(parts) == 1 or not any(category for category, _, _ in parts):
        head_chars = max_chars // 3
        tail_chars = max_chars - head_chars - len(OMITTED) - 2
        return f"{full[:head_chars].rstrip()} {OMITTED} {full[-tail_chars:].lstrip()}"

    def priority(index):
        category = parts[index][0] or "UNASSIGNED"
        rank = SECTION_PRIORITY.index(category) if category in SECTION_PRIORITY else len(SECTION_PRIORITY)
        return rank, index

    chosen = {}
    budget = max_chars
    for index in sorted(range(len(parts)), key=priority):
        _, label, text = parts[index]
        piece = render(label, text)
        if len(piece) + 1 <= budget:
            chosen[index] = piece
            budget -= len(piece) + 1
        elif budget > 80:
            # Sección parcial: se corta al final y se marca.
            chosen[index] = f"{piece[:budget - len(OMITTED) - 2].rstrip()} {OMITTED}"
            budget = 0
        if budget <= 0:
            break

    output, skipped = [], False
    for index in range(len(parts)):
        if index in chosen:
            if skipped and not (output and output[-1].endswith(OMITTED)):
                output.append(OMITTED)
            skipped = False
            output.append(chosen[index])
        else:
            skipped = True
    if skipped and not (output and output[-1].endswith(OMITTED)):
        output.append(OMITTED)
    return " ".join(output)


def get_authors(article):
    """Devuelve una lista breve de autores para la referencia bibliográfica."""

    authors = []

    for author in article.findall(".//AuthorList/Author")[:6]:
        collective_name = get_text(author.find("CollectiveName"))

        if collective_name:
            authors.append(collective_name)
            continue

        last_name = get_text(author.find("LastName"))
        initials = get_text(author.find("Initials"))

        if last_name:
            authors.append(f"{last_name} {initials}".strip())

    return authors


def parse_articles(xml_content, requested_ids):
    """Convierte la respuesta XML de EFetch en fuentes compactas y citables."""

    root = element_tree.fromstring(xml_content)
    sources_by_pmid = {}

    for record in root.findall(".//PubmedArticle"):
        pmid = get_text(record.find(".//PMID"))
        article = record.find(".//Article")

        if not pmid or article is None:
            continue

        abstract_parts = []

        for abstract in article.findall(".//Abstract/AbstractText"):
            text = get_text(abstract)
            if text:
                label = abstract.attrib.get("Label", "")
                abstract_parts.append((
                    section_category(abstract.attrib.get("NlmCategory"), label),
                    label,
                    text,
                ))

        abstract = compact_abstract(abstract_parts)

        authors = get_authors(article)
        if len(article.findall(".//AuthorList/Author")) > len(authors):
            authors.append("et al.")

        journal = get_text(article.find(".//Journal/Title"))
        publication_date = get_publication_date(article)
        title = get_text(article.find(".//ArticleTitle"))
        doi = ""

        for article_id in record.findall(".//ArticleId"):
            if article_id.attrib.get("IdType") == "doi":
                doi = get_text(article_id)
                break

        source = {
            "id": pmid,
            "title": title,
            "authors": authors,
            "journal": journal,
            "publication_date": publication_date,
            "doi": doi,
            "abstract": abstract,
            "url": f"{PUBMED_URL}/{pmid}/",
        }

        parts = [", ".join(authors), title, journal, publication_date, f"PMID: {pmid}"]
        source["reference"] = (
            ". ".join(part.rstrip(". ") for part in parts if part)
            + f". {source['url']}"
        )
        sources_by_pmid[pmid] = source

    return [sources_by_pmid[pmid] for pmid in requested_ids if pmid in sources_by_pmid]


def search_pubmed(query, limit=MAX_RESULTS):
    """Busca artículos de PubMed y devuelve evidencia y referencias."""

    limit = max(1, min(limit, MAX_RESULTS))

    try:
        search_response = requests.get(
            f"{EUTILS_BASE_URL}/esearch.fcgi",
            params={
                "db": "pubmed",
                "term": query,
                "retmax": limit,
                "retmode": "json",
                "sort": "relevance",
                "tool": "genomia_rag",
            },
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
        search_response.raise_for_status()
        article_ids = search_response.json()["esearchresult"].get("idlist", [])

        if not article_ids:
            return {"query": query, "sources": []}

        fetch_response = requests.get(
            f"{EUTILS_BASE_URL}/efetch.fcgi",
            params={
                "db": "pubmed",
                "id": ",".join(article_ids),
                "retmode": "xml",
                "tool": "genomia_rag",
            },
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
        fetch_response.raise_for_status()

        return {
            "query": query,
            "sources": parse_articles(fetch_response.content, article_ids),
        }
    except (requests.RequestException, ValueError, element_tree.ParseError) as error:
        return {"query": query, "sources": [], "error": str(error)}
