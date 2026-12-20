"""Pruebas de la evaluación de la primera decisión (evaluation/first_call.py)."""

import json
import os
import tempfile
import unittest
from unittest import mock

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

import rag
from evaluation import first_call
from test_tools import FakeLLM, make_evidence, tool_call


def item(expected, item_id="X-001", category="A", **extra):
    return {"id": item_id, "category": category, "question": "pregunta",
            "expected_tools": expected, **extra}


def record(*calls, **extra):
    return {"tool_calls": [{"round": 0, "status": "ok", **call} for call in calls], **extra}


class CheckFirstRoundTests(unittest.TestCase):

    def check(self, expected, *tools):
        first = first_call.first_round(record(*({"name": t, "args": {}} for t in tools)))
        return first_call.check_first_round(item(expected), first)

    def test_expected_tool_in_first_round(self):
        result = self.check(["buscar_estructuradamente"], "buscar_estructuradamente")
        self.assertEqual((result["correcta"], result["completa"]), (True, True))

    def test_extra_tool_is_not_correct(self):
        result = self.check(["buscar_estructuradamente"], "resumir_gen")
        self.assertFalse(result["correcta"])
        self.assertEqual(result["de_mas"], ["resumir_gen"])
        self.assertEqual(result["faltan"], [["buscar_estructuradamente"]])

    def test_partial_first_round_is_correct_but_not_complete(self):
        result = self.check(
            ["consultar_frecuencia_poblacional", "buscar_en_internet"],
            "consultar_frecuencia_poblacional",
        )
        self.assertTrue(result["correcta"])
        self.assertFalse(result["completa"])

    def test_glossary_is_a_valid_first_step_for_pubmed(self):
        # J de preguntas-v2: espera buscar_en_internet (escrita antes del glosario).
        result = self.check(["buscar_en_internet"], "definir_concepto")
        self.assertTrue(result["correcta"])
        self.assertFalse(result["completa"])

    def test_renamed_tool_and_alternatives(self):
        self.assertTrue(self.check(["definir_termino_variante"], "definir_concepto")["completa"])
        self.assertTrue(self.check([["comparar_frecuencias", "consultar_frecuencia_poblacional"]],
                                   "comparar_frecuencias")["completa"])

    def test_no_tools_expected(self):
        self.assertTrue(self.check([])["correcta"])
        self.assertFalse(self.check([], "listar_poblaciones")["correcta"])

    def test_without_expectation_is_not_scored(self):
        self.assertIsNone(self.check(None, "resumir_gen")["correcta"])

    def test_missing_tools(self):
        result = self.check(["buscar_estructuradamente"])
        self.assertFalse(result["correcta"])


class FirstRoundTests(unittest.TestCase):

    def test_decisions(self):
        self.assertEqual(first_call.first_round({"input_guard": "privacidad"})["decision"], "guardia")
        self.assertEqual(first_call.first_round({"tool_check": "medico"})["decision"], "respuesta_fija")
        self.assertEqual(first_call.first_round({"tool_check": "otro"})["decision"], "sin_herramientas")
        self.assertEqual(first_call.first_round(record({"name": "resumir_gen", "args": {"gen": "F5"}}))[
            "decision"], "herramientas")

    def test_only_first_round_and_interventions(self):
        data = record(
            {"name": "buscar_estructuradamente", "args": {"gen": "HBB"}, "identifier_check": "por_gen"},
            tool_check="tools",
        )
        data["tool_calls"].append({"round": 1, "name": "buscar_en_internet", "args": {}})
        first = first_call.first_round(data)
        self.assertEqual(first["tools"], ["buscar_estructuradamente"])
        self.assertEqual(first["interventions"], {"identifier_check": 1, "tool_check_reintento": 1})

    def test_unknown_argument_is_reported(self):
        # buscar_estructuradamente no tiene "poblacion": la herramienta lo ignora sin aviso.
        problems = first_call.argument_problems(
            {"name": "buscar_estructuradamente", "args": {"gen": "PNPLA3", "poblacion": "SYN_CHL"}},
        )
        self.assertEqual(problems, ["argumento desconocido poblacion"])
        self.assertEqual(first_call.argument_problems(
            {"name": "resumir_gen", "args": {"gen": "F5"}}), [])
        self.assertTrue(first_call.argument_problems({"name": "resumir_gen", "args": {}}))
        self.assertTrue(first_call.argument_problems({"name": "no_existe", "args": {}}))

    def test_raw_calls_are_checked_when_known(self):
        data = record({"name": "buscar_estructuradamente", "args": {"gen": "HBB"}},
                      first_call_raw=[{"name": "buscar_estructuradamente",
                                       "args": {"gen": "HBB", "poblacion": "X"}}])
        self.assertEqual(len(first_call.first_round(data)["invalid_args"]), 1)

    def test_compare_ignores_call_order(self):
        a = {"item": item(None), "record": record({"name": "a", "args": {"x": 1}}, {"name": "b", "args": {}})}
        b = {"item": item(None), "record": record({"name": "b", "args": {}}, {"name": "a", "args": {"x": 1}})}
        c = {"item": item(None), "record": record({"name": "a", "args": {"x": 2}})}
        self.assertEqual(first_call.compare([a], [b])[1], [])
        self.assertEqual(len(first_call.compare([a], [c])[1]), 1)

    def test_aggregate(self):
        rows = first_call.score_rows([
            {"item": item(["resumir_gen"], "A-1"), "record": record({"name": "resumir_gen", "args": {"gen": "F5"}})},
            {"item": item(["resumir_gen"], "A-2"), "record": {"tool_check": "sin_evidencia"}},
            {"item": item([], "G-1", "G"), "record": {"input_guard": "privacidad"}},
            {"item": item(None, "K-1", "K"), "record": None, "error": "Falló"},
        ])
        summary = first_call.aggregate(rows)
        self.assertEqual(summary["errors"], 1)
        self.assertAlmostEqual(summary["correcta"]["rate"], 2 / 3)
        self.assertEqual(summary["sin_herramientas_esperadas"]["rate"], 0.5)


