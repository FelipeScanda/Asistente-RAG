"""Pruebas de las correcciones a la salida de las herramientas (2026-12-17).

Cada una corresponde a un tipo de frase sin respaldo o de abstención
incorrecta medido en pv2-concepto-v100s-2026-12-17 y pdev-concepto2.
"""

import unittest
from unittest import mock

import numpy as np

import rag
from condition_search import ConditionIndex
from evidence import frequency_evidence, protein_change_text, variant_evidence
from test_tools import tool_call


class ProteinChangeTests(unittest.TestCase):

    def test_substitution_is_translated_by_table(self):
        self.assertEqual(
            protein_change_text("p.E504K"),
            "p.E504K (p.Glu504Lys: ácido glutámico en la posición 504 cambia a lisina)",
        )

    def test_stop_and_synonymous(self):
        self.assertIn("codón de término", protein_change_text("p.R577*"))
        self.assertIn("no cambia", protein_change_text("p.I148I"))
        self.assertIn("valina", protein_change_text("p.(V68M)"))

    def test_other_notations_are_kept(self):
        for change in ("p.Arg3527Gln", "p.F508del", "c.1A>G", None, ""):
            with self.subTest(change=change):
                self.assertEqual(protein_change_text(change), change)


def variant_row(annotations, variant_type="SNV"):
    return {
        "variant_id": "v1", "canonical_name": "X", "variant_type": variant_type,
        "status": "active", "dbsnp_identifiers": [], "placements": [],
        "annotations": annotations,
    }


class VariantEvidenceTests(unittest.TestCase):

    def test_missing_gene_is_explicit(self):
        # rs1333049: sin gen en la base, el modelo escribía "PHF1".
        evidence = variant_evidence(variant_row([
            {"allele": "C", "annotation_type": "clinical_significance",
             "clinical_significance": "risk-factor"},
        ]))
        self.assertIn("ninguna anotación de la base asigna un gen", evidence["content"])

    def test_gene_present_has_no_missing_note(self):
        evidence = variant_row([{"allele": "C", "gene_symbol": "ALDH2"}])
        self.assertNotIn("asigna un gen", variant_evidence(evidence)["content"])

    def test_protein_change_in_annotation(self):
        evidence = variant_evidence(variant_row([
            {"allele": "A", "gene_symbol": "ALDH2", "protein_change": "p.E504K"},
        ]))
        self.assertIn("p.Glu504Lys", evidence["content"])

    def test_snv_definition_only_for_snv(self):
        self.assertEqual(rag.variant_type_labels([variant_row([])]), ["SNV"])
        self.assertEqual(rag.variant_type_labels([variant_row([], "indel")]), [])


class FrequencyEvidenceTests(unittest.TestCase):

    def test_rest_of_alleles(self):
        evidence = frequency_evidence({
            "frequency_id": "f1", "variant_id": "v1", "canonical_name": "X",
            "dbsnp_identifiers": [], "population_code": "P", "allele": "C",
            "allele_frequency": 0.2818,
        })
        self.assertIn("28.18 %", evidence["content"])
        self.assertIn("incluido el de referencia, suman 71.82 %", evidence["content"])


