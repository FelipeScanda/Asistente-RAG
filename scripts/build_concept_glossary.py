"""Genera el glosario de conceptos de genómica (``seeds/concept_glossary.json``).

Problema: ``definir_termino_variante`` solo conoce los 311 tipos de variante y
consecuencias de Sequence Ontology (SO). Conceptos como alelo, exón, genoma,
herencia autosómica dominante o variante patogénica no tienen fuente citable,
y el modelo terminaba en PubMed, que no los define. Este glosario es la base
de la futura búsqueda de conceptos (CLAUDE.md, sección 11, punto 7); por ahora
el asistente no lo usa.

Fuentes, tomadas completas (no elegidas según las preguntas de evaluación):

- **Sequence Ontology** completa (``so.obo``): todos los términos no
  obsoletos con definición. Licencia CC BY 4.0.
- **NHGRI Talking Glossary of Genomic and Genetic Terms**
  (https://www.genome.gov/genetics-glossary): todos los términos de su
  índice, con la definición en inglés y la versión oficial en español. Es
  contenido del gobierno de EE. UU., de dominio público; NHGRI pide
  reconocimiento ("Courtesy: National Human Genome Research Institute"). Se
  guarda solo la sección "Definition"; la "Narration" (comentario hablado de
  un investigador) no. Los términos cuya página indica derechos de terceros
  se excluyen.
- **ClinVar, "Representation of classifications"**
  (https://www.ncbi.nlm.nih.gov/clinvar/docs/clinsig/): las clasificaciones
  germinales y somáticas de sus tablas, y los términos con nombre propio de
  los registros agregados ("Conflicting classifications of pathogenicity").
  Contenido de NCBI/NLM, de dominio público; se pide reconocimiento. La
  página tiene una verificación anti-bots que este script no elude: se lee
  de una copia guardada a mano desde un navegador (``--clinvar-html``, por
  omisión ``data/clinvar_clinsig.html``). ClinVar no define los cinco
  términos ACMG (Pathogenic, Benign...): solo remite a la guía ACMG/AMP;
  esas filas se marcan ``definition_type: "delegated"``.

Cada término lleva ``definition_type``: ``definition`` (definición
propiamente tal), ``usage`` (descripción de uso de ClinVar), ``delegated``
(la fuente remite a otra norma, citada en ``references``) o
``aggregate_rule`` (término de registros agregados de ClinVar, con las
combinaciones en que se aplica en ``applies_when``).

Uso (desde la raíz del proyecto):

    python scripts/build_concept_glossary.py
    python scripts/build_concept_glossary.py --so-source so.obo --offline
    python scripts/build_concept_glossary.py --clinvar-html ruta/clinsig.html

Las páginas del NHGRI se guardan en ``--cache-dir`` (por omisión
``data/nhgri_cache``, no versionado) y se reutilizan; ``--offline`` falla si
falta alguna en vez de descargarla. La descarga espera ``--delay`` segundos
entre páginas (unas 460 páginas, ~16 minutos con 2 s) y reintenta
los errores 429 y 5xx respetando ``Retry-After``. El resultado se versiona
en git: el asistente no descarga nada en tiempo de ejecución.
"""

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import requests

from build_so_glossary import SO_OBO_URL, parse_obo


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = ROOT / "seeds" / "concept_glossary.json"
DEFAULT_CACHE = ROOT / "data" / "nhgri_cache"
DEFAULT_CLINVAR_HTML = ROOT / "data" / "clinvar_clinsig.html"

NHGRI_BASE = "https://www.genome.gov"
NHGRI_INDEX_URL = f"{NHGRI_BASE}/genetics-glossary"
NHGRI_TERM_PATH = re.compile(r"^/genetics-glossary/[^/?#]+$")
TIMEOUT = 60
# Reintentos ante 429 o 5xx (esperas de 10, 30 y 90 s con --delay 2).
RETRIES = 3
USER_AGENT = "genomin-glossary-builder/1.0 (academic project)"
CLINVAR_URL = "https://www.ncbi.nlm.nih.gov/clinvar/docs/clinsig/"

