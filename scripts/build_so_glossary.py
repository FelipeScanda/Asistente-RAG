"""Genera el glosario de Sequence Ontology (SO) que usa el asistente.

El asistente definía términos como "missense" o "frameshift" con su
conocimiento interno. Este script extrae las definiciones oficiales de SO
para que la herramienta ``definir_termino_variante`` las entregue como
evidencia citable. Desde el 2026-12-17 las definiciones las entrega
``definir_concepto`` (glosario de conceptos); este glosario solo se usa para
adjuntar la definición de las consecuencias a los resultados de variantes.

Se conservan los términos que descienden de:

- ``sequence_variant`` (SO:0001060): consecuencias, como missense_variant o
  stop_gained (columna ``variant_annotation.consequence``).
- ``sequence_alteration`` (SO:0001059): tipos de variante, como SNV o
  deletion (columna ``variant.variant_type``).

Uso (desde la raíz del proyecto):

    python scripts/build_so_glossary.py              # descarga so.obo
    python scripts/build_so_glossary.py --source so.obo

El resultado (``seeds/so_variant_terms.json``) se versiona en git: el
asistente no descarga nada en tiempo de ejecución. A diferencia de los datos
de prueba, este glosario es una fuente oficial y sí se usa en el clúster.
"""

import argparse
import json
import re
import sys
from pathlib import Path

import requests


SO_OBO_URL = (
    "https://raw.githubusercontent.com/The-Sequence-Ontology/"
    "SO-Ontologies/master/Ontology_Files/so.obo"
)
ROOTS = {"SO:0001060": "sequence_variant", "SO:0001059": "sequence_alteration"}
DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "seeds" / "so_variant_terms.json"
TIMEOUT = 60

QUOTED = r'"((?:[^"\\]|\\.)*)"'
DEFINITION = re.compile(rf"^def: {QUOTED}")
SYNONYM = re.compile(rf"^synonym: {QUOTED} (EXACT|RELATED|NARROW|BROAD)")
# Sinónimos con prefijo de herramienta ("VEP:missense_variant", "snpEff:...").
TOOL_PREFIX = re.compile(r"^[A-Za-z]+:")


def _unescape(text):
    return re.sub(r"\\(.)", r"\1", text)


def parse_obo(text):
    """Devuelve (versión, términos) de un archivo OBO de SO.

    Cada término es {id, name, definition, is_a, synonyms, obsolete}.
    """

    version = None
    match = re.search(r"^data-version: (.+)$", text, re.MULTILINE)
    if match:
        version = match.group(1).strip()

    terms = {}
    for block in text.split("\n\n"):
        lines = block.strip().splitlines()
        if not lines or lines[0] != "[Term]":
            continue
        term = {"is_a": [], "synonyms": [], "obsolete": False, "definition": None}
        for line in lines[1:]:
            if line.startswith("id: "):
                term["id"] = line[4:].strip()
            elif line.startswith("name: "):
                term["name"] = line[6:].strip()
            elif line.startswith("is_a: "):
                term["is_a"].append(line[6:].split()[0])
            elif line.startswith("is_obsolete: true"):
                term["obsolete"] = True
            elif (definition := DEFINITION.match(line)):
                term["definition"] = _unescape(definition.group(1))
            elif (synonym := SYNONYM.match(line)) and synonym.group(2) in ("EXACT", "RELATED"):
                value = _unescape(synonym.group(1)).strip()
                if value and not TOOL_PREFIX.match(value):
                    term["synonyms"].append(value)
        if "id" in term and "name" in term:
            terms[term["id"]] = term
    return version, terms


def descendants(terms, roots):
    """Ids de las raíces y todos sus descendientes por relaciones is_a."""

    children = {}
    for term in terms.values():
        for parent in term["is_a"]:
            children.setdefault(parent, []).append(term["id"])

    found = set()
    pending = list(roots)
    while pending:
        term_id = pending.pop()
        if term_id in found:
            continue
        found.add(term_id)
        pending.extend(children.get(term_id, []))
    return found


def build_glossary(text, source_url):
    version, terms = parse_obo(text)
    missing_roots = [root for root in ROOTS if root not in terms]
    if missing_roots:
        raise ValueError(f"El archivo OBO no contiene las raíces {missing_roots}.")

    selected = []
    for term_id in sorted(descendants(terms, ROOTS)):
        term = terms[term_id]
        if term["obsolete"] or not term["definition"]:
            continue
        selected.append({
            "id": term["id"],
            "name": term["name"],
            "definition": term["definition"],
            "parents": [
                {"id": parent, "name": terms[parent]["name"]}
                for parent in term["is_a"] if parent in terms
            ],
            "synonyms": list(dict.fromkeys(term["synonyms"])),
        })

    return {
        "source": "Sequence Ontology",
        "source_url": source_url,
        "data_version": version,
        "roots": [{"id": root, "name": name} for root, name in ROOTS.items()],
        "terms": selected,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--source", help="Archivo so.obo local (si se omite, se descarga).")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    if args.source:
        text = Path(args.source).read_text(encoding="utf-8")
        source_url = SO_OBO_URL
    else:
        try:
            response = requests.get(SO_OBO_URL, timeout=TIMEOUT)
            response.raise_for_status()
        except requests.RequestException as error:
            sys.exit(f"No se pudo descargar so.obo: {error}")
        text = response.text
        source_url = SO_OBO_URL

    glossary = build_glossary(text, source_url)
    args.output.write_text(json.dumps(glossary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(glossary['terms'])} términos (SO {glossary['data_version']}) en {args.output}")


if __name__ == "__main__":
    main()
