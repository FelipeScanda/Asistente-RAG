"""Búsqueda de conceptos en el glosario (``seeds/concept_glossary.json``).

Glosario de conceptos (CLAUDE.md, sección 11, punto 7). La usa la
herramienta ``definir_concepto`` del asistente (``rag.py``); se midió sola en
la etapa 3 (``evaluation/concept_search_eval.py``).

Recibe el término que entregaría el modelo ("alelo", "nonsense mutation",
"variante missense") y lo busca en tres pasos, en orden; se detiene en el
primero que encuentra algo:

1. **Exacta**: nombre, sinónimo, identificador, nombre o sinónimo en español.
   Ignora mayúsculas, acentos y la diferencia entre espacios, guiones y
   guiones bajos ("Exón" = "exon", "3 prime UTR variant" = "3_prime_UTR_variant").
2. **Aproximada**: sin separadores ("non-sense mutation" = "nonsense
   mutation"), singular de plurales en inglés y español ("alelos", "SNPs",
   "exones"), sin palabras genéricas ("variante missense" → "missense") y, al
   final, errores de tipeo por similitud de caracteres ("misense").
3. **Vectorial**, solo si fallan las anteriores: compara el embedding del
   término con el de cada definición del glosario (nombre, sinónimos y
   definición, en inglés y en español si existe). Se usa el término, no la
   pregunta completa: con varios conceptos el vector se mezcla.

Contra coincidencias equivocadas (una definición citada de otro concepto es
peor que "no encontré"), la búsqueda vectorial devuelve ``not_found`` si la
similitud no alcanza ``CONCEPT_THRESHOLD`` y ``ambiguous`` (hasta 3
candidatos) si el segundo concepto queda a menos de ``CONCEPT_MARGIN`` del
primero. Los términos con el mismo nombre en distintas fuentes (exon en SO y
en NHGRI) son el mismo concepto: se devuelven juntos y no cuentan como duda.
El umbral y el margen dependen del modelo de embeddings (cada modelo reparte
la similitud distinto: 0,49 es alto para embeddinggemma y bajo para
nomic-embed-text). Se calibraron en la etapa 3 (``CALIBRATED``, medición
``evaluation/concept_search_eval.py``); ``GENOMIA_CONCEPT_THRESHOLD`` y
``GENOMIA_CONCEPT_MARGIN`` los reemplazan. Con un modelo sin calibrar y sin
esas variables, la búsqueda vectorial no se hace (se informa en ``error``).

Los vectores del glosario se calculan con Ollama la primera vez y se guardan
en ``CONCEPT_VECTORS_DIR`` (``data/concept_vectors``, no versionado), con una
clave que cambia si cambian el glosario, el modelo o el formato de los
textos. No se usa pgvector ni se escribe en ninguna base. Si Ollama falla,
la búsqueda sigue con los pasos 1 y 2 e informa el error.

Uso manual:

    python concept_search.py "nonsense mutation" "q es un alelo"
    python concept_search.py --sin-vectores "exones"
"""

import argparse
import difflib
import hashlib
import json
import logging
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

from config import (
    CONCEPT_GLOSSARY_PATH,
    CONCEPT_MARGIN,
    CONCEPT_THRESHOLD,
    CONCEPT_VECTORS_DIR,
    EMBEDDING_MODEL,
    OLLAMA_BASE_URL,
    OLLAMA_TIMEOUT,
)


logger = logging.getLogger(__name__)