SOURCES = {
    "SO": {
        "name": "Sequence Ontology",
        "url": SO_OBO_URL,
        "license": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "attribution": "Sequence Ontology (http://www.sequenceontology.org/)",
    },
    "NHGRI": {
        "name": "NHGRI Talking Glossary of Genomic and Genetic Terms",
        "url": NHGRI_INDEX_URL,
        "license": "Dominio público (gobierno de EE. UU.); se solicita reconocimiento",
        "license_url": f"{NHGRI_BASE}/about-nhgri/Policies-Guidance/Copyright",
        "attribution": "Courtesy: National Human Genome Research Institute",
    },
    "ClinVar": {
        "name": "ClinVar: Representation of classifications",
        "url": CLINVAR_URL,
        "license": "Dominio público (NCBI/NLM, gobierno de EE. UU.); se solicita reconocimiento",
        "license_url": "https://www.ncbi.nlm.nih.gov/home/about/policies/",
        "attribution": "ClinVar, National Center for Biotechnology Information (NCBI), NLM",
    },
}

UNAVAILABLE = "excluido: no se pudo descargar"
SPANISH_UNAVAILABLE = "se conserva solo en inglés: no se pudo descargar"

# Señales de contenido de terceros en una página del NHGRI: su política dice
# que ese contenido lleva un crédito y que no es de dominio público.
THIRD_PARTY = re.compile(r"©|copyright|courtesy|reprinted|used with permission", re.IGNORECASE)
# Sinónimos de SO con prefijo de otra base ("INSDC_feature:gene"). El filtro de
# build_so_glossary.py (``[A-Za-z]+:``) no los reconoce por el guion bajo; no
# se cambia allí para no alterar el glosario de variantes que usa el asistente.
SOURCE_PREFIX = re.compile(r"^[A-Za-z_]+:")
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
             "meta", "source", "track", "wbr"}


