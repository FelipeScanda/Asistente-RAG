"""Pruebas del glosario de Sequence Ontology (sin servicios externos)."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import rag  # noqa: E402
from build_so_glossary import build_glossary, parse_obo  # noqa: E402
from evidence import ontology_evidence  # noqa: E402
from sequence_ontology import glossary_for, lookup_term, parent_definitions, term_key  # noqa: E402


OBO = r'''format-version: 1.2
data-version: 2099-01-01

[Term]
id: SO:0001060
name: sequence_variant
def: "A sequence_variant is a non exact copy." [SO:ke]

[Term]
id: SO:0001059
name: sequence_alteration
def: "A deviation from another sequence." [SO:ke]

[Term]
id: SO:0001583
name: missense_variant
def: "A variant with a \"different\" amino acid." [SO:ke] {comment="x"}
synonym: "missense" EXACT []
synonym: "VEP:missense_variant" EXACT VAR []
synonym: "silent" NARROW []
is_a: SO:0001060 ! sequence_variant

[Term]
id: SO:0009999
name: old_variant
def: "Obsolete." []
is_obsolete: true
is_a: SO:0001060 ! sequence_variant

[Term]
id: SO:0000704
name: gene
def: "Not a variant." []
'''

# Valores reales de variant_annotation.consequence y variant.variant_type en
# la base local: todos deben tener definición en el glosario versionado.
DATABASE_TERMS = [
    "missense_variant", "intron_variant", "upstream_transcript_variant",
    "synonymous_variant", "stop_gained", "non_coding_transcript_variant",
    "frameshift_variant", "splice_donor_variant", "inframe_deletion",
    "inframe_insertion", "3_prime_UTR_variant", "SNV", "indel",
]


class BuildGlossaryTests(unittest.TestCase):

    def test_parse_obo_reads_definitions_and_synonyms(self):
        version, terms = parse_obo(OBO)
        self.assertEqual(version, "2099-01-01")
        missense = terms["SO:0001583"]
        self.assertEqual(missense["definition"], 'A variant with a "different" amino acid.')
        # Se descartan los sinónimos con prefijo de herramienta y los NARROW.
        self.assertEqual(missense["synonyms"], ["missense"])

    def test_glossary_keeps_only_live_variant_terms(self):
        glossary = build_glossary(OBO, "fuente")
        names = [term["name"] for term in glossary["terms"]]
        self.assertIn("missense_variant", names)
        self.assertNotIn("old_variant", names)
        self.assertNotIn("gene", names)
        self.assertEqual(glossary["data_version"], "2099-01-01")

    def test_missing_roots_fail(self):
        with self.assertRaises(ValueError):
            build_glossary("data-version: x\n", "fuente")


class LookupTests(unittest.TestCase):

    def test_term_key(self):
        self.assertEqual(term_key("3'UTR variant"), "3_utr_variant")

    def test_name_synonym_and_id(self):
        for text, expected in [
            ("missense_variant", "missense_variant"), ("Missense", "missense_variant"),
            ("variante missense", "missense_variant"), ("frameshift", "frameshift_variant"),
            ("nonsense", "stop_gained"), ("SO:0001627", "intron_variant"),
            ("splice donor", "splice_donor_variant"),
        ]:
            terms, _, _ = lookup_term(text)
            self.assertEqual([t["name"] for t in terms][:1], [expected], text)

    def test_unknown_term_suggests_names(self):
        terms, suggestions, _ = lookup_term("misense")
        self.assertEqual(terms, [])
        self.assertIn("missense_variant", suggestions)

    def test_empty_term_is_rejected(self):
        with self.assertRaises(ValueError):
            lookup_term("  ")

    def test_database_terms_are_defined(self):
        for text in DATABASE_TERMS:
            terms, _, _ = lookup_term(text)
            self.assertTrue(terms, text)
            self.assertTrue(terms[0]["definition"], text)

    def test_glossary_for_deduplicates_and_skips_unknown(self):
        terms, version = glossary_for(
            ["missense_variant", None, "", "missense", "no_existe_xyz", "stop_gained"]
        )
        self.assertEqual([t["name"] for t in terms], ["missense_variant", "stop_gained"])
        self.assertTrue(version)

    def test_glossary_for_respects_limit(self):
        terms, _ = glossary_for(DATABASE_TERMS, limit=2)
        self.assertEqual(len(terms), 2)

    def test_glossary_file_is_versioned_with_source(self):
        glossary = json.loads((ROOT / "seeds" / "so_variant_terms.json").read_text())
        self.assertEqual(glossary["source"], "Sequence Ontology")
        self.assertTrue(glossary["data_version"])


class OntologyEvidenceTests(unittest.TestCase):

    def test_evidence_quotes_official_definition(self):
        terms, _, version = lookup_term("missense")
        evidence = ontology_evidence(terms[0], parent_definitions(terms[0]), version)
        self.assertEqual(evidence["key"], "so:SO:0001583")
        self.assertIn(f'"{terms[0]["definition"]}"', evidence["content"])
        self.assertIn("nonsynonymous_variant (SO:0001992)", evidence["content"])
        self.assertEqual(evidence["url"], "https://purl.obolibrary.org/obo/SO_0001583")
        self.assertIn("Sequence Ontology", evidence["citation"])

    def test_compact_evidence_keeps_only_definition(self):
        terms, _, version = lookup_term("missense")
        evidence = ontology_evidence(terms[0], parent_definitions(terms[0]), version, compact=True)
        self.assertIn(f'"{terms[0]["definition"]}"', evidence["content"])
        self.assertNotIn("nonsynonymous_variant", evidence["content"])
        self.assertEqual(evidence["key"], "so:SO:0001583")

    def test_tool_reports_unknown_term(self):
        payload = json.loads(rag.definir_termino_variante.invoke({"termino": "pathogenic"}))
        self.assertEqual(payload["evidence"], [])
        self.assertIn("no es un término de variante", payload["notes"][0])

    def test_tool_returns_definition(self):
        payload = json.loads(rag.definir_termino_variante.invoke({"termino": "frameshift"}))
        self.assertEqual(payload["evidence"][0]["source_type"], "sequence_ontology")


if __name__ == "__main__":
    unittest.main()
