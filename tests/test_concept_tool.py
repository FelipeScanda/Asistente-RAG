"""Pruebas de la herramienta definir_concepto y sus evidencias (sin Ollama)."""

import json
import unittest
from pathlib import Path
from unittest import mock

import rag
from concept_search import ConceptIndex
from config import CONCEPT_GLOSSARY_PATH
from evidence import concept_evidence
from tests.test_concept_search import GLOSSARY, FakeEmbedder, term

SOURCES = {"SO": {"version": "2026-08-07"}, "NHGRI": {"version": "descargado 2026-12-17"},
           "ClinVar": {"version": "2025-08-15"}}


def define(index, termino):
    with mock.patch.object(rag, "get_concept_index", return_value=index):
        return json.loads(rag.definir_concepto.invoke({"termino": termino}))


class ConceptEvidenceTest(unittest.TestCase):
    def test_so_term_keeps_sequence_ontology_format(self):
        so = term("SO:0001587", "stop_gained", "A premature stop codon.", synonyms=["nonsense"])
        evidence = concept_evidence(so, SOURCES, [{"id": "SO:0001060", "name": "sequence_variant",
                                                   "definition": "A variant."}])
        self.assertEqual(evidence["source_type"], "sequence_ontology")
        # Misma clave que las definiciones adjuntas a las variantes: no se duplica.
        self.assertEqual(evidence["key"], "so:SO:0001587")
        self.assertIn("sequence_variant (SO:0001060)", evidence["content"])
        self.assertIn("2026-08-07", evidence["citation"])

    def test_nhgri_prefers_official_spanish(self):
        allele = GLOSSARY["terms"][3]
        evidence = concept_evidence(allele, SOURCES)
        self.assertEqual(evidence["source_type"], "nhgri_glossary")
        self.assertIn('español: "Un alelo es una versión', evidence["content"])
        self.assertIn("Allele (Alelo)", evidence["citation"])
        english_only = term("NHGRI:SNP", "SNP", "A SNP is a variant.", source="NHGRI")
        self.assertIn('(en inglés): "A SNP is a variant."', concept_evidence(english_only, SOURCES)["content"])

    def test_clinvar_delegated_is_not_presented_as_definition(self):
        benign = term("ClinVar:germline:Benign", "Benign", "As recommended by ACMG/AMP.",
                      source="ClinVar", definition_type="delegated", classification="germline",
                      references=["https://www.ncbi.nlm.nih.gov/pubmed/25741868"])
        content = concept_evidence(benign, SOURCES)["content"]
        self.assertIn("ClinVar no define", content)
        self.assertIn("25741868", content)

    def test_clinvar_aggregate_rule_lists_conditions(self):
        rule = term("ClinVar:aggregate_germline:Conflicting", "Conflicting classifications",
                    "Conflicting classifications.", source="ClinVar", definition_type="aggregate_rule",
                    applies_when=["Any pathogenic term AND any benign term"])
        self.assertIn("Se asigna cuando: Any pathogenic term AND any benign term",
                      concept_evidence(rule, SOURCES)["content"])


class DefineConceptToolTest(unittest.TestCase):
    def index(self, **kwargs):
        options = {"embedder": FakeEmbedder(), "threshold": 0.8, "margin": 0.05, **kwargs}
        return ConceptIndex({**GLOSSARY, "sources": SOURCES}, **options)

    def test_found_returns_all_sources_of_the_concept(self):
        payload = define(self.index(), "allele")
        self.assertEqual({item["key"] for item in payload["evidence"]},
                         {"so:SO:0001023", "concept:NHGRI:Allele"})
        # En español solo el NHGRI tiene el nombre ("Alelo").
        self.assertEqual([item["key"] for item in define(self.index(), "alelos")["evidence"]],
                         ["concept:NHGRI:Allele"])
        # Solo la nota contra agregar datos de memoria a la definición.
        self.assertEqual(payload["notes"], [rag.DEFINITION_NOTE])
        self.assertEqual(payload["concept_search"]["status"], "found")

    def test_ambiguous_warns_to_choose(self):
        payload = define(self.index(threshold=0.6), "amino y stop")
        self.assertEqual(payload["concept_search"]["status"], "ambiguous")
        self.assertGreater(len(payload["evidence"]), 1)
        self.assertEqual(payload["notes"][0], rag.DEFINITION_NOTE)
        self.assertIn("varios conceptos", payload["notes"][1])
        self.assertIn("no combines", payload["notes"][1])

    def test_not_found_forbids_memory_definition(self):
        payload = define(self.index(), "receta de pan")
        self.assertEqual(payload["evidence"], [])
        self.assertIn("No lo definas con tu conocimiento", payload["notes"][0])
        self.assertIn("buscar_en_internet", payload["notes"][0])

    def test_variant_identifier_points_to_structured_search(self):
        payload = define(self.index(), "rs429358")
        self.assertEqual(payload["evidence"], [])
        self.assertIn("buscar_estructuradamente", payload["notes"][0])

    def test_vector_failure_is_logged_not_raised(self):
        payload = define(self.index(embedder=FakeEmbedder(fail=True)), "amino")
        self.assertEqual(payload["concept_search"]["status"], "not_found")
        self.assertIn("no disponible", payload["concept_search"]["error"])

    def test_empty_term_is_an_argument_error(self):
        with mock.patch.object(rag, "get_concept_index", return_value=self.index()):
            result = rag.run_tool({"name": "definir_concepto", "args": {"termino": " "}, "id": "x"})
        self.assertIn("Argumentos inválidos", result["error"])


@unittest.skipUnless(Path(CONCEPT_GLOSSARY_PATH).exists(), "glosario de conceptos no generado")
class VersionedGlossaryToolTest(unittest.TestCase):
    """Con el glosario real y solo los pasos léxicos (sin Ollama)."""

    @classmethod
    def setUpClass(cls):
        glossary = json.loads(Path(CONCEPT_GLOSSARY_PATH).read_text(encoding="utf-8"))
        cls.index = ConceptIndex(glossary)

    def test_variant_type_keeps_so_definition_with_parents(self):
        payload = define(self.index, "frameshift")
        self.assertEqual(payload["evidence"][0]["source_type"], "sequence_ontology")
        self.assertIn("Es un tipo de:", payload["evidence"][0]["content"])

    def test_general_concepts_are_found(self):
        for text, key in (("alelo", "concept:NHGRI:Allele"), ("ADN", "concept:NHGRI:Deoxyribonucleic-Acid-DNA"),
                          ("pathogenic", "concept:ClinVar:germline:Pathogenic")):
            with self.subTest(text=text):
                keys = {item["key"] for item in define(self.index, text)["evidence"]}
                self.assertIn(key, keys)


if __name__ == "__main__":
    unittest.main()