def _clean(text):
    """Espacios normalizados y sin caracteres invisibles (la página usa U+200B)."""

    text = text.replace("\u200b", "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


# --- Sequence Ontology -------------------------------------------------------

def so_terms(obo_text):
    """Todos los términos de SO no obsoletos y con definición.

    Devuelve (versión, términos). Reutiliza el parser de
    ``build_so_glossary.py`` para que ambos glosarios lean igual el OBO.
    """

    version, terms = parse_obo(obo_text)
    selected = []
    for term_id in sorted(terms):
        term = terms[term_id]
        if term["obsolete"] or not term["definition"]:
            continue
        selected.append({
            "id": term_id,
            "source": "SO",
            "name": term["name"],
            "definition": term["definition"],
            "definition_type": "definition",
            "synonyms": list(dict.fromkeys(
                synonym for synonym in term["synonyms"] if not SOURCE_PREFIX.match(synonym)
            )),
            "parents": [
                {"id": parent, "name": terms[parent]["name"]}
                for parent in term["is_a"] if parent in terms
            ],
            "url": "http://purl.obolibrary.org/obo/" + term_id.replace(":", "_"),
        })
    return version, selected


# --- NHGRI -------------------------------------------------------------------

def parse_index(html):
    """Rutas de los términos del índice, sin repetir y en orden de aparición."""

    paths = []
    for href in re.findall(r'href="([^"]+)"', html):
        path = urlparse(urljoin(NHGRI_BASE, href)).path
        if NHGRI_TERM_PATH.match(path) and path not in paths:
            paths.append(path)
    return paths


class _TermPageParser(HTMLParser):
    """Extrae nombre, definición, fecha y enlaces de una página del glosario.

    La estructura (clases de Drupal del sitio) es:
    ``div.tg-title-box > h1`` (nombre), ``span.tg-date`` ("updated: ..."),
    ``div.intro-content > p.dm`` (definición), ``div.narration-contents``
    (narración, que se ignora) y ``link[rel=alternate][hreflang=es]``.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.name = []
        self.definition = []
        self.updated = []
        self.contents = []
        self.canonical = None
        self.alternate_es = None

    def _inside(self, tag=None, css=None):
        return any(
            (tag is None or open_tag == tag) and (css is None or css in classes)
            for open_tag, classes in self.stack
        )

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "link":
            if attrs.get("rel") == "canonical":
                self.canonical = attrs.get("href")
            elif attrs.get("rel") == "alternate" and attrs.get("hreflang") == "es":
                self.alternate_es = attrs.get("href")
        if tag in VOID_TAGS:
            return
        self.stack.append((tag, set((attrs.get("class") or "").split())))

    def handle_endtag(self, tag):
        # Cierra hasta la etiqueta abierta correspondiente; un cierre sin
        # apertura (la página tiene ``</input>``) se ignora.
        for position in range(len(self.stack) - 1, -1, -1):
            if self.stack[position][0] == tag:
                del self.stack[position:]
                return

    def handle_data(self, data):
        if self._inside(css="tg-contents"):
            self.contents.append(data)
        if self._inside("h1") and self._inside(css="tg-title-box"):
            self.name.append(data)
        elif self._inside(css="tg-date"):
            self.updated.append(data)
        elif self._inside("p", "dm") and self._inside(css="intro-content"):
            self.definition.append(data)


def parse_term_page(html):
    """Datos de una página de término del NHGRI (inglés o español).

    Devuelve {name, definition, updated, canonical, alternate_es,
    third_party}. ``updated`` queda en formato ISO (o ``None``) y
    ``third_party`` indica si la definición o su sección mencionan derechos
    de terceros.
    """

    parser = _TermPageParser()
    parser.feed(html)
    parser.close()

    updated = None
    match = re.search(r"updated:\s*(.+)", _clean(" ".join(parser.updated)), re.IGNORECASE)
    if match:
        try:
            updated = datetime.strptime(match.group(1).strip(), "%B %d, %Y").date().isoformat()
        except ValueError:
            updated = match.group(1).strip()

    return {
        "name": _clean(" ".join(parser.name)),
        "definition": _clean(" ".join(parser.definition)),
        "updated": updated,
        "canonical": parser.canonical,
        "alternate_es": parser.alternate_es,
        "third_party": bool(THIRD_PARTY.search(" ".join(parser.contents))),
    }


def split_name(name):
    """Separa una sigla final entre paréntesis: "Gene (G)" → ("Gene", ["G"])."""

    match = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", name)
    if not match:
        return name, []
    return match.group(1).strip(), [match.group(2).strip()]


def nhgri_terms(fetch, index_url=NHGRI_INDEX_URL):
    """Todos los términos del glosario del NHGRI.

    ``fetch(url)`` devuelve el HTML (se inyecta para probar sin red).
    Devuelve (términos, avisos), donde ``avisos`` son pares (ruta, motivo):
    páginas excluidas (sin definición, con contenido de terceros o repetidas)
    y versiones en español que no se pudieron descargar.
    """

    terms = []
    notes = []
    seen = {}
    for path in parse_index(fetch(index_url)):
        url = NHGRI_BASE + path
        try:
            page = parse_term_page(fetch(url))
        except RuntimeError:
            # genome.gov responde 503 fijo en algunas páginas: abortar
            # impediría generar el glosario. Se excluye y queda registrado en
            # sources.NHGRI.unavailable. Si falla el índice, sí se aborta.
            notes.append((path, UNAVAILABLE))
            continue
        if not page["name"] or not page["definition"]:
            notes.append((path, "excluido: sin nombre o sin definición"))
            continue
        if page["third_party"]:
            notes.append((path, "excluido: contenido con derechos de terceros"))
            continue

        name, synonyms = split_name(page["name"])
        canonical = page["canonical"] or url
        definition_key = hashlib.sha256(page["definition"].encode("utf-8")).hexdigest()
        if canonical in seen or definition_key in seen:
            notes.append((path, f"excluido: repite {seen.get(canonical) or seen[definition_key]}"))
            continue

        term = {
            "id": "NHGRI:" + unquote(urlparse(canonical).path.rsplit("/", 1)[-1]),
            "source": "NHGRI",
            "name": name,
            "definition": page["definition"],
            "definition_type": "definition",
            "synonyms": synonyms,
            "url": canonical,
            "updated": page["updated"],
            "name_es": None,
            "definition_es": None,
            "synonyms_es": [],
            "url_es": None,
        }
        if page["alternate_es"]:
            spanish_url = urljoin(NHGRI_BASE, page["alternate_es"])
            try:
                spanish = parse_term_page(fetch(spanish_url))
            except RuntimeError:
                # La versión en español es complementaria: si su página falla
                # (genome.gov responde 503 fijo en alguna), se conserva el
                # término en inglés y se informa.
                spanish = {"definition": None}
                notes.append((urlparse(spanish_url).path, SPANISH_UNAVAILABLE))
            if spanish["definition"] and not spanish["third_party"]:
                name_es, synonyms_es = split_name(spanish["name"])
                term.update({
                    "name_es": name_es,
                    "definition_es": spanish["definition"],
                    "synonyms_es": synonyms_es,
                    "url_es": spanish["canonical"] or urljoin(NHGRI_BASE, page["alternate_es"]),
                })

        seen[canonical] = seen[definition_key] = term["id"]
        terms.append(term)
    return sorted(terms, key=lambda term: term["id"].lower()), notes


class CachedFetcher:
    """Descarga páginas guardándolas en un directorio para no repetir pedidos."""

    def __init__(self, cache_dir, offline=False, delay=2.0, session=None):
        self.cache_dir = Path(cache_dir)
        self.offline = offline
        self.delay = delay
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.downloaded = 0

    def _backoff(self, response, attempt):
        """Espera antes de reintentar: Retry-After si el servidor lo indica."""

        retry_after = response.headers.get("Retry-After") if response is not None else None
        if retry_after and retry_after.isdigit():
            return min(int(retry_after), 300)
        return max(self.delay, 1.0) * 5 * 3 ** attempt

    def path_for(self, url):
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", unquote(urlparse(url).path).strip("/"))
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:8]
        return self.cache_dir / f"{name}-{digest}.html"

    def __call__(self, url):
        path = self.path_for(url)
        if path.exists():
            return path.read_text(encoding="utf-8")
        if self.offline:
            raise RuntimeError(f"Falta en la caché ({path}): {url}")

        if self.downloaded:
            time.sleep(self.delay)
        last_error = None
        for attempt in range(RETRIES + 1):
            try:
                response = self.session.get(url, timeout=TIMEOUT)
                response.raise_for_status()
                break
            except requests.RequestException as error:
                last_error = error
                status = getattr(error.response, "status_code", None)
                # Un 404 u otro 4xx no se arregla reintentando; 429 y 5xx sí.
                if status is not None and 400 <= status < 500 and status != 429:
                    break
                if attempt < RETRIES:
                    time.sleep(self._backoff(error.response, attempt))
        else:
            response = None
        if response is None or not response.ok:
            raise RuntimeError(
                f"No se pudo descargar {url}: {last_error}. Lo ya descargado queda "
                f"en {self.cache_dir}; vuelve a ejecutar para continuar."
            )

        self.downloaded += 1
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(response.text, encoding="utf-8")
        return response.text

    def retrieved(self, url):
        """Fecha en que se descargó (o se guardó en la caché) una página."""

        path = self.path_for(url)
        return date.fromtimestamp(path.stat().st_mtime).isoformat() if path.exists() else None


# --- ClinVar -----------------------------------------------------------------

# Tablas de la página: encabezado (h2-h4) que las precede → tipo de
# clasificación. La tabla de "Source of classifications" (reglas para
# convertir títulos de OMIM) no define términos y se omite.
CLINVAR_SUBMITTED_TABLES = {
    "Options for germline classification": "germline",
    "Options for somatic classification": "somatic",
}
CLINVAR_AGGREGATE_TABLES = {
    "VCV records": "aggregate_germline",
    "Aggregate somatic classification of clinical impact": "aggregate_somatic_clinical_impact",
    "Aggregate somatic classification of oncogenicity": "aggregate_oncogenicity",
}
# Cita textual entre comillas de más de estas palabras: es texto de otra
# fuente (por ejemplo, la guía ACMG/AMP) y la política de NCBI advierte que
# el contenido de terceros puede tener derechos de autor.
MAX_QUOTED_WORDS = 20
CELL_BREAK_TAGS = {"br", "p", "li", "div", "ul", "ol"}


class _TablesParser(HTMLParser):
    """Tablas de una página con el último encabezado (h1-h4) que las precede.

    Cada celda es {"lines": [...], "links": [...]}: las líneas separan
    ``<br>``, párrafos y elementos de lista; los enlaces son los ``href``.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self.heading = None
        self.heading_parts = None
        self.title = []
        self.in_title = False
        self.text = []
        self.depth = 0
        self.table = self.row = self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "h3", "h4"):
            self.heading_parts = []
        elif tag == "title":
            self.in_title = True
        elif tag == "table":
            self.depth += 1
            if self.depth == 1:
                self.table = {"heading": self.heading, "rows": []}
        elif self.depth == 1 and tag == "tr":
            self.row = []
            self.table["rows"].append(self.row)
        elif self.depth == 1 and tag in ("td", "th"):
            if self.row is None:  # celda sin <tr> (HTML mal cerrado)
                self.row = []
                self.table["rows"].append(self.row)
            self.cell = {"parts": [""], "links": []}
            self.row.append(self.cell)
        elif self.cell is not None:
            if tag in CELL_BREAK_TAGS:
                self.cell["parts"].append("")
            if tag == "a" and dict(attrs).get("href"):
                self.cell["links"].append(dict(attrs)["href"])

    def handle_endtag(self, tag):
        if tag in ("h1", "h2", "h3", "h4") and self.heading_parts is not None:
            self.heading = _clean(" ".join(self.heading_parts))
            self.heading_parts = None
        elif tag == "title":
            self.in_title = False
        elif tag == "table" and self.depth:
            if self.depth == 1:
                self.tables.append(self.table)
                self.table = self.row = self.cell = None
            self.depth -= 1
        elif self.depth == 1 and tag in ("td", "th"):
            self.cell = None
        elif self.depth == 1 and tag == "tr":
            self.row = self.cell = None
        elif self.cell is not None and tag in CELL_BREAK_TAGS:
            self.cell["parts"].append("")

    def handle_data(self, data):
        self.text.append(data)
        if self.in_title:
            self.title.append(data)
        if self.heading_parts is not None:
            self.heading_parts.append(data)
        if self.cell is not None:
            self.cell["parts"][-1] += data