MAX_RESULTS = 3
# Errores de tipeo: similitud de caracteres mínima y largo mínimo del término
# (en términos cortos una letra cambia el concepto: "gen" / "gel").
FUZZY_CUTOFF = 0.88
FUZZY_MIN_LENGTH = 6
# Palabras que se quitan del término en la búsqueda aproximada. Los
# artículos y palabras de pregunta se quitan siempre ("el alelo").
FILLER_WORDS = {
    "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "que", "es",
    "the", "a", "an", "of", "what", "is", "termino", "term", "concepto", "concept",
}
# "variante" y "mutación" se quitan solo si el término encontrado es también
# una variante o mutación: "variante missense" → missense_variant, pero
# "variantes geneticas" no debe llevar a Genetics (otro concepto).
VARIANT_WORDS = {
    "variante", "variantes", "variant", "variants", "mutacion", "mutaciones",
    "mutation", "mutations",
}
# Raíces de SO de los tipos de variante y consecuencias.
SO_VARIANT_ROOTS = {"SO:0001060", "SO:0001059"}  # sequence_variant, sequence_alteration
# Orden de preferencia cuando varios términos coinciden igual de bien.
DEFINITION_TYPE_ORDER = {"definition": 0, "usage": 1, "aggregate_rule": 2, "delegated": 3}
# Cambia este número si cambia el texto que se convierte en vector
# (document_texts): invalida los vectores guardados.
DOCUMENT_FORMAT = 1
# Prefijos que algunos modelos de embeddings esperan (consulta, documento),
# según sus fichas de Hugging Face (Ollama no los agrega). bge-m3 no usa.
EMBEDDING_PREFIXES = {
    "nomic-embed-text": ("search_query: ", "search_document: "),
    "qwen3-embedding": (
        "Instruct: Given a genomics term, retrieve the glossary entry that defines it\nQuery:", "",
    ),
    "embeddinggemma": ("task: search result | query: ", "title: none | text: "),
}
EMBEDDING_BATCH = 64
# Umbral y margen calibrados por modelo (etapa 3, corrida
# concept-search-2026-12-17: pares de dev de evaluation/concept_pairs.jsonl,
# precisión de lo encontrado ≥ 90 % y negativos rechazados ≥ 90 %).
CALIBRATED = {
    "embeddinggemma": (0.49, 0.08),
    "bge-m3": (0.61, 0.03),
    "qwen3-embedding": (0.66, 0.05),
    "nomic-embed-text": (0.80, 0.03),
}


def calibration_for(model_name, threshold=None, margin=None):
    """(umbral, margen): los explícitos, o los calibrados del modelo, o None."""

    calibrated = CALIBRATED.get(str(model_name or "").split(":")[0], (None, None))
    return (calibrated[0] if threshold is None else threshold,
            calibrated[1] if margin is None else margin)


# --- Normalización -----------------------------------------------------------

def strip_accents(text):
    return "".join(
        char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char)
    )


def words(text):
    """Palabras en minúsculas y sin acentos."""

    return re.findall(r"[a-z0-9]+", strip_accents(str(text).lower()))


def exact_key(text):
    """Clave de la búsqueda exacta: palabras unidas por "_"."""

    return "_".join(words(text))


def _singulars(word):
    """Singular quitando -s y singular quitando -es (inglés y español).

    "alleles" → ("allele", "allele"); "exones" → ("exone", "exon");
    "genes" → ("gene", "gen"); "dna" → ("dna", "dna").
    """

    without_s = without_es = word
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        without_s = without_es = word[:-1]
        if len(word) > 4 and word.endswith("es") and word[-3] in "nlrdj":
            without_es = word[:-2]
    return without_s, without_es


def loose_keys(text, drop=frozenset()):
    """Claves de la búsqueda aproximada: palabras pegadas, en singular.

    Devuelve hasta tres claves (tal cual, singular con -s y singular con -es)
    para no combinar todas las formas de todas las palabras. ``drop`` son
    palabras que se quitan antes.
    """

    tokens = [token for token in words(text) if token not in drop]
    if not tokens:
        return set()
    singulars = [_singulars(token) for token in tokens]
    return {
        "".join(tokens),
        "".join(without_s for without_s, _ in singulars),
        "".join(without_es for _, without_es in singulars),
    }


def labels(term):
    """Textos por los que se puede encontrar un término."""

    return [
        term["id"], term["name"], *term.get("synonyms", []),
        *([term["name_es"]] if term.get("name_es") else []), *term.get("synonyms_es", []),
    ]


def document_texts(term):
    """Textos de un término que se convierten en vectores (inglés y español)."""

    def text(name, synonyms, definition):
        name = name.replace("_", " ")
        if synonyms:
            name += f" ({', '.join(synonym.replace('_', ' ') for synonym in synonyms)})"
        return f"{name}: {definition}"

    texts = [text(term["name"], term.get("synonyms", []), term["definition"])]
    if term.get("definition_es"):
        texts.append(text(term["name_es"], term.get("synonyms_es", []), term["definition_es"]))
    return texts


# --- Resultados --------------------------------------------------------------

@dataclass
class Match:
    term: dict
    method: str            # exact, approximate, fuzzy o vector
    score: float | None = None