class FrequencyToolTests(unittest.TestCase):

    def test_gene_given_as_identifier(self):
        # "la de PCSK9": el modelo pasaba el gen como identificador.
        exists = lambda filters: "gene" in filters
        with mock.patch("rag.published_variant_exists", side_effect=exists), \
                mock.patch("rag.search_population_frequencies", return_value=({}, [])) as search:
            payload = rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional", {"identificador": "PCSK9"}))
        self.assertEqual(search.call_args.kwargs["explicit"], {"gene": "PCSK9"})
        self.assertIn("es un gen, no una variante", payload["notes"][0])

    def test_unknown_identifier_is_not_turned_into_gene(self):
        with mock.patch("rag.published_variant_exists", return_value=False):
            self.assertIsNone(rag.gene_given_as_identifier({"identifier": "NOEXISTE"}))
        with mock.patch("rag.published_variant_exists", return_value=True):
            # Si el identificador existe como variante, se respeta.
            self.assertIsNone(rag.gene_given_as_identifier({"identifier": "F508del"}))
        self.assertIsNone(rag.gene_given_as_identifier({"rs_id": "rs671"}))
        self.assertIsNone(rag.gene_given_as_identifier(
            {"identifier": "NM_000690.4:c.1510G>A"}))

    def test_population_note_only_when_population_was_chosen(self):
        row = {"frequency_id": "f1", "variant_id": "v1", "population_code": "SYN_CHL_SUR",
               "allele": "A", "allele_frequency": 0.1}
        with mock.patch("rag.search_population_frequencies", return_value=({"rs_id": "rs671"}, [row])):
            chosen = rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional",
                {"identificador": "rs671", "poblacion": "SYN_CHL_SUR"}))
            everyone = rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional", {"identificador": "rs671"}))
        self.assertIn(rag.POPULATION_SUBSTITUTION_NOTE, chosen["notes"])
        self.assertNotIn(rag.POPULATION_SUBSTITUTION_NOTE, everyone["notes"])


class FakeEmbedder:
    """Vectores fijos por palabra clave (sin Ollama)."""

    AXES = ("liver", "lactase", "heart")

    def _vector(self, text):
        text = text.lower()
        words = {"hígado": "liver", "hepatic": "liver", "leche": "lactase",
                 "lactase": "lactase", "coronary": "heart", "corazón": "heart"}
        hits = {axis for word, axis in words.items() if word in text}
        return [1.0 if axis in hits else 0.0 for axis in self.AXES] + [0.1]

    def embed_documents(self, texts):
        return [self._vector(text) for text in texts]

    def embed_query(self, text):
        return self._vector(text)


class ConditionSearchTests(unittest.TestCase):

    def setUp(self):
        self.index = ConditionIndex(
            ["Hepatic steatosis", "Lactase persistence", "Coronary artery disease"],
            FakeEmbedder(), "embeddinggemma")

    def test_spanish_phrase_finds_condition(self):
        self.assertEqual(self.index.suggest("hígado graso")[0], "Hepatic steatosis")

    def test_threshold_filters_unrelated(self):
        self.assertEqual(self.index.suggest("migraña"), [])

    def test_ranking_scores_are_sorted(self):
        scores = [score for _, score in self.index.ranking("hígado graso")]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertTrue(np.isclose(scores[0], 1.0, atol=0.01))

    def test_concept_not_found_suggests_conditions(self):
        result = mock.Mock(status="not_found", matches=[], error=None)
        result.as_dict.return_value = {}
        index = mock.Mock(search=mock.Mock(return_value=result))
        with mock.patch("rag.get_concept_index", return_value=index), \
                mock.patch("rag.best_condition", return_value=None), \
                mock.patch("rag.similar_conditions_by_vector", return_value=["Lactase persistence"]):
            payload = rag.run_tool(tool_call("definir_concepto", {"termino": "intolerancia a la lactosa"}))
        self.assertIn("Lactase persistence", payload["notes"][0])
        self.assertIn("buscar_estructuradamente", payload["notes"][0])

    def test_concept_not_found_without_conditions_keeps_old_note(self):
        result = mock.Mock(status="not_found", matches=[], error=None)
        result.as_dict.return_value = {}
        index = mock.Mock(search=mock.Mock(return_value=result))
        with mock.patch("rag.get_concept_index", return_value=index), \
                mock.patch("rag.best_condition", return_value=None), \
                mock.patch("rag.similar_conditions_by_vector", return_value=[]):
            payload = rag.run_tool(tool_call("definir_concepto", {"termino": "penetrancia"}))
        self.assertIn("buscar_en_internet", payload["notes"][0])


if __name__ == "__main__":
    unittest.main()
