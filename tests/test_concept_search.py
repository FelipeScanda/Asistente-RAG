"""Pruebas de la búsqueda de conceptos (sin Ollama: embedder falso)."""

import json
import tempfile
import unittest
from pathlib import Path

from concept_search import ConceptIndex, exact_key, loose_keys
from config import CONCEPT_GLOSSARY_PATH


def term(term_id, name, definition, source="SO", definition_type="definition", **extra):
    return {"id": term_id, "source": source, "name": name, "definition": definition,
            "definition_type": definition_type, "synonyms": [], **extra}


GLOSSARY = {"terms": [
    term("SO:0001583", "missense_variant", "A variant that changes one amino acid.",
         synonyms=["missense"]),
    term("SO:0001587", "stop_gained", "A variant that introduces a premature stop codon.",
         synonyms=["nonsense"], parents=[{"id": "SO:0001060", "name": "sequence_variant"}]),
    term("SO:0001023", "allele", "One of a set of coexisting sequence variants of a gene."),
    term("NHGRI:Allele", "Allele", "An allele is one of two or more versions of a DNA sequence.",
         source="NHGRI", name_es="Alelo", definition_es="Un alelo es una versión de una secuencia.",
         synonyms_es=[]),
    term("NHGRI:Exon", "Exon", "An exon is a region of the genome.", source="NHGRI",
         name_es="Exón", definition_es="Un exón es una región del genoma.", synonyms_es=[]),
    term("NHGRI:Genetics", "Genetics", "Genetics is the study of heredity.", source="NHGRI",
         name_es="Genética", definition_es="La genética estudia la herencia.", synonyms_es=[]),
    term("NHGRI:Single-Nucleotide-Polymorphisms-SNPs", "Single Nucleotide Polymorphisms",
         "A SNP is a variant at a single base.", source="NHGRI", synonyms=["SNPs"]),
    term("ClinVar:somatic_oncogenicity:Benign", "Benign", "As recommended by ClinGen.",
         source="ClinVar", definition_type="delegated"),
    term("ClinVar:germline:Benign", "Benign", "As recommended by ACMG/AMP.",
         source="ClinVar", definition_type="delegated"),
    term("ClinVar:germline:drug-response", "drug response", "A variant that affects a drug response.",
         source="ClinVar", definition_type="usage"),
]}

# Embedder falso: cada dimensión cuenta una palabra clave. Así la similitud
# es predecible: textos con las mismas palabras clave son "parecidos".
KEYWORDS = ["amino", "stop", "versions", "drug", "region"]


class FakeEmbedder:
    def __init__(self, fail=False):
        self.fail = fail
        self.document_calls = 0
        self.queries = []
        self.documents = []

    @staticmethod
    def vector(text):
        text = text.lower()
        return [float(text.count(keyword)) for keyword in KEYWORDS]

    def embed_documents(self, texts):
        if self.fail:
            raise ConnectionError("Ollama no responde")
        self.document_calls += 1
        self.documents.extend(texts)
        return [self.vector(text) for text in texts]

    def embed_query(self, text):
        if self.fail:
            raise ConnectionError("Ollama no responde")
        self.queries.append(text)
        return self.vector(text)


def ids(result):
    return [match.term["id"] for match in result.matches]


class NormalizationTest(unittest.TestCase):
    def test_exact_key_ignores_case_accents_and_separators(self):
        self.assertEqual(exact_key("Exón"), "exon")
        self.assertEqual(exact_key("3 prime-UTR_variant"), "3_prime_utr_variant")

    def test_loose_keys_singularize(self):
        self.assertIn("alelo", loose_keys("alelos"))
        self.assertIn("exon", loose_keys("exones"))
        self.assertEqual(loose_keys("genes"), {"genes", "gene", "gen"})
        self.assertIn("nonsensemutation", loose_keys("non-sense mutations"))