@dataclass
class ConceptResult:
    """Resultado de una búsqueda.

    ``status``: ``found`` (uno o varios términos del mismo concepto, o
    varias coincidencias exactas), ``ambiguous`` (candidatos de conceptos
    distintos con puntajes cercanos) o ``not_found``. ``nearest`` guarda los
    candidatos vectoriales bajo el umbral, para medir y calibrar; no son
    resultados. ``error`` informa si falló la búsqueda vectorial.
    """

    query: str
    status: str
    matches: list = field(default_factory=list)
    method: str | None = None
    nearest: list = field(default_factory=list)
    error: str | None = None

    def as_dict(self):
        def match(item):
            return {"id": item.term["id"], "name": item.term["name"], "method": item.method,
                    "score": None if item.score is None else round(item.score, 4)}
        return {
            "query": self.query, "status": self.status, "method": self.method,
            "matches": [match(item) for item in self.matches],
            "nearest": [match(item) for item in self.nearest],
            "error": self.error,
        }


# --- Índice ------------------------------------------------------------------

class ConceptIndex:
    """Índices exacto, aproximado y vectorial de un glosario de conceptos.

    ``embedder`` sigue la interfaz de LangChain (``embed_documents`` y
    ``embed_query``); si es ``None`` no hay búsqueda vectorial. Los vectores
    se calculan la primera vez que se necesitan.
    """

    def __init__(self, glossary, embedder=None, model_name=None, vectors_dir=None,
                 threshold=CONCEPT_THRESHOLD, margin=CONCEPT_MARGIN, glossary_digest=None):
        # threshold/margin None: los calibrados del modelo (CALIBRATED).
        self.terms = glossary["terms"]
        self.sources = glossary.get("sources", {})
        self.by_id = {term["id"]: term for term in self.terms}
        self.order = {term["id"]: position for position, term in enumerate(self.terms)}
        self.embedder = embedder
        self.model_name = model_name or ""
        self.vectors_dir = Path(vectors_dir) if vectors_dir else None
        self.threshold, self.margin = calibration_for(self.model_name, threshold, margin)
        self.glossary_digest = glossary_digest or hashlib.sha256(
            json.dumps(glossary, sort_keys=True).encode("utf-8")
        ).hexdigest()
        self._matrix = None
        self._row_terms = None
        self.variant_ids = self._so_variant_ids()

        self.exact = {}
        self.loose = {}
        for term in self.terms:
            for label in labels(term):
                self._add(self.exact, exact_key(label), term["id"])
                for key in loose_keys(label):
                    self._add(self.loose, key, term["id"])
        # Para errores de tipeo: cantidad de palabras → clave pegada → términos.
        # Solo se comparan etiquetas con la misma cantidad de palabras: una
        # palabra de más cambia el concepto ("non-sex chromosome" no es
        # "sex chromosome"; "3' gene fusion" no es "gene fusion").
        self.fuzzy = {}
        for term in self.terms:
            for label in labels(term):
                tokens = words(label)
                key = "".join(tokens)
                if len(key) >= FUZZY_MIN_LENGTH:
                    self._add(self.fuzzy.setdefault(len(tokens), {}), key, term["id"])

    def _so_variant_ids(self):
        """Términos de SO que descienden de sequence_variant o sequence_alteration."""

        children = {}
        for term in self.terms:
            for parent in term.get("parents", []):
                children.setdefault(parent["id"], []).append(term["id"])
        found, pending = set(), list(SO_VARIANT_ROOTS)
        while pending:
            term_id = pending.pop()
            if term_id not in found:
                found.add(term_id)
                pending.extend(children.get(term_id, []))
        return found

    @staticmethod
    def _add(index, key, term_id):
        if key:
            ids = index.setdefault(key, [])
            if term_id not in ids:
                ids.append(term_id)

    def _rank(self, ids):
        """Ordena por tipo de definición y orden del glosario; máximo MAX_RESULTS."""

        ids = sorted(dict.fromkeys(ids), key=lambda term_id: (
            DEFINITION_TYPE_ORDER.get(self.by_id[term_id].get("definition_type"), 9),
            self.order[term_id],
        ))
        return [self.by_id[term_id] for term_id in ids[:MAX_RESULTS]]

    # Pasos 1 y 2 --------------------------------------------------------

    def _exact(self, query):
        return self._rank(self.exact.get(exact_key(query), []))

    def _is_variant_term(self, term_id):
        """Tipo de variante de SO o término cuyo nombre dice variante/mutación."""

        return term_id in self.variant_ids or any(
            set(words(label)) & VARIANT_WORDS for label in labels(self.by_id[term_id])
        )

    def _approximate(self, query):
        has_variant_word = bool(set(words(query)) & VARIANT_WORDS)
        for drop in (frozenset(), FILLER_WORDS, FILLER_WORDS | VARIANT_WORDS):
            ids = [term_id for key in sorted(loose_keys(query, drop))
                   for term_id in self.loose.get(key, [])]
            if VARIANT_WORDS <= drop and has_variant_word:
                ids = [term_id for term_id in ids if self._is_variant_term(term_id)]
            if ids:
                return self._rank(ids)
        return []

    def _fuzzy(self, query):
        tokens = words(query)
        key = "".join(tokens)
        index = self.fuzzy.get(len(tokens), {})
        if len(key) < FUZZY_MIN_LENGTH or not index:
            return []
        close = difflib.get_close_matches(key, list(index), n=MAX_RESULTS, cutoff=FUZZY_CUTOFF)
        matches = []
        for candidate in close:
            score = difflib.SequenceMatcher(None, key, candidate).ratio()
            for term in self._rank(index[candidate]):
                if term["id"] not in {match.term["id"] for match in matches}:
                    matches.append(Match(term, "fuzzy", score))
        return matches[:MAX_RESULTS]

    # Paso 3 -------------------------------------------------------------

    def _prefixes(self):
        return EMBEDDING_PREFIXES.get(self.model_name.split(":")[0], ("", ""))

    def _cache_path(self):
        if not self.vectors_dir:
            return None
        key = hashlib.sha256(
            f"{self.glossary_digest}|{self.model_name}|{self._prefixes()}|{DOCUMENT_FORMAT}".encode("utf-8")
        ).hexdigest()[:16]
        model = re.sub(r"[^A-Za-z0-9.-]+", "_", self.model_name) or "modelo"
        return self.vectors_dir / f"{model}-{key}.npz"

    def build_vectors(self):
        """Calcula (o carga de la caché) los vectores del glosario."""

        if self._matrix is not None:
            return
        path = self._cache_path()
        if path and path.exists():
            data = np.load(path)
            self._matrix, self._row_terms = data["matrix"], [str(term_id) for term_id in data["ids"]]
            logger.info("Vectores del glosario cargados de %s", path)
            return

        rows, texts = [], []
        for term in self.terms:
            for text in document_texts(term):
                rows.append(term["id"])
                texts.append(self._prefixes()[1] + text)
        vectors = []
        for start in range(0, len(texts), EMBEDDING_BATCH):
            vectors.extend(self.embedder.embed_documents(texts[start:start + EMBEDDING_BATCH]))
        matrix = _normalize(np.asarray(vectors, dtype=np.float32))
        if matrix.shape[0] != len(rows):
            raise RuntimeError("El modelo de embeddings devolvió una cantidad de vectores inesperada.")
        self._matrix, self._row_terms = matrix, rows
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            np.savez(path, matrix=matrix, ids=np.asarray(rows))
            logger.info("Vectores del glosario guardados en %s", path)

    def vector_ranking(self, query, limit=20):
        """Términos más parecidos al término buscado: [(id, similitud), ...].

        Cada término se representa por su mejor texto (inglés o español).
        Puede lanzar la excepción de Ollama; ``search`` la captura.
        """

        self.build_vectors()
        query_vector = _normalize(np.asarray(
            [self.embedder.embed_query(self._prefixes()[0] + query)], dtype=np.float32
        ))[0]
        similarities = self._matrix @ query_vector
        best = {}
        for term_id, similarity in zip(self._row_terms, similarities.tolist()):
            if similarity > best.get(term_id, -2.0):
                best[term_id] = similarity
        ranked = sorted(best.items(), key=lambda item: (-item[1], self.order[item[0]]))
        return ranked[:limit]

    def decide(self, ranked, threshold=None, margin=None):
        """Estado de una búsqueda vectorial a partir del ranking.

        Devuelve (estado, coincidencias, cercanos). Separado del ranking para
        poder probar varios umbrales sin volver a llamar a Ollama (etapa 3).
        """

        threshold = self.threshold if threshold is None else threshold
        margin = self.margin if margin is None else margin
        if threshold is None or margin is None:
            raise ValueError(
                f"El modelo {self.model_name!r} no tiene umbral calibrado: defina "
                "GENOMIA_CONCEPT_THRESHOLD y GENOMIA_CONCEPT_MARGIN o mídalo con "
                "evaluation/concept_search_eval.py."
            )

        def matches(items):
            return [Match(self.by_id[term_id], "vector", score) for term_id, score in items[:MAX_RESULTS]]

        if not ranked or ranked[0][1] < threshold:
            return "not_found", [], matches(ranked)
        top_id, top_score = ranked[0]
        concept = exact_key(self.by_id[top_id]["name"])
        same = [(term_id, score) for term_id, score in ranked
                if exact_key(self.by_id[term_id]["name"]) == concept and score >= threshold]
        close = [(term_id, score) for term_id, score in ranked
                 if exact_key(self.by_id[term_id]["name"]) != concept
                 and score >= threshold and top_score - score < margin]
        if close:
            return "ambiguous", matches([ranked[0], *close]), []
        return "found", matches(same), []

    # Búsqueda -----------------------------------------------------------

    def lexical(self, query):
        """Pasos 1 y 2. Devuelve un ConceptResult o ``None`` si no encontró nada."""

        terms = self._exact(query)
        if terms:
            return ConceptResult(query, "found", [Match(term, "exact") for term in terms], "exact")
        terms = self._approximate(query)
        if terms:
            return ConceptResult(query, "found", [Match(term, "approximate") for term in terms],
                                 "approximate")
        fuzzy = self._fuzzy(query)
        if fuzzy:
            distinct = {exact_key(match.term["name"]) for match in fuzzy}
            return ConceptResult(query, "found" if len(distinct) == 1 else "ambiguous", fuzzy, "fuzzy")
        return None

    def search(self, query, use_vectors=True):
        """Busca un término; nunca lanza excepción por fallas de Ollama."""

        query = str(query or "").strip()
        if not words(query):
            return ConceptResult(query, "not_found")
        result = self.lexical(query)
        if result:
            return result
        if not use_vectors or self.embedder is None:
            return ConceptResult(query, "not_found")
        if self.threshold is None or self.margin is None:
            return ConceptResult(query, "not_found", error=(
                f"búsqueda vectorial no disponible: el modelo {self.model_name!r} no tiene umbral "
                "calibrado (GENOMIA_CONCEPT_THRESHOLD, GENOMIA_CONCEPT_MARGIN)"))
        try:
            status, matches, nearest = self.decide(self.vector_ranking(query))
        except Exception as error:  # Ollama caído, modelo ausente, timeout...
            logger.warning("Búsqueda vectorial de conceptos falló: %s", error)
            return ConceptResult(query, "not_found", error=f"búsqueda vectorial no disponible: {error}")
        return ConceptResult(query, status, matches, "vector", nearest)