def _cell(cell):
    lines = [_clean(part) for part in cell["parts"]]
    return {"lines": [line for line in lines if line], "links": list(dict.fromkeys(cell["links"]))}


def parse_clinvar_page(html):
    """Título, fecha de actualización y tablas de la página de ClinVar."""

    parser = _TablesParser()
    parser.feed(html)
    parser.close()
    text = _clean(" ".join(parser.text))
    updated = re.search(r"Last updated:\s*(\d{4}-\d{2}-\d{2})", text)
    tables = [
        {"heading": table["heading"], "rows": [[_cell(cell) for cell in row] for row in table["rows"] if row]}
        for table in parser.tables
    ]
    return {
        "title": _clean(" ".join(parser.title)),
        "updated": updated.group(1) if updated else None,
        "tables": tables,
    }


def term_key_text(text):
    """Clave para detectar repetidos ("Tier II – Potential" = "Tier II - Potential")."""

    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _slug(text):
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")


def _long_quote(text):
    return any(len(quote.split()) > MAX_QUOTED_WORDS for quote in re.findall(r'"([^"]+)"', text))


def _classification_type(kind, guidance):
    if kind != "somatic":
        return kind
    if "clinical impact" in guidance:
        return "somatic_clinical_impact"
    if "oncogenicity" in guidance:
        return "somatic_oncogenicity"
    return "somatic"


