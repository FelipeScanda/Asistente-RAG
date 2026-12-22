"""Pruebas del procesamiento de resúmenes de PubMed (sin red)."""

import unittest
from unittest import mock

import requests

import web_search
from web_search import OMITTED, compact_abstract, parse_articles, search_pubmed, section_category


class SectionCategoryTests(unittest.TestCase):

    def test_uses_nlm_category_or_infers_from_label(self):
        self.assertEqual(section_category("RESULTS", "FINDINGS"), "RESULTS")
        self.assertEqual(section_category("UNASSIGNED", "CONCLUSIONS"), "CONCLUSIONS")
        self.assertEqual(section_category("", "MATERIALS AND METHODS"), "METHODS")
        self.assertEqual(section_category("", ""), "")


class CompactAbstractTests(unittest.TestCase):

    def test_short_abstract_is_unchanged(self):
        parts = [("OBJECTIVE", "OBJECTIVE", "Corto."), ("RESULTS", "RESULTS", "Bien.")]
        self.assertEqual(compact_abstract(parts, 200), "OBJECTIVE: Corto. RESULTS: Bien.")

    def test_structured_abstract_keeps_findings_and_drops_methods(self):
        parts = [
            ("OBJECTIVE", "OBJECTIVE", "o" * 100),
            ("METHODS", "METHODS", "m" * 300),
            ("RESULTS", "RESULTS", "r" * 100),
            ("CONCLUSIONS", "CONCLUSIONS", "c" * 100),
        ]
        text = compact_abstract(parts, 400)

        self.assertIn("CONCLUSIONS: " + "c" * 100, text)
        self.assertIn("RESULTS: " + "r" * 100, text)
        self.assertNotIn("METHODS", text)
        self.assertLess(text.index("OBJECTIVE"), text.index("RESULTS"))
        self.assertEqual(text.count(OMITTED), 1)

    def test_unstructured_abstract_keeps_start_and_end(self):
        text = compact_abstract([("", "", "inicio " + "x" * 3000 + " final")], 300)
        self.assertTrue(text.startswith("inicio"))
        self.assertTrue(text.endswith("final"))
        self.assertIn(OMITTED, text)
        self.assertLessEqual(len(text), 300)


class ParseArticlesTests(unittest.TestCase):

    XML = b"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID>
      <Article><ArticleTitle>Un estudio.</ArticleTitle><Journal><Title>J</Title></Journal>
      <Abstract>
        <AbstractText Label="METHODS" NlmCategory="UNASSIGNED">""" + b"m" * 2000 + b"""</AbstractText>
        <AbstractText Label="CONCLUSIONS" NlmCategory="UNASSIGNED">No hubo efecto.</AbstractText>
      </Abstract>
      <ArticleDate><Year>2024</Year><Month>01</Month></ArticleDate>
      </Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"""

    def test_conclusion_survives_truncation_and_date_is_read(self):
        source = parse_articles(self.XML, ["1"])[0]
        self.assertIn("CONCLUSIONS: No hubo efecto.", source["abstract"])
        self.assertEqual(source["publication_date"], "2024 01")


def reply(status=200, ids=None, content=b""):
    """Respuesta HTTP falsa de NCBI."""

    response = requests.Response()
    response.status_code = status
    response._content = content
    if ids is not None:
        response.json = lambda: {"esearchresult": {"idlist": ids}}
    return response


class RetryTests(unittest.TestCase):
    """Reintento ante fallos pasajeros (E-003 de pv2-revision-v100s-2026-12-22)."""

    def search(self, *responses, clock=None):
        self.sleeps = []
        with mock.patch.object(web_search.requests, "get", side_effect=list(responses)) as get, \
                mock.patch.object(web_search.time, "sleep", side_effect=self.sleeps.append), \
                mock.patch.object(web_search.time, "monotonic", side_effect=clock or (lambda: 0)), \
                self.assertLogs("genomia.web_search", "WARNING") as logs:
            web_search.logger.warning("inicio")  # assertLogs exige al menos un aviso
            result = search_pubmed("BRCA2")
        self.calls, self.warnings = get.call_count, len(logs.records) - 1
        return result

    def test_transient_error_is_retried(self):
        result = self.search(reply(500), reply(ids=["1"]), reply(content=ParseArticlesTests.XML))
        self.assertEqual([source["id"] for source in result["sources"]], ["1"])
        self.assertNotIn("error", result)
        self.assertEqual((self.calls, self.sleeps, self.warnings), (3, [1], 1))

    def test_network_error_and_rate_limit_are_retried(self):
        result = self.search(requests.ConnectionError("sin red"), reply(429), reply(ids=[]))
        self.assertEqual(result, {"query": "BRCA2", "sources": []})
        self.assertEqual(self.sleeps, [1, 2])

    def test_gives_up_after_three_attempts(self):
        result = self.search(reply(500), reply(503), reply(500))
        self.assertTrue(result["error"])
        self.assertTrue(result["external"])
        self.assertEqual(self.calls, 3)

    def test_bad_request_is_not_retried_nor_external(self):
        result = self.search(reply(400))
        self.assertFalse(result["external"])
        self.assertEqual((self.calls, self.sleeps), (1, []))

    def test_no_retry_after_the_time_budget(self):
        times = iter([0, web_search.RETRY_BUDGET])
        result = self.search(requests.Timeout("lento"), clock=lambda: next(times))
        self.assertTrue(result["external"])
        self.assertEqual(self.calls, 1)


if __name__ == "__main__":
    unittest.main()