def _normalize(matrix):
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.where(norms == 0, 1.0, norms)


# --- Instancia del asistente -------------------------------------------------

def load_concept_glossary(path=CONCEPT_GLOSSARY_PATH):
    """Glosario y su huella (sha256 del archivo, para la caché de vectores)."""

    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError as error:
        raise RuntimeError(
            f"No existe el glosario de conceptos en {path}. "
            "Genéralo con: python scripts/build_concept_glossary.py"
        ) from error
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def default_embedder(model=EMBEDDING_MODEL):
    from langchain_ollama import OllamaEmbeddings

    return OllamaEmbeddings(
        model=model, base_url=OLLAMA_BASE_URL, client_kwargs={"timeout": OLLAMA_TIMEOUT},
    )


@lru_cache(maxsize=1)
def get_concept_index():
    """Índice con la configuración de ``config.py`` (se crea una sola vez)."""

    glossary, digest = load_concept_glossary()
    return ConceptIndex(
        glossary, embedder=default_embedder(), model_name=EMBEDDING_MODEL,
        vectors_dir=CONCEPT_VECTORS_DIR, glossary_digest=digest,
    )


def search_concept(query, use_vectors=True):
    return get_concept_index().search(query, use_vectors=use_vectors)


def main():
    parser = argparse.ArgumentParser(description="Busca términos en el glosario de conceptos.")
    parser.add_argument("terminos", nargs="+")
    parser.add_argument("--sin-vectores", action="store_true", help="Solo pasos exacto y aproximado.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    index = get_concept_index()
    print(f"Modelo de embeddings: {EMBEDDING_MODEL} · umbral {index.threshold} · margen {index.margin}")
    for term in args.terminos:
        result = index.search(term, use_vectors=not args.sin_vectores)
        print(f"\n{term!r} → {result.status} ({result.method or '-'})")
        for label, items in (("", result.matches), ("bajo el umbral: ", result.nearest)):
            for match in items:
                score = "" if match.score is None else f" {match.score:.3f}"
                print(f"  {label}{match.term['id']} · {match.term['name']}{score}")
                if not label:
                    print(f"    {match.term['definition'][:160]}")
        if result.error:
            print(f"  error: {result.error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
