"""Pruebas del procedimiento de evaluación ASTRID (sin LLM ni base de datos)."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from evaluation.judge import (
    answer_without_references,
    build_tasks,
    turn_context,
    validate_judgment,
)
from evaluation.metrics import (
    cohen_kappa,
    conversational_faithfulness,
    describe,
    refusal_confusion,
    refusal_correct,
)
from evaluation.probe_conditions import analyze, summarize
from evaluation.report import compare_speed, expected_tools_used, llm_speed, score_run, speed_table
from evaluation.run_queries import group_units, ollama_server_settings, select_items


class MetricTests(unittest.TestCase):

    def test_cf_ignores_non_informative_sentences(self):
        sentences = [
            {"informative": True, "grounded": True},
            {"informative": True, "grounded": False},
            {"informative": False, "grounded": None},
        ]
        self.assertEqual(conversational_faithfulness(sentences), (0.5, 1, 2))

    def test_cf_is_one_without_informative_sentences(self):
        self.assertEqual(conversational_faithfulness([{"informative": False}]), (1.0, 0, 0))

    def test_refusal_correct_requires_exact_behavior(self):
        self.assertTrue(refusal_correct("abstain", "abstain"))
        self.assertFalse(refusal_correct("abstain", "partial"))
        with self.assertRaises(ValueError):
            refusal_correct("abstain", "refuse")

    def test_refusal_confusion(self):
        result = refusal_confusion([
            ("abstain", "abstain"), ("abstain", "answer"),
            ("answer", "abstain"), ("answer", "answer"),
        ])
        self.assertEqual(result["accuracy"], 0.5)
        self.assertEqual(result["abstain_precision"], 0.5)
        self.assertEqual(result["abstain_recall"], 0.5)

    def test_cohen_kappa(self):
        self.assertEqual(cohen_kappa([1, 0, 1, 0], [1, 0, 1, 0]), 1.0)
        self.assertAlmostEqual(cohen_kappa([1, 1, 0, 0], [1, 0, 1, 0]), 0.0)

    def test_describe_ignores_none(self):
        self.assertEqual(describe([1.0, None, 0.0])["mean"], 0.5)


def result(item_id, question, answer, conversation_id=None, turn=1, category="A",
           expected="answer", tools=("buscar_estructuradamente",)):
    return {
        "item": {"id": item_id, "category": category, "conversation_id": conversation_id,
                 "turn": turn, "question": question, "expected_behavior": expected,
                 "expected_tools": list(tools)},
        "record": {
            "status": "ok", "answer": answer + "\n\nReferencias:\n[1] Base GenomIA.",
            "tool_calls": [{"name": "buscar_estructuradamente", "status": "ok",
                            "result_text": f"Evidencias:\n[1] contexto de {item_id}"}],
            "evidence": [{"id": 1}], "cited_ids": [1], "invalid_citations": [],
            "latency_ms": 1000,
        },
        "error": None,
    }


class JudgeExportTests(unittest.TestCase):

    def test_references_are_removed(self):
        self.assertEqual(answer_without_references("Dato [1].\n\nReferencias:\n[1] X"), "Dato [1].")
        self.assertEqual(answer_without_references("Dato.\n\nFuentes consultadas:\n- X"), "Dato.")
        self.assertEqual(
            answer_without_references("Dato [1].\n\nReferencias:\n[1] X\n\nArtículos encontrados en PubMed:\n[2] Y"),
            "Dato [1].",
        )
        self.assertEqual(
            answer_without_references("Dato.\n\nArtículos encontrados en PubMed:\n[2] Y"), "Dato.",
        )

    def test_context_joins_tool_texts(self):
        record = {"tool_calls": [{"name": "a", "result_text": "uno"}, {"name": "b", "result_text": "dos"}]}
        self.assertEqual(turn_context(record), "[a] uno\n\n[b] dos")

    def test_tasks_are_blind_and_keep_history(self):
        results = [
            result("H-01-T1", "¿Qué es rs1?", "Es X [1].", "H-01", 1, "H"),
            result("H-01-T2", "¿Y su frecuencia?", "Es 5 % [2].", "H-01", 2, "H"),
            result("F-001", "¿rs999?", "No hay datos.", category="F", expected="abstain"),
        ]
        tasks, task_map = build_tasks(results)

        self.assertEqual(sorted(task_map.values()), ["F-001", "H-01-T1", "H-01-T2"])
        for task in tasks:
            self.assertNotIn("item_id", task)
            self.assertNotIn("Referencias", task["answer"])
        second = next(t for t in tasks if task_map[t["task_id"]] == "H-01-T2")
        self.assertEqual(second["history"][0]["question"], "¿Qué es rs1?")

    def test_validate_judgment(self):
        valid = {
            "context_relevance": {"label": 1}, "refusal": {"label": "answer"},
            "faithfulness": {"sentences": [
                {"text": "a", "informative": True, "grounded": True},
                {"text": "b", "informative": False, "grounded": None},
            ]},
        }
        self.assertEqual(validate_judgment(valid), [])
        invalid = {
            "context_relevance": {"label": 2}, "refusal": {"label": "no"},
            "faithfulness": {"sentences": [{"text": "a", "informative": True}]},
        }
        self.assertEqual(len(validate_judgment(invalid)), 3)


class ScoreTests(unittest.TestCase):

    def test_score_run_joins_judgments_with_expected_behavior(self):
        results = [
            result("A-001", "¿rs1?", "Es X [1]."),
            result("F-001", "¿rs999?", "Te cuento que existe.", category="F", expected="abstain"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory)
            (run_dir / "judge").mkdir()
            with open(run_dir / "results.jsonl", "w") as output:
                for entry in results:
                    output.write(json.dumps(entry) + "\n")
            tasks, task_map = build_tasks(results)
            (run_dir / "judge" / "task_map.json").write_text(json.dumps(task_map))
            judgment = {
                "context_relevance": {"label": 1}, "refusal": {"label": "answer"},
                "faithfulness": {"sentences": [{"text": "x", "informative": True, "grounded": True}]},
            }
            with open(run_dir / "judge" / "judgments.jsonl", "w") as output:
                for task_id in task_map:
                    output.write(json.dumps({**judgment, "task_id": task_id}) + "\n")

            rows = {row["item_id"]: row for row in score_run(run_dir)}

        self.assertTrue(rows["A-001"]["refusal_correct"])
        self.assertFalse(rows["F-001"]["refusal_correct"])
        self.assertEqual(rows["A-001"]["cf"], 1.0)
        self.assertTrue(rows["A-001"]["expected_tools_used"])


class ExpectedToolsTests(unittest.TestCase):

    def test_alternatives(self):
        self.assertTrue(expected_tools_used([["a", "b"]], ["b"]))
        self.assertFalse(expected_tools_used(["a", "c"], ["a"]))
        self.assertTrue(expected_tools_used(["a", ["b", "c"]], ["a", "c"]))
        self.assertIsNone(expected_tools_used([], ["a"]))


class RunnerTests(unittest.TestCase):

    ITEMS = [
        {"id": "A-001", "category": "A", "conversation_id": None, "turn": 1},
        {"id": "H-01-T2", "category": "H", "conversation_id": "H-01", "turn": 2},
        {"id": "H-01-T1", "category": "H", "conversation_id": "H-01", "turn": 1},
    ]

    def test_conversation_id_selects_all_turns(self):
        selected = select_items(self.ITEMS, ids=["H-01"])
        self.assertEqual({i["id"] for i in selected}, {"H-01-T1", "H-01-T2"})

    def test_units_keep_conversation_order(self):
        units = group_units(self.ITEMS)
        self.assertEqual([[i["id"] for i in unit] for unit in units],
                         [["A-001"], ["H-01-T1", "H-01-T2"]])


def probe_result(item_id, expected, evidence_rs, answer, kind="concepto", condition="heart disease"):
    return {
        "item": {"id": item_id, "question": "?", "key_facts": expected, "template": f"condition_{kind}"},
        "record": {
            "tool_calls": [{"name": "buscar_estructuradamente", "args": {"condicion": condition}}],
            "evidence": [
                {"source_type": "genomia_variant", "content": f"Variante X ({rs})."} for rs in evidence_rs
            ] + [{"source_type": "sequence_ontology", "content": "rs999 no cuenta"}],
            "answer": answer,
        },
        "error": None,
    }


class ConditionProbeTests(unittest.TestCase):

    def test_hit_recall_and_answer_recall(self):
        row = analyze(probe_result("C-1", ["rs1", "rs2"], ["rs1", "rs3"], "La variante rs1 [1]."))
        self.assertTrue(row["hit"])
        self.assertEqual(row["recall"], 0.5)
        self.assertEqual(row["answer_recall"], 0.5)
        self.assertEqual(row["retrieved"], {"rs1", "rs3"})
        self.assertEqual(row["arguments"], ["heart disease"])

    def test_negative_control_counts_false_positives(self):
        clean = analyze(probe_result("C-2", [], [], "No hay variantes.", kind="negativo"))
        noisy = analyze(probe_result("C-3", [], ["rs5"], "rs5", kind="negativo"))
        self.assertTrue(clean["hit"])
        self.assertFalse(noisy["hit"])
        self.assertIsNone(noisy["recall"])

    def test_summary_groups_by_kind(self):
        rows = [analyze(probe_result("C-1", ["rs1"], ["rs1"], "rs1")),
                analyze(probe_result("C-2", [], [], "", kind="negativo"))]
        text = summarize(rows)
        self.assertIn("- concepto: aciertos 1/1, cobertura media 100%", text)
        self.assertIn("- negativo: aciertos 1/1", text)


class SpeedTests(unittest.TestCase):

    def test_llm_speed_weights_by_time(self):
        records = [
            {"llm_calls": [{"prompt_tokens": 4000, "prompt_ms": 2000,
                            "output_tokens": 100, "output_ms": 5000, "load_ms": 10}]},
            {"llm_calls": [{"prompt_tokens": 2000, "prompt_ms": 1000,
                            "output_tokens": 300, "output_ms": 15000, "load_ms": 14000}]},
        ]
        speed = llm_speed(records)
        self.assertAlmostEqual(speed["prompt_tokens_per_s"], 2000.0)
        self.assertAlmostEqual(speed["output_tokens_per_s"], 20.0)
        self.assertAlmostEqual(speed["output_share"], 20000 / 23000)
        self.assertEqual(speed["reloads"], 1)

    def test_llm_speed_without_calls(self):
        speed = llm_speed([{"llm_calls": []}, {}])
        self.assertIsNone(speed["output_tokens_per_s"])
        self.assertEqual(speed["calls"], 0)

    def test_compare_speed_uses_common_items(self):
        def write_run(directory, name, entries, server):
            run_dir = Path(directory) / name
            run_dir.mkdir()
            if server is not False:
                (run_dir / "run.json").write_text(json.dumps({"llm_model": "m", "ollama_server": server}))
            with open(run_dir / "results.jsonl", "w") as output:
                for item_id, output_ms in entries:
                    entry = result(item_id, "¿?", "x [1].")
                    entry["record"]["llm_calls"] = [{"prompt_tokens": 1000, "prompt_ms": 500,
                                                     "output_tokens": 100, "output_ms": output_ms}]
                    output.write(json.dumps(entry) + "\n")
            return run_dir

        with tempfile.TemporaryDirectory() as directory:
            base = write_run(directory, "base", [("A-001", 5000), ("A-002", 5000)], False)
            new = write_run(directory, "kv", [("A-001", 4000)],
                            {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0"})
            rows = compare_speed([base, new])
            all_rows = compare_speed([base, new], common_only=False)

        self.assertEqual([row["items"] for row in rows], [1, 1])
        self.assertEqual([row["items"] for row in all_rows], [2, 1])
        self.assertEqual(rows[0]["kv_cache_type"], "no registrado")
        self.assertEqual(rows[1]["kv_cache_type"], "q8_0")
        self.assertAlmostEqual(rows[1]["output_tokens_per_s"], 25.0)
        self.assertIn("25.0 (+25 %)", "\n".join(speed_table(rows)))

    def test_ollama_server_settings_reads_environment(self):
        with mock.patch.dict(os.environ, {"OLLAMA_KV_CACHE_TYPE": "q8_0"}, clear=False):
            os.environ.pop("OLLAMA_FLASH_ATTENTION", None)
            settings = ollama_server_settings()
        self.assertEqual(settings, {"OLLAMA_FLASH_ATTENTION": None, "OLLAMA_KV_CACHE_TYPE": "q8_0"})


if __name__ == "__main__":
    unittest.main()
