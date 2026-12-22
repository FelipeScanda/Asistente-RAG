"""Fallas externas: preguntas no evaluables y su repetición (sin red ni LLM)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import psycopg

import rag
from evaluation import run_queries
from evaluation.judge import build_tasks
from evaluation.metrics import PUBMED_ERROR, external_failure, not_evaluable_items
from evaluation.report import aggregate, not_evaluable_section, score_run


def call(name="buscar_en_internet", status="ok", **extra):
    return {"name": name, "status": status, "result_text": f"texto de {name}", **extra}


FAILED = call(status="error", error=PUBMED_ERROR, external_failure="pubmed")


def result(item_id, *calls, conversation=None, turn=1, answer="Respuesta."):
    return {
        "item": {"id": item_id, "category": item_id[0], "conversation_id": conversation, "turn": turn,
                 "question": f"¿{item_id}?", "expected_behavior": "answer",
                 "expected_tools": ["buscar_en_internet"]},
        "record": {"status": "ok", "answer": answer, "tool_calls": list(calls), "evidence": [],
                   "cited_ids": [], "invalid_citations": [], "latency_ms": 1000},
        "error": None, "wall_seconds": 1.0,
    }


class RuleTests(unittest.TestCase):

    def test_external_failure_needs_no_later_success(self):
        self.assertEqual(external_failure({"tool_calls": [FAILED]}), "pubmed")
        self.assertIsNone(external_failure({"tool_calls": [FAILED, call()]}))
        # Otra herramienta que funciona no trae la literatura que faltó.
        self.assertEqual(
            external_failure({"tool_calls": [FAILED, call("buscar_estructuradamente")]}), "pubmed")
        self.assertIsNone(external_failure(None))

    def test_old_runs_are_recognized_by_the_message(self):
        self.assertEqual(
            external_failure({"tool_calls": [call(status="error", error=PUBMED_ERROR)]}), "pubmed")

    def test_invalid_arguments_still_count_against_the_assistant(self):
        invalid = call("buscar_estructuradamente", "error", error="Argumentos inválidos en …")
        self.assertEqual(not_evaluable_items([result("B-001", invalid)]), {})

    def test_later_turns_of_the_conversation_are_excluded(self):
        reasons = not_evaluable_items([
            result("H-01-T1", call(), conversation="H-01", turn=1),
            result("H-01-T2", FAILED, conversation="H-01", turn=2),
            result("H-01-T3", call(), conversation="H-01", turn=3),
            result("H-02-T1", call(), conversation="H-02", turn=1),
        ])
        self.assertEqual(list(reasons), ["H-01-T2", "H-01-T3"])
        self.assertIn("H-01-T2", reasons["H-01-T3"])


class ToolTests(unittest.TestCase):
    """Qué fallas marca el asistente como externas."""

    def run_tool(self, name="buscar_en_internet", args=None):
        with mock.patch.object(rag, "logger"):
            return rag.run_tool({"name": name, "args": args or {"consulta": "BRCA2"}, "id": "c1"})

    def test_pubmed(self):
        failure = {"sources": [], "error": "500 Server Error"}
        with mock.patch.object(rag, "search_pubmed", return_value={**failure, "external": True}):
            self.assertEqual(self.run_tool()["external_failure"], "pubmed")
        with mock.patch.object(rag, "search_pubmed", return_value={**failure, "external": False}):
            self.assertNotIn("external_failure", self.run_tool())

    def test_message_is_the_one_old_runs_have(self):
        with mock.patch.object(rag, "search_pubmed", return_value={"sources": [], "error": "x"}):
            self.assertEqual(self.run_tool()["error"], PUBMED_ERROR)

    def test_database_down_is_external_but_a_slow_query_is_not(self):
        for error, expected in (
            (psycopg.OperationalError("sin conexión"), "base_de_datos"),
            (psycopg.errors.QueryCanceled("statement_timeout"), None),
        ):
            with mock.patch.object(rag, "published_releases", side_effect=error):
                payload = self.run_tool("consultar_release", {})
            self.assertTrue(payload["error"])
            self.assertEqual(payload.get("external_failure"), expected)


class RunDirectory(unittest.TestCase):

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.run_dir = Path(directory.name) / "corrida"
        (self.run_dir / "judge").mkdir(parents=True)

    def write(self, results, metadata=None):
        (self.run_dir / "results.jsonl").write_text(
            "".join(json.dumps(entry) + "\n" for entry in results))
        (self.run_dir / "run.json").write_text(json.dumps(metadata or {}))

    def read(self, name):
        return [json.loads(line) for line in (self.run_dir / name).read_text().splitlines()]


class ScoreTests(RunDirectory):

    def test_excluded_from_metrics_but_shown(self):
        results = [result("A-001", call()), result("E-003", FAILED)]
        self.write(results)
        _, task_map = build_tasks(results)
        (self.run_dir / "judge" / "task_map.json").write_text(json.dumps(task_map))
        with open(self.run_dir / "judge" / "judgments.jsonl", "w") as output:
            for task_id, item_id in task_map.items():
                failed = item_id == "E-003"
                output.write(json.dumps({
                    "task_id": task_id,
                    "context_relevance": {"label": 0 if failed else 1},
                    "refusal": {"label": "abstain" if failed else "answer"},
                    "faithfulness": {"sentences": [
                        {"text": "dato", "informative": True, "grounded": not failed}]},
                }) + "\n")

        rows = score_run(self.run_dir)
        summary = aggregate(rows)

        self.assertEqual((summary["items"], summary["judged"], summary["not_evaluable"]), (2, 1, 1))
        self.assertEqual(summary["refusal"]["accuracy"], 1)
        self.assertEqual(summary["context_relevance"]["rate"], 1)
        # Un dato inventado durante la caída no se esconde: sale en el informe.
        section = "\n".join(not_evaluable_section(rows))
        self.assertIn("E-003", section)
        self.assertIn("Conducta: abstain", section)
        self.assertIn("«dato»", section)
        self.assertEqual(not_evaluable_section(rows[:1]), [])


class RepeatTests(RunDirectory):

    METADATA = {"queries_file": "q.jsonl", "prompt_version": "abc", "git": {"commit": "viejo"}}

    def repeat(self, current=None):
        asked = []

        def run_unit(unit):
            for item in unit:
                asked.append(item["id"])
                yield {**result(item["id"], call(), answer="Nueva."), "item": item}

        now = {**self.METADATA, "git": {"commit": "nuevo"}, **(current or {})}
        with mock.patch.object(run_queries, "run_metadata", return_value=now), \
                mock.patch.object(run_queries, "warm_up_concept_vectors"), \
                mock.patch.object(run_queries, "run_unit", side_effect=run_unit), \
                mock.patch("builtins.print"):
            run_queries.repeat_not_evaluable(self.run_dir)
        return asked

    def test_replaces_only_what_failed_and_keeps_the_original(self):
        self.write([result("A-001", call()), result("E-003", FAILED), result("F-001", call())],
                   self.METADATA)
        self.assertEqual(self.repeat(), ["E-003"])

        after = self.read("results.jsonl")
        self.assertEqual([entry["item"]["id"] for entry in after], ["A-001", "E-003", "F-001"])
        self.assertEqual([entry["record"]["answer"] for entry in after],
                         ["Respuesta.", "Nueva.", "Respuesta."])
        self.assertEqual(after[1]["repeat"]["reason"], "falla externa: pubmed")
        self.assertEqual(after[1]["repeat"]["git"], {"commit": "nuevo"})
        self.assertNotIn("repeat", after[0])
        self.assertEqual([entry["record"]["answer"] for entry in self.read("replaced.jsonl")],
                         ["Respuesta."])
        # Ya no queda nada por repetir.
        self.assertEqual(self.repeat(), [])

    def test_conversation_is_repeated_whole(self):
        self.write([result("H-01-T1", call(), conversation="H-01", turn=1),
                    result("H-01-T2", FAILED, conversation="H-01", turn=2),
                    result("A-001", call())], self.METADATA)
        self.assertEqual(self.repeat(), ["H-01-T1", "H-01-T2"])

    def test_refuses_another_configuration(self):
        self.write([result("E-003", FAILED)], self.METADATA)
        with self.assertRaisesRegex(SystemExit, "prompt_version"):
            self.repeat({"prompt_version": "otro"})
        self.assertFalse((self.run_dir / "replaced.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
