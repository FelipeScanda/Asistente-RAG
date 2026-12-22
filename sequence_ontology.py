"""Consulta del glosario oficial de Sequence Ontology (SO).

El glosario (``seeds/so_variant_terms.json``) lo genera
``scripts/build_so_glossary.py`` a partir del archivo oficial ``so.obo``.
Desde el 2026-12-17 solo se usa para adjuntar la definición oficial de las
consecuencias (missense_variant, frameshift_variant...) a los resultados de
variantes y genes (``glossary_for``). Las preguntas de conceptos las responde
``definir_concepto`` con el glosario de conceptos (``concept_search.py``).

La búsqueda acepta el nombre del término (missense_variant), sus sinónimos
oficiales (missense, nonsense), el identificador (SO:0001583) y variantes de
escritura (espacios, guiones, mayúsculas). Si no encuentra el término,
sugiere nombres parecidos.
"""

import difflib
import json
import re
from functools import lru_cache

from config import SO_GLOSSARY_PATH, SO_TRANSLATIONS_PATH


MAX_TERMS = 3
MAX_SUGGESTIONS = 5
# Máximo de definiciones adjuntas a un resultado (limita el contexto).
MAX_GLOSSARY_TERMS = 5
# Prefijos que el modelo suele anteponer ("variante missense", "variant_...").
LEADING_WORDS = ("variante_de_", "variante_", "variant_")


def term_key(text):
    """Forma normalizada para comparar: minúsculas y palabras unidas por _."""

    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")


@lru_cache(maxsize=1)
def load_glossary(path=SO_GLOSSARY_PATH):
    """Carga el glosario y construye un índice clave → ids de término."""

    try:
        with open(path, encoding="utf-8") as source:
            glossary = json.load(source)
    except FileNotFoundError as error:
        raise RuntimeError(
            f"No existe el glosario de Sequence Ontology en {path}. "
            "Genéralo con: python scripts/build_so_glossary.py"
        ) from error

    terms = {term["id"]: term for term in glossary["terms"]}
    index = {}
    for term in glossary["terms"]:
        for label in [term["id"], term["name"], *term.get("synonyms", [])]:
            ids = index.setdefault(term_key(label), [])
            if term["id"] not in ids:
                ids.append(term["id"])
    return glossary, terms, index


@lru_cache(maxsize=1)
def load_translations(path=SO_TRANSLATIONS_PATH):
    """{id: (definición original, traducción)}; vacío si falta el archivo."""

    try:
        with open(path, encoding="utf-8") as source:
            terms = json.load(source)["terms"]
    except FileNotFoundError:
        return {}
    return {term["id"]: (term["definition"], term["definition_es"]) for term in terms}


def spanish_definition(term):
    """Traducción fija de la definición de ``term``, o ``None``.

    Solo vale si el original no cambió desde que se tradujo: con un glosario
    regenerado se vuelve al inglés en vez de citar una traducción vieja.
    """

    original, translation = load_translations().get(term.get("id"), (None, None))
    return translation if translation and original == term.get("definition") else None


def _candidates(key):
    yield key
    yield f"{key}_variant"
    for prefix in LEADING_WORDS:
        if key.startswith(prefix):
            yield key[len(prefix):]
            yield f"{key[len(prefix):]}_variant"


def lookup_term(text):
    """Busca un término de SO.

    Devuelve (términos, sugerencias, versión): ``términos`` es una lista
    (más de uno si un sinónimo es ambiguo) y ``sugerencias`` contiene
    nombres parecidos cuando no hay coincidencias.
    """

    glossary, terms, index = load_glossary()
    key = term_key(text)
    if not key:
        raise ValueError("Indica el término que quieres definir.")

    for candidate in _candidates(key):
        ids = index.get(candidate)
        if ids:
            return [terms[term_id] for term_id in ids[:MAX_TERMS]], [], glossary["data_version"]

    names = {term_key(term["name"]): term["name"] for term in terms.values()}
    close = difflib.get_close_matches(key, list(names), n=MAX_SUGGESTIONS, cutoff=0.6)
    return [], [names[match] for match in close], glossary["data_version"]


def glossary_for(labels, limit=MAX_GLOSSARY_TERMS):
    """Términos de SO de las etiquetas dadas (por ejemplo, consecuencias).

    Se usa para adjuntar automáticamente la definición de las consecuencias
    que aparecen en un resultado: así, si el modelo explica qué es un
    missense_variant, lo hace con una fuente citable. Omite etiquetas vacías
    o desconocidas y no repite términos. Devuelve (términos, versión).
    """

    glossary, _, _ = load_glossary()
    found = []
    seen = set()
    for label in labels:
        if len(found) >= limit:
            break
        if not label or not term_key(label):
            continue
        terms, _, _ = lookup_term(label)
        if terms and terms[0]["id"] not in seen:
            seen.add(terms[0]["id"])
            found.append(terms[0])
    return found, glossary["data_version"]


def parent_definitions(term):
    """Términos padre (is_a) con su definición, si están en el glosario."""

    _, terms, _ = load_glossary()
    return [
        terms.get(parent["id"], {"id": parent["id"], "name": parent["name"], "definition": None})
        for parent in term.get("parents", [])
    ]
