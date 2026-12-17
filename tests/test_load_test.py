"""Pruebas de la prueba de carga (``scripts/load_test.py``) con el LLM simulado."""

import argparse
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from langchain_core.messages import AIMessage

import api
import rag
from scripts import load_test
from test_api_client import SlowFakeLLM


def answer(text):
    return AIMessage(content=text, response_metadata={"eval_count": 20, "eval_duration": 500_000_000})


class HelperTests(unittest.TestCase):

    def test_parse_levels(self):
        self.assertEqual(load_test.parse_levels("1, 2,4"), [1, 2, 4])
        for bad in ("", "0", "1,-2"):
            with self.assertRaises(argparse.ArgumentTypeError):
                load_test.parse_levels(bad)

    def test_load_questions(self):
        questions = load_test.load_questions("A-001,C-001")
        self.assertEqual([qid for qid, _ in questions], ["A-001", "C-001"])
        with self.assertRaisesRegex(ValueError, "No existen"):
            load_test.load_questions("Z-999")
        with open("evaluation/queries.jsonl", encoding="utf-8") as handle:
            multi_turn = next(
                json.loads(line)["id"] for line in handle if json.loads(line).get("turn", 1) > 1
            )
        with self.assertRaisesRegex(ValueError, "varios turnos"):
            load_test.load_questions(multi_turn)

    def test_summary_and_stability(self):
        rows = [
            {"users": 1, "status": "ok", "question_id": "A", "answer": "x", "client_first_text_s": 1.0,
             "client_total_s": 3.0, "queue_s": 0.0, "output_tokens": 30, "output_tokens_per_s": 15.0},
            {"users": 2, "status": "ok", "question_id": "A", "answer": "y", "client_first_text_s": 1.0,
             "client_total_s": 3.0, "queue_s": 0.0, "output_tokens": 30, "output_tokens_per_s": 15.0},
            {"users": 2, "status": "ok", "question_id": "B", "answer": "z", "client_first_text_s": 4.0,
             "client_total_s": 6.0, "queue_s": 3.0, "output_tokens": 30, "output_tokens_per_s": 15.0},
        ]
        summary = load_test.summarize(rows, {1: [3.0], 2: [6.0]}, {1: None, 2: 1234})
        self.assertEqual(summary[1]["queue_s_max"], 3.0)
        self.assertEqual(summary[1]["tokens_per_s_total"], 10.0)
        self.assertEqual(summary[1]["gpu_memory_mib_peak"], 1234)
        self.assertEqual(load_test.answer_stability(rows), {"A": 2, "B": 1})


class LoadTestRunTests(unittest.TestCase):
    """Prueba completa contra la API real (uvicorn) con un LLM simulado lento."""

    def test_queue_is_measured(self):
        responses = [answer("Respuesta corta de prueba sin herramientas.")] * 3
        fake = SlowFakeLLM(*responses, chunk_size=8)
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(load_test, "OUTPUT_ROOT", Path(directory)), \
                mock.patch.object(rag, "TURN_LOG_PATH", rag.TURN_LOG_PATH), \
                mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake), \
                mock.patch.object(rag, "logger"), mock.patch.object(api, "logger"):
            summary = load_test.run_load_test(
                "prueba", load_test.load_questions("A-001,C-001"), levels=[1, 2], rounds=1,
                concurrent=1, warmup=False, out=out,
            )
            run_dir = Path(directory) / "prueba"
            rows = [json.loads(line) for line in (run_dir / "requests.jsonl").read_text().splitlines()]
            run_info = json.loads((run_dir / "run.json").read_text())
            turns = (run_dir / "turns.jsonl").read_text().splitlines()

            with self.assertRaises(FileExistsError):   # no pisa una prueba anterior
                load_test.run_load_test("prueba", [], [1], 1, 1, warmup=False, out=io.StringIO())

        self.assertEqual([level["users"] for level in summary], [1, 2])
        self.assertEqual([row["status"] for row in rows], ["ok", "ok", "ok"])
        self.assertEqual(len(turns), 3)
        self.assertEqual(run_info["api_max_concurrent"], 1)
        # Con una pregunta a la vez, en el nivel 2 alguien esperó en la cola.
        self.assertGreater(summary[1]["queue_s_max"], 0)
        self.assertTrue(any(row.get("queued_position") == 1 for row in rows if row["users"] == 2))
        self.assertEqual(rows[0]["output_tokens_per_s"], 40.0)
        self.assertIn("Cada pregunta dio el mismo texto", out.getvalue())


if __name__ == "__main__":
    unittest.main()
