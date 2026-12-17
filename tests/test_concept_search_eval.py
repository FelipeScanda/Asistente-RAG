"""Pruebas de la medición de la búsqueda de conceptos (sin Ollama)."""

import unittest
from pathlib import Path

from concept_search import ConceptIndex, load_concept_glossary
from config import CONCEPT_GLOSSARY_PATH
from evaluation.concept_search_eval import (
    PAIRS_PATH,
    calibrate,
    check_pairs,
    load_pairs,
    metrics,
    outcome,
    so_variant_ids,
)


def term(term_id, name):
    return {"id": term_id, "source": "SO", "name": name, "definition": "x",
            "definition_type": "definition", "synonyms": []}


INDEX = ConceptIndex({"terms": [term("A", "alpha"), term("A2", "Alpha"), term("B", "beta"), term("C", "gamma")]})


def pair(pair_id, kind="es", accept=("A",), split="dev"):
    return {"id": pair_id, "split": split, "kind": kind, "text": "x",
            "term": None if kind == "negative" else accept[0],
            "accept": [] if kind == "negative" else list(accept)}


def vector(pair_id, *ranking):
    return {"id": pair_id, "stage": "vector", "ranking": [list(item) for item in ranking]}


class OutcomeTest(unittest.TestCase):
    def test_positive_outcomes(self):
        cases = [
            (vector("p", ("A", 0.9), ("B", 0.5)), "correct"),
            (vector("p", ("B", 0.9), ("A", 0.5)), "wrong"),
            (vector("p", ("A", 0.6)), "missed"),
            (vector("p", ("B", 0.9), ("A", 0.89)), "ambiguous_ok"),
            (vector("p", ("B", 0.9), ("C", 0.89)), "ambiguous_wrong"),
            ({"id": "p", "stage": "lexical", "status": "found", "ids": ["A"]}, "correct"),
        ]
        for row, expected in cases:
            with self.subTest(expected=expected, row=row):
                self.assertEqual(outcome(INDEX, row, pair("p"), 0.8, 0.05), expected)

    def test_same_name_is_not_ambiguous(self):
        # A y A2 se llaman igual: mismo concepto en dos fuentes.
        row = vector("p", ("A2", 0.9), ("A", 0.89))
        self.assertEqual(outcome(INDEX, row, pair("p"), 0.8, 0.05), "correct")

    def test_negative_outcomes(self):
        negative = pair("n", kind="negative")
        self.assertEqual(outcome(INDEX, vector("n", ("A", 0.6)), negative, 0.8, 0.05), "rejected")
        self.assertEqual(outcome(INDEX, vector("n", ("A", 0.9)), negative, 0.8, 0.05), "false_positive")
        self.assertEqual(outcome(INDEX, vector("n", ("A", 0.9), ("B", 0.88)), negative, 0.8, 0.05),
                         "false_ambiguous")

    def test_metrics(self):
        result = metrics(["correct", "correct", "wrong", "missed", "ambiguous_ok", "rejected", "false_positive"])
        self.assertEqual((result["positives"], result["negatives"], result["harmful"]), (5, 2, 2))
        self.assertEqual(result["accuracy"], 0.4)
        self.assertEqual(result["useful"], 0.6)
        self.assertEqual(result["found_precision"], 0.5)   # 2 / (2 + 1 + 1)


class CalibrationTest(unittest.TestCase):
    def test_prefers_most_useful_setting_with_enough_precision(self):
        pairs = [pair("p1"), pair("p2"), pair("n1", kind="negative"), pair("t1", split="test")]
        rows = [
            vector("p1", ("A", 0.85)),
            vector("p2", ("A", 0.75)),
            vector("n1", ("B", 0.70)),          # el negativo exige umbral sobre 0,70
            vector("t1", ("A", 0.99)),
        ]
        result = calibrate(INDEX, rows, pairs, min_precision=0.9)
        self.assertTrue(result["meets_precision"])
        # Umbral más alto que deja p2 dentro (0,75) y el negativo fuera (0,70).
        self.assertEqual(result["threshold"], 0.75)
        self.assertEqual(result["dev_vector"]["counts"], {"correct": 2, "rejected": 1})

    def test_ambiguous_negatives_count_as_failures(self):
        # Con margen grande todo saldría ambiguo; el negativo también.
        pairs = [pair("p1"), pair("n1", kind="negative")]
        rows = [vector("p1", ("B", 0.80), ("A", 0.75)), vector("n1", ("B", 0.79), ("C", 0.78))]
        result = calibrate(INDEX, rows, pairs, min_precision=0.9, min_rejection=0.9)
        self.assertTrue(result["meets_precision"])
        self.assertEqual(result["dev_vector"]["counts"].get("false_ambiguous", 0), 0)

    def test_lexical_errors_do_not_block_calibration(self):
        pairs = [pair("p1"), pair("p2")]
        rows = [{"id": "p1", "stage": "lexical", "status": "found", "ids": ["B"]},   # error léxico
                vector("p2", ("A", 0.8))]
        result = calibrate(INDEX, rows, pairs, min_precision=0.9)
        self.assertTrue(result["meets_precision"])


@unittest.skipUnless(Path(CONCEPT_GLOSSARY_PATH).exists(), "glosario de conceptos no generado")
class PairsFileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.glossary, _ = load_concept_glossary()
        cls.pairs = load_pairs(PAIRS_PATH)

    def test_pairs_file_matches_sampling(self):
        self.assertEqual(check_pairs(self.pairs, self.glossary, so_variant_ids()), [])

    def test_negatives_are_not_found_lexically(self):
        index = ConceptIndex(self.glossary)
        for item in self.pairs:
            if item["kind"] == "negative":
                with self.subTest(text=item["text"]):
                    self.assertIsNone(index.lexical(item["text"]))

    def test_check_detects_errors(self):
        broken = [dict(item) for item in self.pairs]
        broken[0] = {**broken[0], "split": "test" if broken[0]["split"] == "dev" else "dev"}
        broken.append(dict(broken[1]))
        errors = check_pairs(broken, self.glossary, so_variant_ids())
        self.assertTrue(any("split distinto" in error for error in errors))
        self.assertTrue(any("id repetido" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