def clinvar_terms(html):
    """Términos de clasificación de ClinVar desde su página guardada.

    Devuelve (versión, términos, avisos). Falla si el archivo no es la página
    de clasificaciones (por ejemplo, si se guardó la verificación anti-bots)
    o si cambió su estructura: un glosario sin ClinVar debe ser una decisión,
    no un error silencioso.
    """

    page = parse_clinvar_page(html)
    if "classifications in ClinVar" not in page["title"]:
        raise ValueError(
            "El archivo no es la página de clasificaciones de ClinVar "
            f"(título: {page['title']!r}). Guárdala de nuevo desde el navegador."
        )
    headings = {table["heading"] for table in page["tables"]}
    missing = [heading for heading in CLINVAR_SUBMITTED_TABLES if heading not in headings]
    if missing:
        raise ValueError(f"La página de ClinVar cambió: faltan las tablas {missing}.")

    terms, notes, seen = [], [], set()

    def add(term):
        key = (term["classification"], term_key_text(term["name"]))
        global_key = term_key_text(term["name"])
        if key in seen or (term["definition_type"] == "aggregate_rule" and global_key in seen):
            return False
        seen.update({key, global_key})
        terms.append(term)
        return True

    for table in page["tables"]:
        kind = CLINVAR_SUBMITTED_TABLES.get(table["heading"])
        if not kind:
            continue
        for names, guidance in (row for row in table["rows"][1:] if len(row) >= 2):
            definition = " ".join(guidance["lines"])
            names = [name.strip("'\"") for name in names["lines"]]
            names = [name for name in names if re.search(r"[A-Za-z]", name)]
            if not names or not definition:
                continue
            if _long_quote(definition):
                notes.append((names[0], "excluido: cita textual de otra fuente"))
                continue
            classification = _classification_type(kind, definition)
            add({
                "id": f"ClinVar:{classification}:{_slug(names[0])}",
                "source": "ClinVar",
                "name": names[0],
                "definition": definition,
                "definition_type": "delegated" if definition.startswith("As recommended by") else "usage",
                "classification": classification,
                "synonyms": names[1:],
                "references": guidance["links"],
                "url": CLINVAR_URL,
            })

    for table in page["tables"]:
        kind = CLINVAR_AGGREGATE_TABLES.get(table["heading"])
        if not kind:
            continue
        for combination, result in (row for row in table["rows"][1:] if len(row) >= 2):
            if not result["lines"]:
                continue
            name = result["lines"][0].rstrip(".")
            # Solo términos con nombre propio: no "The combination of
            # terms..." ni combinaciones como "Benign/Likely benign".
            if name.startswith("The combination") or re.search(r"[/;]", name):
                continue
            definition = " ".join(result["lines"])
            if _long_quote(definition):
                notes.append((name, "excluido: cita textual de otra fuente"))
                continue
            add({
                "id": f"ClinVar:{kind}:{_slug(name)}",
                "source": "ClinVar",
                "name": name,
                "definition": definition,
                "definition_type": "aggregate_rule",
                "classification": kind,
                "synonyms": [],
                "applies_when": combination["lines"],
                "references": result["links"],
                "url": CLINVAR_URL,
            })
    return page["updated"], terms, notes



