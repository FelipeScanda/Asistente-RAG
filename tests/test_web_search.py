"""Pruebas del procesamiento de resúmenes de PubMed (sin red)."""

import unittest

from web_search import OMITTED, compact_abstract, parse_articles, section_category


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


if __name__ == "__main__":
    unittest.main()
