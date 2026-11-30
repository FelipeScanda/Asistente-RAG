"""Pruebas de las herramientas y del bucle del agente.

Ejecutar desde la raíz del proyecto:
    python -m unittest discover -s tests -v

Las pruebas unitarias no necesitan servicios. Las de integración se omiten
automáticamente si Ollama o la base GenomIA no están disponibles.
"""

import json
import unittest
from unittest import mock

import psycopg
import requests
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

import rag
from config import DATABASE_URL, OLLAMA_BASE_URL
from population_frequency import build_privacy_notice, search_population_frequencies
from search_variant import build_variant_conditions, search_structured, validate_question


def ollama_available():
    try:
        requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=3).raise_for_status()
        return True
    except requests.RequestException:
        return False


def database_available():
    try:
        with psycopg.connect(DATABASE_URL, connect_timeout=3):
            return True
    except psycopg.Error:
        return False


SERVICES_READY = ollama_available() and database_available()


class FakeLLM:
    """Sustituto del LLM que devuelve respuestas predefinidas en orden."""

    def __init__(self, *responses):
        self.responses = list(responses)

    def invoke(self, messages):
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def tool_call(name, args, call_id="call_1"):
    return {"name": name, "args": args, "id": call_id, "type": "tool_call"}


class ValidationTests(unittest.TestCase):

    def test_validate_question_rejects_empty_text(self):
        for value in ("", "   ", None, 42):
            with self.assertRaises(ValueError):
                validate_question(value)

    def test_validate_question_strips_spaces(self):
        self.assertEqual(validate_question("  rs328 "), "rs328")


class FilterBuilderTests(unittest.TestCase):

    def test_all_filters_are_parameterized(self):
        conditions, parameters = build_variant_conditions(
            {"rs_id": "rs328", "gene": "LPL", "chromosome": "8"},
            "v.variant_id",
        )

        self.assertEqual(len(conditions), 3)
        self.assertEqual(parameters, ["rs328", "328", "LPL", ["8"]])
        # Los valores nunca se insertan en el texto SQL.
        self.assertNotIn("LPL", " ".join(conditions))

    def test_mitochondrial_aliases(self):
        _, parameters = build_variant_conditions({"chromosome": "MT"}, "af.variant_id")
        self.assertEqual(parameters, [["M", "MT"]])


class PrivacyNoticeTests(unittest.TestCase):

    def test_no_notice_without_masked_populations(self):
        rows = [{"population_code": "TST_NORTH", "is_masked_population": False}]
        self.assertIsNone(build_privacy_notice(rows))

    def test_notice_lists_masked_populations(self):
        rows = [
            {"population_code": "TST_NORTH", "is_masked_population": False},
            {"population_code": "TST_MASKED", "is_masked_population": True},
        ]
        notice = build_privacy_notice(rows)
        self.assertIn("TST_MASKED", notice)
        self.assertNotIn("TST_NORTH", notice)


class RunToolTests(unittest.TestCase):

    def test_unknown_tool_returns_error(self):
        result = rag.run_tool(tool_call("no_existe", {}))
        self.assertIn("error", result)

    def test_tool_exception_returns_error_without_details(self):
        with mock.patch(
            "rag.search_structured",
            side_effect=psycopg.OperationalError("socket /secret/path"),
        ), self.assertLogs("genomia.rag", level="ERROR"):
            result = rag.run_tool(
                tool_call("buscar_estructuradamente", {"consulta": "rs328"})
            )

        self.assertIn("OperationalError", result["error"])
        self.assertNotIn("/secret/path", result["error"])

    def test_population_tool_includes_privacy_notice(self):
        rows = [{"population_code": "TST_MASKED", "is_masked_population": True}]
        with mock.patch(
            "rag.search_population_frequencies",
            return_value=({"rs_id": "rs1"}, rows),
        ):
            result = rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional",
                {"consulta": "frecuencia de rs1"},
            ))

        self.assertIn("TST_MASKED", result["privacy_notice"])


class AnswerQuestionTests(unittest.TestCase):

    def setUp(self):
        self.history = [SystemMessage(content="prompt")]

    def test_llm_failure_restores_history(self):
        with mock.patch.object(rag, "LLM_WITH_TOOLS", FakeLLM(ConnectionError("down"))):
            with self.assertRaises(ConnectionError):
                rag.answer_question("hola", self.history)

        self.assertEqual(len(self.history), 1)

    def test_failure_after_tool_call_restores_history(self):
        first = AIMessage(content="", tool_calls=[
            tool_call("buscar_en_internet", {"consulta": "LPL"}),
        ])
        with mock.patch.object(rag, "LLM_WITH_TOOLS", FakeLLM(first)), \
                mock.patch.object(rag, "LLM", FakeLLM(TimeoutError("lento"))), \
                mock.patch("rag.search_pubmed", return_value={"sources": []}):
            with self.assertRaises(TimeoutError):
                rag.answer_question("¿Qué hace LPL?", self.history)

        self.assertEqual(len(self.history), 1)

    def test_extra_tool_calls_are_answered_but_not_executed(self):
        first = AIMessage(content="", tool_calls=[
            tool_call("buscar_en_internet", {"consulta": "LPL"}, "call_1"),
            tool_call("buscar_estructuradamente", {"consulta": "LPL"}, "call_2"),
        ])
        with mock.patch.object(rag, "LLM_WITH_TOOLS", FakeLLM(first)), \
                mock.patch.object(rag, "LLM", FakeLLM(AIMessage(content="respuesta"))), \
                mock.patch("rag.search_pubmed", return_value={"sources": []}), \
                mock.patch("rag.search_structured") as structured, \
                self.assertLogs("genomia.rag", level="WARNING"):
            tool_name, result, answer = rag.answer_question("LPL", self.history)

        structured.assert_not_called()
        self.assertEqual(tool_name, "buscar_en_internet")
        self.assertEqual(answer, "respuesta")

        tool_messages = [m for m in self.history if isinstance(m, ToolMessage)]
        self.assertEqual({m.tool_call_id for m in tool_messages}, {"call_1", "call_2"})
        skipped = json.loads(tool_messages[1].content)
        self.assertIn("error", skipped)


@unittest.skipUnless(SERVICES_READY, "Requiere Ollama y la base GenomIA con datos sintéticos")
class IntegrationTests(unittest.TestCase):

    def test_structured_search_synthetic_variant(self):
        filters, rows = search_structured("¿Qué sabes de la variante rs900000001?")

        self.assertEqual(filters, {"rs_id": "rs900000001"})
        self.assertEqual(rows[0]["canonical_name"], "TESTVAR_ALPHA")

    def test_masked_population_frequency_has_notice(self):
        _, rows = search_population_frequencies(
            "frecuencia de rs900000001",
            population="TST_MASKED",
        )

        self.assertEqual([row["population_code"] for row in rows], ["TST_MASKED"])
        self.assertIn("TST_MASKED", build_privacy_notice(rows))


if __name__ == "__main__":
    unittest.main()