class LexicalSearchTest(unittest.TestCase):
    def setUp(self):
        self.index = ConceptIndex(GLOSSARY)

    def test_exact_name_synonym_spanish_and_id(self):
        for query, expected in [
            ("missense", "SO:0001583"), ("Missense_Variant", "SO:0001583"),
            ("ALELO", "NHGRI:Allele"), ("exon", "NHGRI:Exon"), ("Exón", "NHGRI:Exon"),
            ("SO:0001587", "SO:0001587"),
        ]:
            with self.subTest(query=query):
                result = self.index.search(query)
                self.assertEqual((result.status, result.method), ("found", "exact"))
                self.assertIn(expected, ids(result))

    def test_same_concept_in_two_sources_is_returned_together(self):
        self.assertEqual(ids(self.index.search("allele")), ["SO:0001023", "NHGRI:Allele"])

    def test_definitions_rank_before_delegated_terms(self):
        result = self.index.search("benign")
        self.assertEqual(ids(result), ["ClinVar:somatic_oncogenicity:Benign", "ClinVar:germline:Benign"])

    def test_approximate_plurals_separators_and_filler(self):
        for query, expected in [
            ("alelos", "NHGRI:Allele"), ("exones", "NHGRI:Exon"), ("drug-responses", "ClinVar:germline:drug-response"),
            ("el alelo", "NHGRI:Allele"), ("non sense", "SO:0001587"),
        ]:
            with self.subTest(query=query):
                result = self.index.search(query)
                self.assertEqual((result.status, result.method), ("found", "approximate"))
                self.assertIn(expected, ids(result))

    def test_variant_words_dropped_only_for_variant_terms(self):
        self.assertEqual(ids(self.index.search("variante missense")), ["SO:0001583"])
        self.assertEqual(ids(self.index.search("mutación nonsense")), ["SO:0001587"])
        # "genéticas" sola llevaría a Genetics, que no es una variante.
        result = self.index.search("variantes geneticas", use_vectors=False)
        self.assertEqual(result.status, "not_found")

    def test_fuzzy_typo(self):
        result = self.index.search("misense")
        self.assertEqual((result.status, result.method, ids(result)), ("found", "fuzzy", ["SO:0001583"]))
        self.assertGreater(result.matches[0].score, 0.9)

    def test_fuzzy_requires_same_number_of_words(self):
        # "non-sex chromosome" no es "sex chromosome" (una palabra de más).
        # "re missense variant" se parece en un 94 % a "missense variant".
        self.assertEqual(self.index.search("re missense variant", use_vectors=False).status, "not_found")

    def test_short_terms_are_not_fuzzy(self):
        self.assertEqual(self.index.search("exom", use_vectors=False).status, "not_found")

    def test_empty_query(self):
        self.assertEqual(self.index.search("  ¿? ").status, "not_found")