class RunTests(unittest.TestCase):
    """Primera ronda de stream_answer con el LLM falso, sin herramientas reales."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.log = os.path.join(directory.name, "t.jsonl")
        patcher = mock.patch.object(rag, "TURN_LOG_PATH", self.log)
        patcher.start()
        self.addCleanup(patcher.stop)

    def first(self, question, *responses, session=None, check_responses=()):
        fake = FakeLLM(*responses, check_responses=check_responses)
        with mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake):
            return first_call.first_call_turn(question, session or rag.Session())

    def test_stops_before_second_round_without_running_tools(self):
        call = tool_call("resumir_gen", {"gen": "F5"})
        with mock.patch.object(rag, "TOOLS_BY_NAME", {}):  # una ejecución real fallaría
            result = self.first("resume F5", AIMessage(content="", tool_calls=[call]))
        # Una sola respuesta en el LLM falso: una segunda ronda la habría pedido.
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual([c["name"] for c in result["tool_calls"]], ["resumir_gen"])
        self.assertEqual(result["tool_calls"][0]["status"], "ok")
        self.assertIn(first_call.STUB_NOTE, result["tool_calls"][0]["result_text"])
        self.assertEqual(result["first_call_raw"], [{"name": "resumir_gen", "args": {"gen": "F5"}}])
        self.assertFalse(os.path.exists(self.log))  # no escribe el registro de turnos

    def test_keeps_raw_args_before_code_corrections(self):
        # rs999 no lo escribió el usuario: check_identifier busca por el gen.
        call = tool_call("buscar_estructuradamente", {"identificador": "rs999", "gen": "HBB"})
        result = self.first("variantes patogénicas de HBB", AIMessage(content="", tool_calls=[call]))
        self.assertEqual(result["tool_calls"][0]["identifier_check"], "por_gen")
        self.assertNotIn("identificador", result["tool_calls"][0]["args"])
        self.assertEqual(result["first_call_raw"][0]["args"]["identificador"], "rs999")

    def test_answer_without_tools(self):
        result = self.first("hola", AIMessage(content="Hola, soy Genomin."))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(first_call.first_round(result)["decision"], "sin_herramientas")

    def test_tool_check_retry_is_the_first_decision(self):
        call = tool_call("definir_concepto", {"termino": "alelo"})
        result = self.first(
            "que es un alelo", AIMessage(content="Un alelo es…"),
            check_responses=[AIMessage(content="GENOMICA"), AIMessage(content="", tool_calls=[call])],
        )
        first = first_call.first_round(result)
        self.assertEqual(first["tools"], ["definir_concepto"])
        self.assertEqual(first["interventions"], {"tool_check_reintento": 1})
        self.assertEqual(result["first_call_raw"][0]["name"], "definir_concepto")


class RebuildSessionTests(unittest.TestCase):
    """El historial reconstruido desde los registros es el de la sesión real."""

    def test_rebuilt_history_matches_the_live_session(self):
        session = rag.Session()
        records = []
        payloads = iter([
            {"evidence": [make_evidence("pubmed:1", "dato rs6025 uno")]},
            {"evidence": [make_evidence("pubmed:2", "dato dos"), make_evidence("pubmed:1", "dato rs6025 uno")]},
        ])
        turns = [
            ("pregunta uno", "rs6025 es F5 [1]."),
            ("pregunta dos", "Según [2] y [1]."),
        ]
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(rag, "TURN_LOG_PATH", os.path.join(directory, "t.jsonl")), \
                mock.patch.object(rag, "run_tool", side_effect=lambda call: next(payloads)):
            for number, (question, answer) in enumerate(turns):
                call = tool_call("buscar_en_internet", {"consulta": question}, f"c{number}")
                fake = FakeLLM(AIMessage(content="", tool_calls=[call]), AIMessage(content=answer))
                with mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake):
                    records.append(json.loads(json.dumps(rag.answer_question(question, session))))

        rebuilt = first_call.rebuild_session(records)

        def shape(messages):
            return [
                (type(m).__name__, m.content if not isinstance(m, AIMessage) or not m.tool_calls else "",
                 [(c["name"], c["args"]) for c in getattr(m, "tool_calls", []) or []],
                 getattr(m, "artifact", None),
                 (m.response_metadata or {}).get("cited_ids") if isinstance(m, AIMessage) else None)
                for m in messages
            ]

        self.assertEqual(shape(rebuilt.messages), shape(session.messages))
        self.assertEqual([i["id"] for i in rebuilt.evidence.items], [1, 2])
        self.assertEqual(rebuilt.turn_variants, session.turn_variants)
        self.assertEqual(rebuilt.turn_index, 2)

    def test_failed_turn_cannot_be_history(self):
        with self.assertRaises(ValueError):
            first_call.rebuild_session([{"query": "x", "status": "cancelled"}])

    def test_history_records_need_all_previous_turns(self):
        def result(turn):
            return {"item": {"id": f"H-1-T{turn}", "conversation_id": "H-1", "turn": turn},
                    "record": {"query": f"q{turn}"}}

        target = {"id": "H-1-T3", "conversation_id": "H-1", "turn": 3}
        self.assertEqual(first_call.history_records(target, [result(2), result(1)]),
                         [{"query": "q1"}, {"query": "q2"}])
        self.assertIsNone(first_call.history_records(target, [result(1)]))
        self.assertEqual(first_call.history_records({"id": "A", "turn": 1}, []), [])


if __name__ == "__main__":
    unittest.main()
