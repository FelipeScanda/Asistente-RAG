"""Pruebas de las correcciones tras la revisión manual de pv3-base (2026-12-22).

- ``add_named_drug``: fármaco nombrado por el usuario y omitido en la llamada.
- ``cited_study_note``: con datos de GenomIA, ofrecerlos en vez de mostrarlos.
- ``population_labels`` y ``population_summary``: nombres legibles.
Las definiciones en español se prueban en ``test_sequence_ontology.py``.
"""

import os
import tempfile
import unittest
from unittest import mock

from langchain_core.messages import AIMessage

import rag
from population_frequency import population_labels, population_summary
from test_tools import FakeLLM, tool_call


CATALOG = [
    {"code": "SYN_CHL", "name": "Cohorte chilena - Total", "is_internal": True,
     "is_masked": False, "parent_code": None, "variants_with_frequency": 51},
    {"code": "SYN_CHL_SUR", "name": "Cohorte chilena - Sur", "is_internal": True,
     "is_masked": False, "parent_code": "SYN_CHL", "variants_with_frequency": 50},
    {"code": "SYN_MASK", "name": "Cohorte enmascarada", "is_internal": True,
     "is_masked": True, "parent_code": None, "variants_with_frequency": 51},
    {"code": "1000G", "name": "1000 Genomes (global)", "is_internal": False,
     "is_masked": False, "parent_code": None, "variants_with_frequency": 48},
    {"code": "TST", "name": "Synthetic North", "is_internal": False,
     "is_masked": False, "parent_code": None, "variants_with_frequency": 2},
    {"code": "VACIA", "name": "Sin datos", "is_internal": False,
     "is_masked": False, "parent_code": None, "variants_with_frequency": 0},
]


class NamedDrugTests(unittest.TestCase):

    def test_detects_the_drug(self):
        for text, drug in (
            ("¿Qué variantes tienen anotada respuesta a la fenitoína?", "fenitoina"),
            ("variantes de respuesta al tramadol", "tramadol"),
            ("que afecta el metabolismo de la sertralina", "sertralina"),
            ("sensibilidad a los anticoagulantes", "anticoagulantes"),
            ("respuesta al medicamento clopidogrel", "clopidogrel"),
        ):
            with self.subTest(text=text):
                self.assertEqual(rag.named_drug(text), drug)

    def test_general_questions_have_no_drug(self):
        for text in (
            "¿Qué variantes de la base están asociadas a respuesta a fármacos?",
            "variantes con respuesta a medicamentos",
            "respuesta a algún tratamiento",
            "variantes drug-response",
            None,
        ):
            with self.subTest(text=text):
                self.assertIsNone(rag.named_drug(text))

    def test_omitted_drug_replaces_the_general_filter(self):
        call = tool_call("buscar_estructuradamente", {
            "significancia_clinica": "drug-response", "consulta": "respuesta a la fenitoína", "limite": 10,
        })
        changed, note = rag.add_named_drug(call, "¿Qué variantes tienen respuesta a la fenitoína?")
        self.assertEqual(changed["args"], {"limite": 10, "condicion": "fenitoina"})
        self.assertIn("fenitoina", note)
        self.assertIn("significancia_clinica", call["args"])  # la original no cambia

    def test_drug_response_as_condition_is_not_a_drug(self):
        # "respuesta a los anticoagulantes", prueba manual en el Mac.
        call = tool_call("buscar_estructuradamente", {
            "significancia_clinica": "drug-response", "condicion": "drug response",
        })
        changed, _ = rag.add_named_drug(call, "¿Qué variantes afectan la respuesta a los anticoagulantes?")
        self.assertEqual(changed["args"], {"condicion": "anticoagulantes"})

    def test_other_calls_are_untouched(self):
        query = "respuesta a la fenitoína"
        for name, args in (
            ("buscar_estructuradamente", {"significancia_clinica": "drug-response", "condicion": "Phenytoin response"}),
            ("buscar_estructuradamente", {"significancia_clinica": "drug-response", "identificador": "rs1057910"}),
            ("buscar_estructuradamente", {"significancia_clinica": "pathogenic"}),
            ("buscar_en_internet", {"consulta": "phenytoin"}),
        ):
            with self.subTest(args=args):
                call = tool_call(name, args)
                self.assertEqual(rag.add_named_drug(call, query), (call, None))

    def test_the_turn_runs_and_logs_the_changed_call(self):
        calls = AIMessage(content="", tool_calls=[
            tool_call("buscar_estructuradamente", {"significancia_clinica": "drug-response"}),
        ])
        fake = FakeLLM(calls, AIMessage(content="No hay variantes."))
        empty = {"filters": {"condition": "ibuprofeno"}, "evidence": [], "notices": []}
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(rag, "TURN_LOG_PATH", os.path.join(directory, "t.jsonl")), \
                mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake), \
                mock.patch.object(rag, "run_tool", return_value=empty) as run_tool:
            record = rag.answer_question("que variantes dan respuesta al ibuprofeno?", rag.Session())
        self.assertEqual(run_tool.call_args.args[0]["args"], {"condicion": "ibuprofeno"})
        self.assertEqual(record["tool_calls"][0]["added_condition"], "ibuprofeno")
        self.assertIn("no muestres las de otros", record["tool_calls"][0]["result_text"])


class CitedStudyOfferTests(unittest.TestCase):

    QUERY = "que encontró el estudio de Muñoz et al. 2020 sobre PNPLA3?"
    FOUND = {"filters": {"gene": "PNPLA3"}, "evidence": [{"content": "x"}]}

    def test_genomia_data_is_offered(self):
        note = rag.cited_study_note(self.QUERY, "buscar_estructuradamente", self.FOUND)
        self.assertIn("No encontré ese estudio (Muñoz et al. 2020)", note)
        self.assertIn("información sobre PNPLA3. ¿Quieres que te la muestre?", note)

    def test_articles_and_empty_results_keep_the_general_note(self):
        general = rag.cited_study_note(self.QUERY)
        self.assertEqual(rag.cited_study_note(self.QUERY, "buscar_en_internet", self.FOUND), general)
        empty = {"filters": {"gene": "PNPLA3"}, "evidence": []}
        self.assertEqual(rag.cited_study_note(self.QUERY, "buscar_estructuradamente", empty), general)


class PopulationNameTests(unittest.TestCase):

    def test_labels_group_subcohorts_and_hide_codes(self):
        self.assertEqual(
            population_labels(CATALOG[:4]),
            ["Cohorte chilena (Total, Sur)", "Cohorte enmascarada", "1000 Genomes (global)"],
        )
        self.assertEqual(population_labels([{"code": "NUEVA"}]), ["NUEVA"])

    def test_summary_is_short_and_ordered_by_coverage(self):
        self.assertEqual(
            population_summary(CATALOG, others=1),
            "Cohorte chilena (Total, Sur) y otras, como 1000 Genomes (global)",
        )
        self.assertEqual(population_summary([]), "")

    def test_population_can_be_given_by_name(self):
        rag.population_aliases.cache_clear()
        self.addCleanup(rag.population_aliases.cache_clear)
        with mock.patch.object(rag, "population_catalog", return_value=CATALOG):
            self.assertTrue(rag.population_mentioned("Cohorte chilena - Sur", ["en el sur"]))


if __name__ == "__main__":
    unittest.main()