class VectorSearchTest(unittest.TestCase):
    def index(self, embedder=None, **kwargs):
        options = {"threshold": 0.8, "margin": 0.05, **kwargs}
        return ConceptIndex(GLOSSARY, embedder=embedder or FakeEmbedder(), **options)

    def test_threshold_comes_from_calibrated_model(self):
        index = ConceptIndex(GLOSSARY, embedder=FakeEmbedder(), model_name="bge-m3:latest",
                             threshold=None, margin=None)
        self.assertEqual((index.threshold, index.margin), (0.61, 0.03))
        explicit = ConceptIndex(GLOSSARY, model_name="bge-m3", threshold=0.9, margin=None)
        self.assertEqual((explicit.threshold, explicit.margin), (0.9, 0.03))

    def test_uncalibrated_model_skips_vectors(self):
        embedder = FakeEmbedder()
        index = ConceptIndex(GLOSSARY, embedder=embedder, model_name="otro-modelo",
                             threshold=None, margin=None)
        result = index.search("amino")
        self.assertEqual(result.status, "not_found")
        self.assertIn("umbral", result.error)
        self.assertEqual((embedder.document_calls, embedder.queries), (0, []))

    def test_found_above_threshold(self):
        result = self.index().search("cambio de amino ácido")
        self.assertEqual((result.status, result.method, ids(result)), ("found", "vector", ["SO:0001583"]))
        self.assertAlmostEqual(result.matches[0].score, 1.0, places=5)

    def test_ambiguous_when_two_concepts_are_close(self):
        # amino + stop: similitud 0,71 con missense y con stop_gained.
        result = self.index(threshold=0.6).search("amino y stop")
        self.assertEqual(result.status, "ambiguous")
        self.assertEqual(set(ids(result)), {"SO:0001583", "SO:0001587"})

    def test_not_found_below_threshold_keeps_nearest(self):
        result = self.index().search("colesterol")
        self.assertEqual((result.status, result.matches), ("not_found", []))
        self.assertEqual(result.method, "vector")

    def test_same_name_in_two_sources_is_not_ambiguous(self):
        # "versions" solo aparece en NHGRI:Allele; SO:0001023 no la tiene,
        # pero si ambos coincidieran no contaría como duda (mismo nombre).
        result = self.index().search("two versions")
        self.assertEqual(result.status, "found")
        self.assertEqual(ids(result), ["NHGRI:Allele"])

    def test_spanish_definition_is_embedded(self):
        embedder = FakeEmbedder()
        self.index(embedder).search("una región")
        self.assertTrue(any(text.startswith("Exón: ") for text in embedder.documents))

    def test_nomic_prefixes(self):
        embedder = FakeEmbedder()
        self.index(embedder, model_name="nomic-embed-text:latest").search("amino")
        self.assertTrue(all(text.startswith("search_document: ") for text in embedder.documents))
        self.assertEqual(embedder.queries, ["search_query: amino"])

    def test_vectors_are_cached_on_disk(self):
        with tempfile.TemporaryDirectory() as directory:
            first = FakeEmbedder()
            self.index(first, vectors_dir=directory, model_name="m").search("amino")
            second = FakeEmbedder()
            result = self.index(second, vectors_dir=directory, model_name="m").search("amino")
            self.assertEqual((first.document_calls > 0, second.document_calls), (True, 0))
            self.assertEqual(ids(result), ["SO:0001583"])
            self.assertEqual(len(list(Path(directory).glob("m-*.npz"))), 1)

    def test_cache_key_changes_with_model(self):
        with tempfile.TemporaryDirectory() as directory:
            self.index(vectors_dir=directory, model_name="a").search("amino")
            embedder = FakeEmbedder()
            self.index(embedder, vectors_dir=directory, model_name="b").search("amino")
            self.assertGreater(embedder.document_calls, 0)

    def test_ollama_failure_falls_back_without_exception(self):
        result = self.index(FakeEmbedder(fail=True)).search("cambio de amino ácido")
        self.assertEqual(result.status, "not_found")
        self.assertIn("Ollama no responde", result.error)
        # Los pasos léxicos siguen funcionando.
        self.assertEqual(self.index(FakeEmbedder(fail=True)).search("alelo").status, "found")

    def test_lexical_match_skips_embeddings(self):
        embedder = FakeEmbedder()
        self.index(embedder).search("missense")
        self.assertEqual((embedder.document_calls, embedder.queries), (0, []))

    def test_as_dict(self):
        data = self.index().search("amino").as_dict()
        self.assertEqual(data["matches"][0]["id"], "SO:0001583")
        self.assertEqual(data["status"], "found")


@unittest.skipUnless(Path(CONCEPT_GLOSSARY_PATH).exists(), "glosario de conceptos no generado")
class VersionedGlossarySearchTest(unittest.TestCase):
    """Casos conocidos con el glosario real (solo pasos léxicos)."""

    @classmethod
    def setUpClass(cls):
        cls.index = ConceptIndex(json.loads(Path(CONCEPT_GLOSSARY_PATH).read_text(encoding="utf-8")))

    def test_known_cases(self):
        # J-007: "nonsense mutation" no encontraba stop_gained en la búsqueda de SO.
        for query, expected in [
            ("nonsense mutation", "NHGRI:Nonsense-Mutation"),
            ("non-sense mutation", "NHGRI:Nonsense-Mutation"),
            ("mutación sin sentido", "NHGRI:Nonsense-Mutation"),
            ("alelo", "NHGRI:Allele"), ("allele", "SO:0001023"),
            ("exones", "NHGRI:Exon"), ("farmacogenómica", "NHGRI:Pharmacogenomics"),
            ("drug response", "ClinVar:germline:drug-response"),
        ]:
            with self.subTest(query=query):
                result = self.index.search(query, use_vectors=False)
                self.assertEqual(result.status, "found")
                self.assertIn(expected, ids(result))


if __name__ == "__main__":
    unittest.main()