# --- Glosario ----------------------------------------------------------------

def build_glossary(obo_text, fetch, nhgri_retrieved=None, clinvar_html=None):
    """Arma el glosario completo. Devuelve (glosario, avisos).

    ``clinvar_html`` es la página de clasificaciones de ClinVar guardada a
    mano; sin ella, el glosario sale sin ClinVar.
    """

    so_version, so = so_terms(obo_text)
    nhgri, notes = nhgri_terms(fetch)
    clinvar = []
    if clinvar_html is not None:
        clinvar_version, clinvar, clinvar_notes = clinvar_terms(clinvar_html)
        notes = notes + [(f"ClinVar: {name}", reason) for name, reason in clinvar_notes]

    ids = [term["id"] for term in so + nhgri + clinvar]
    repeated = sorted({term_id for term_id in ids if ids.count(term_id) > 1})
    if repeated:
        raise ValueError(f"Identificadores repetidos en el glosario: {repeated}")

    sources = {
        "SO": {**SOURCES["SO"], "version": so_version, "terms": len(so)},
        "NHGRI": {
            **SOURCES["NHGRI"], "version": nhgri_retrieved, "terms": len(nhgri),
            # Páginas del índice que el sitio no entregó (inglés o español).
            "unavailable": sorted(
                path for path, reason in notes if reason in (UNAVAILABLE, SPANISH_UNAVAILABLE)
            ),
        },
    }
    if clinvar_html is not None:
        sources["ClinVar"] = {**SOURCES["ClinVar"], "version": clinvar_version, "terms": len(clinvar)}
    return {
        "description": (
            "Glosario de conceptos de genómica para Genomin. Definiciones textuales "
            "de fuentes oficiales; cada término indica su fuente."
        ),
        "sources": sources,
        "terms": so + nhgri + clinvar,
    }, notes


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--so-source", help="Archivo so.obo local (si se omite, se descarga).")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE,
                        help="Caché de páginas del NHGRI (no versionada).")
    parser.add_argument("--offline", action="store_true",
                        help="Usar solo la caché del NHGRI; falla si falta una página.")
    parser.add_argument("--delay", type=float, default=2.0,
                        help="Segundos entre descargas del NHGRI.")
    parser.add_argument("--clinvar-html", type=Path, default=DEFAULT_CLINVAR_HTML,
                        help="Página de clasificaciones de ClinVar guardada desde un navegador.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    clinvar_html = None
    if args.clinvar_html.exists():
        clinvar_html = args.clinvar_html.read_text(encoding="utf-8")
    else:
        print(f"Aviso: no existe {args.clinvar_html}; el glosario sale sin ClinVar.")

    if args.so_source:
        obo_text = Path(args.so_source).read_text(encoding="utf-8")
    else:
        try:
            response = requests.get(SO_OBO_URL, timeout=TIMEOUT)
            response.raise_for_status()
        except requests.RequestException as error:
            sys.exit(f"No se pudo descargar so.obo: {error}")
        obo_text = response.text

    fetch = CachedFetcher(args.cache_dir, offline=args.offline, delay=args.delay)
    try:
        glossary, notes = build_glossary(obo_text, fetch, clinvar_html=clinvar_html)
    except (RuntimeError, ValueError) as error:
        sys.exit(str(error))
    glossary["sources"]["NHGRI"]["version"] = (
        "descargado " + (fetch.retrieved(NHGRI_INDEX_URL) or date.today().isoformat())
    )

    args.output.write_text(json.dumps(glossary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    sources = glossary["sources"]
    with_spanish = sum(1 for term in glossary["terms"] if term.get("definition_es"))
    print(
        f"{len(glossary['terms'])} términos en {args.output}: "
        f"SO {sources['SO']['version']} ({sources['SO']['terms']}), "
        f"NHGRI ({sources['NHGRI']['terms']}, {with_spanish} con español; "
        f"{fetch.downloaded} páginas descargadas)"
        + (f", ClinVar {sources['ClinVar']['version']} ({sources['ClinVar']['terms']})."
           if "ClinVar" in sources else ".")
    )
    for path, reason in notes:
        print(f"  {path}: {reason}")


if __name__ == "__main__":
    main()
