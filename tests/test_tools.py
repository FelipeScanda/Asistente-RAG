"""Pruebas de las herramientas y del bucle del agente.

Ejecutar desde la raíz del proyecto:
    python -m unittest discover -s tests -v

Las pruebas unitarias no necesitan servicios. Las de integración se omiten
automáticamente si Ollama o la base GenomIA no están disponibles.
"""

import json
import os
import tempfile
import unittest
from decimal import Decimal
from unittest import mock

import psycopg
import requests
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

import rag
from config import DATABASE_URL, OLLAMA_BASE_URL
from data_guard import is_test_database
from evidence import (
    EvidenceRegistry,
    asks_for_bibliography,
    strip_urls,
    finalize_answer,
    frequency_evidence,
    pubmed_evidence,
    variant_evidence,
)
from population_frequency import build_privacy_notice, search_population_frequencies
from search_variant import (
    build_variant_conditions,
    identifier_only,
    without_condition,
    normalize_explicit_filters,
    search_structured,
    validate_question,
)
from turn_log import append_turn, read_turns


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


def test_database():
    """True si la base es la de desarrollo (solo releases de prueba).

    Las pruebas de integración dependen de los datos de prueba y algunas
    escriben filas temporales: nunca deben correr contra la base oficial.
    """

    if not SERVICES_READY:
        return False
    with psycopg.connect(DATABASE_URL, connect_timeout=3) as conn:
        return is_test_database(conn)


TEST_DATABASE = test_database()


class FakeLLM:
    """Sustituto del LLM que devuelve respuestas predefinidas en orden.

    ``stream`` entrega cada respuesta en trozos de ``chunk_size`` caracteres
    (como Ollama, que a veces corta "[12]" en "[1" y "2]"); las llamadas a
    herramientas y los metadatos van en el último trozo. ``cancelled`` cuenta
    los streams cerrados antes de terminar (conexión liberada).
    """

    def __init__(self, *responses, chunk_size=7, check_responses=()):
        self.responses = list(responses)
        self.chunk_size = chunk_size
        self.cancelled = 0
        # La comprobación de herramientas (rag.check_missing_tools) usa
        # invoke con TOOL_CHECK_PROMPT (primer mensaje) o TOOL_RETRY_PROMPT
        # (último): responde
        # "OTRO" salvo que la prueba indique otras respuestas. Así no consume
        # las respuestas normales.
        self.check_responses = list(check_responses)
        self.checks = 0

    def invoke(self, messages):
        first = getattr(messages[0], "content", None) if messages else None
        last = getattr(messages[-1], "content", None) if messages else None
        if first == rag.TOOL_CHECK_PROMPT or last == rag.TOOL_RETRY_PROMPT:
            self.checks += 1
            if self.check_responses:
                return self.check_responses.pop(0)
            return AIMessage(content="OTRO")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def stream(self, messages):
        return self._chunks(self.responses.pop(0))

    def _chunks(self, response):
        if isinstance(response, Exception):
            raise response
        content = response.content
        size = self.chunk_size
        pieces = [content[i:i + size] for i in range(0, len(content), size)] or [""]
        try:
            for index, piece in enumerate(pieces):
                last = index == len(pieces) - 1
                yield AIMessageChunk(
                    content=piece,
                    tool_calls=response.tool_calls if last else [],
                    response_metadata=response.response_metadata if last else {},
                )
        except GeneratorExit:
            self.cancelled += 1
            raise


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

    def test_condition_rejects_identifiers_and_significance_terms(self):
        for value in ("rs1800462", "pathogenic", "Likely pathogenic", "NM_000690.4:c.1510G>A"):
            with self.assertRaises(ValueError, msg=value):
                normalize_explicit_filters(identifier="rs1", condition=value)
        filters = normalize_explicit_filters(condition="Type 2 diabetes mellitus")
        self.assertEqual(filters, {"condition": "Type 2 diabetes mellitus"})

    def test_identifier_only(self):
        self.assertEqual(
            identifier_only({"rs_id": "rs1", "clinical_significance": "pathogenic"}),
            {"rs_id": "rs1"},
        )
        self.assertIsNone(identifier_only({"rs_id": "rs1"}))
        self.assertIsNone(identifier_only({"gene": "LPL", "clinical_significance": "benign"}))

    def test_without_condition(self):
        self.assertEqual(
            without_condition({"gene": "HBB", "clinical_significance": "pathogenic",
                               "condition": "beta-thalassemia"}),
            {"gene": "HBB", "clinical_significance": "pathogenic"},
        )
        self.assertEqual(without_condition({"chromosome": "22", "condition": "x"}),
                         {"chromosome": "22"})
        # Sin gen ni cromosoma, quitar la condición traería variantes cualesquiera.
        self.assertIsNone(without_condition({"clinical_significance": "drug-response",
                                             "condition": "diabetes"}))
        self.assertIsNone(without_condition({"gene": "HBB"}))


class RelaxedSearchTests(unittest.TestCase):

    ROW = {
        "variant_id": "v1", "canonical_name": "X", "variant_type": "SNV", "status": "active",
        "dbsnp_identifiers": ["rs1"], "placements": [], "annotations": [], "total_matches": 1,
    }

    def test_variant_is_shown_without_extra_filters(self):
        calls = []

        def fake_search(question, k=5, explicit=None):
            calls.append(explicit)
            return explicit, ([] if len(calls) == 1 else [self.ROW])

        with mock.patch.object(rag, "search_structured", fake_search):
            payload = json.loads(rag.buscar_estructuradamente.invoke(
                {"identificador": "rs1", "significancia_clinica": "pathogenic"}
            ))

        self.assertEqual(calls[1], {"rs_id": "rs1"})
        self.assertEqual(len(payload["evidence"]), 1)
        self.assertIn("no cumple los filtros adicionales", payload["notes"][0])

    def test_gene_variants_are_shown_without_added_condition(self):
        calls = []

        def fake_search(question, k=5, explicit=None):
            calls.append(explicit)
            return explicit, ([] if len(calls) == 1 else [self.ROW])

        with mock.patch.object(rag, "search_structured", fake_search), \
                mock.patch.object(rag, "similar_conditions") as similar:
            payload = json.loads(rag.buscar_estructuradamente.invoke(
                {"gen": "HBB", "significancia_clinica": "pathogenic",
                 "condicion": "beta-thalassemia"}
            ))

        self.assertEqual(calls[1], {"gene": "HBB", "clinical_significance": "pathogenic"})
        self.assertEqual(len(payload["evidence"]), 1)
        self.assertIn("Ninguna variante cumple condition='beta-thalassemia'", payload["notes"][0])
        similar.assert_not_called()

    def test_condition_alone_is_not_relaxed(self):
        calls = []

        def fake_search(question, k=5, explicit=None):
            calls.append(explicit)
            return explicit, []

        with mock.patch.object(rag, "search_structured", fake_search), \
                mock.patch.object(rag, "similar_conditions", return_value=[]):
            payload = json.loads(rag.buscar_estructuradamente.invoke(
                {"significancia_clinica": "drug-response", "condicion": "diabetes"}
            ))

        self.assertEqual(len(calls), 1)
        self.assertEqual(payload["evidence"], [])
        self.assertIn("No hay variantes con la condición 'diabetes'", payload["notes"][0])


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


class EvidenceTests(unittest.TestCase):

    FREQUENCY_ROW = {
        "frequency_id": "f1", "variant_id": "v1", "canonical_name": "TESTVAR_ALPHA",
        "dbsnp_identifiers": ["rs900000001"], "population_code": "TST_MASKED",
        "population_name": "Synthetic Masked Cohort", "geographic_region": "Test Region",
        "is_masked_population": True, "source_name": "SyntheticGenomIA",
        "source_version": "1.0", "allele": "G", "allele_count": 7,
        "allele_number": 80, "allele_frequency": Decimal("0.0875"),
        "homozygote_count": 0, "heterozygote_count": 7, "sample_count": 40,
        "release_name": "synthetic-test-catalog", "release_version": "1.0",
    }

    def test_frequency_labels_alleles_and_individuals(self):
        evidence = frequency_evidence(self.FREQUENCY_ROW)

        self.assertIn("alelos totales analizados (allele_number): 80", evidence["content"])
        self.assertIn("individuos analizados (sample_count): 40", evidence["content"])
        self.assertIn("8.75 %", evidence["content"])
        self.assertIn("enmascarada", evidence["content"])
        self.assertIn("proporción de copias del alelo, no de personas", evidence["content"])
        self.assertIn("Personas portadoras del alelo (heterocigotos + homocigotos): 7 de 40 individuos (17.50 %)",
                      evidence["content"])
        self.assertIsNone(evidence["url"])

    def test_variant_evidence_handles_missing_values(self):
        evidence = variant_evidence({
            "variant_id": "v2", "canonical_name": None, "variant_type": "SNV",
            "status": None, "dbsnp_identifiers": [], "placements": [], "annotations": [],
        })
        self.assertIn("v2", evidence["content"])
        self.assertIn("no informado", evidence["content"])

    MULTIALLELIC_ROW = {
        "variant_id": "v3", "canonical_name": "GENX c.1G>A", "variant_type": "SNV",
        "status": "active", "dbsnp_identifiers": ["rs1"],
        "placements": [
            {"assembly": "GRCh38", "contig": "1", "start_pos": 10, "end_pos": 10,
             "reference_allele": "G", "alternate_allele": "T", "is_canonical": False},
            {"assembly": "GRCh38", "contig": "1", "start_pos": 10, "end_pos": 10,
             "reference_allele": "G", "alternate_allele": "A", "is_canonical": True},
        ],
        "annotations": [
            {"annotation_type": "functional_consequence", "allele": "T",
             "consequence": "missense_variant", "source_name": "dbSNP", "source_version": "b157"},
            {"annotation_type": "clinical_significance", "allele": "A",
             "clinical_significance": "benign", "source_name": "ClinVar", "source_version": "b157"},
            {"annotation_type": "functional_consequence", "allele": "A",
             "consequence": "stop_gained", "source_name": "dbSNP", "source_version": "b157"},
        ],
    }

    def test_multiallelic_variant_is_one_variant_grouped_by_allele(self):
        content = variant_evidence(self.MULTIALLELIC_ROW)["content"]
        self.assertIn("Es una sola variante (un registro) con 2 alelos alternativos", content)
        self.assertIn("alelos alternativos A (canónico), T.", content)
        self.assertEqual(content.count("Ubicación:"), 1)
        allele_a = content[content.index("Alelo A:"):content.index("Alelo T:")]
        allele_t = content[content.index("Alelo T:"):]
        self.assertIn("benign", allele_a)
        self.assertIn("stop_gained", allele_a)
        self.assertIn("missense_variant", allele_t)
        self.assertNotIn("benign", allele_t)
        self.assertIn("Sin anotación de significancia clínica para este alelo.", allele_t)

    def test_single_allele_variant_has_no_multiallelic_notice(self):
        row = {**self.MULTIALLELIC_ROW,
               "placements": self.MULTIALLELIC_ROW["placements"][1:],
               "annotations": self.MULTIALLELIC_ROW["annotations"][1:]}
        content = variant_evidence(row)["content"]
        self.assertNotIn("una sola variante", content)
        self.assertNotIn("Sin anotación de significancia", content)
        self.assertIn("alelo alternativo A (canónico).", content)

    def test_conditions_with_commas_are_quoted(self):
        row = {**self.MULTIALLELIC_ROW, "annotations": [
            {"annotation_type": "clinical_significance", "allele": "A",
             "clinical_significance": "risk-factor", "source_name": "ClinVar",
             "conditions": ["Pregnancy loss, recurrent, susceptibility to, 2", "Cerebral palsy"]},
        ]}
        content = variant_evidence(row)["content"]
        self.assertIn("condiciones «Pregnancy loss, recurrent, susceptibility to, 2», «Cerebral palsy»", content)

    def test_annotations_without_allele_are_kept(self):
        row = {**self.MULTIALLELIC_ROW, "annotations": [
            {"annotation_type": "functional_consequence", "consequence": "intron_variant",
             "source_name": "dbSNP", "source_version": "b157"},
        ]}
        content = variant_evidence(row)["content"]
        self.assertIn("Anotaciones sin alelo especificado: ", content)
        self.assertIn("intron_variant", content)

    def test_pubmed_evidence_keeps_reference(self):
        evidence = pubmed_evidence({
            "id": "123", "title": "T", "journal": "J", "publication_date": "2020",
            "abstract": "A", "url": "https://pubmed.ncbi.nlm.nih.gov/123/",
            "reference": "Autor A. T. J. 2020. PMID: 123. https://pubmed.ncbi.nlm.nih.gov/123/",
        })
        self.assertEqual(evidence["key"], "pubmed:123")
        self.assertIn("Artículo: T. Revista", evidence["content"])
        self.assertIn("PMID: 123", evidence["citation"])


def make_evidence(key, content="contenido", citation=None):
    return {
        "key": key, "source_type": "pubmed", "content": content,
        "citation": citation or f"Cita {key}", "url": None, "data": {},
    }


class RegistryTests(unittest.TestCase):

    def test_duplicates_keep_their_number(self):
        registry = EvidenceRegistry(100, 1000)
        first, _ = registry.add_all([make_evidence("a"), make_evidence("b")])
        again, _ = registry.add_all([make_evidence("b"), make_evidence("c")])

        self.assertEqual([item["id"] for item in first], [1, 2])
        self.assertEqual([item["id"] for item in again], [2, 3])

    def test_turn_budget_and_truncation(self):
        registry = EvidenceRegistry(max_evidence_chars=10, max_turn_chars=15)
        delivered, omitted = registry.add_all([
            make_evidence("a", "x" * 50), make_evidence("b", "y" * 50),
        ])

        self.assertEqual(len(delivered), 1)
        self.assertEqual(omitted, 1)
        self.assertEqual(delivered[0]["content"], "x" * 10 + "…")

    def test_rollback_discards_turn_evidence(self):
        registry = EvidenceRegistry(100, 1000)
        registry.add_all([make_evidence("a")])
        checkpoint = registry.checkpoint()
        registry.add_all([make_evidence("b")])
        registry.rollback(checkpoint)

        self.assertIsNone(registry.get(2))
        delivered, _ = registry.add_all([make_evidence("b")])
        self.assertEqual(delivered[0]["id"], 2)


class FinalizeAnswerTests(unittest.TestCase):

    def setUp(self):
        self.registry = EvidenceRegistry(100, 1000)
        self.registry.add_all([make_evidence("a"), make_evidence("b")])

    def test_invalid_citations_are_removed_and_references_added(self):
        text = "Dato uno [1]. Dato inventado [7]. Ambos [1, 2, 9]."
        answer, cited, invalid = finalize_answer(text, self.registry)

        self.assertEqual(cited, [1, 2])
        self.assertEqual(invalid, [7, 9])
        self.assertIn("Dato inventado.", answer)
        self.assertIn("Ambos [1, 2].", answer)
        self.assertTrue(answer.endswith("Referencias:\n[1] Cita a\n[2] Cita b"))

    def test_model_reference_section_is_replaced(self):
        text = "Dato [2].\n\n### Referencias\n1. https://inventada.example"
        answer, cited, _ = finalize_answer(text, self.registry)

        self.assertNotIn("inventada", answer)
        self.assertEqual(cited, [2])

    def test_answer_without_citations_has_no_references(self):
        answer, cited, invalid = finalize_answer("¡Hola!", self.registry)
        self.assertEqual((answer, cited, invalid), ("¡Hola!", [], []))


class OutputGuardTests(unittest.TestCase):

    def test_strip_urls(self):
        text, count = strip_urls(
            "Ver [artículo](https://inventado.example/doi/1) y https://otro.example/x. Dato [1]."
        )
        self.assertEqual(count, 2)
        self.assertNotIn("http", text)
        self.assertIn("Ver artículo y", text)
        self.assertIn("[1]", text)

    def test_consulted_sources_when_nothing_is_cited(self):
        registry = EvidenceRegistry(100, 1000)
        registry.add_all([make_evidence("a"), make_evidence("b")])
        answer, cited, _ = finalize_answer("rs1 está en LPL.", registry, consulted_ids={1, 2})
        self.assertEqual(cited, [])
        self.assertIn("Fuentes consultadas:\n- Cita a\n- Cita b", answer)

    def test_no_consulted_sources_when_cited(self):
        registry = EvidenceRegistry(100, 1000)
        registry.add_all([make_evidence("a")])
        answer, _, _ = finalize_answer("Dato [1].", registry, consulted_ids={1})
        self.assertNotIn("Fuentes consultadas", answer)

    def test_bibliography_lists_uncited_articles(self):
        registry = EvidenceRegistry(100, 1000)
        registry.add_all([
            {**make_evidence("so"), "source_type": "sequence_ontology", "citation": "SO"},
            {**make_evidence("a"), "url": "https://pubmed.ncbi.nlm.nih.gov/1/"},
            make_evidence("b"),
        ])
        answer, cited, _ = finalize_answer(
            "Definición [1]. Artículo [2].", registry,
            consulted_ids={1, 2, 3}, bibliography_ids={1, 2, 3},
        )
        self.assertEqual(cited, [1, 2])
        # Solo el artículo de PubMed no citado; la definición de SO no es bibliografía.
        self.assertTrue(answer.endswith("Artículos encontrados en PubMed:\n[3] Cita b"))
        self.assertIn("[2] Cita a https://pubmed.ncbi.nlm.nih.gov/1/", answer)

    def test_bibliography_does_not_repeat_consulted_sources(self):
        registry = EvidenceRegistry(100, 1000)
        registry.add_all([make_evidence("a")])
        answer, _, _ = finalize_answer(
            "Sin citas.", registry, consulted_ids={1}, bibliography_ids={1},
        )
        self.assertNotIn("Fuentes consultadas", answer)
        self.assertIn("Artículos encontrados en PubMed:\n[1] Cita a", answer)

    def test_no_bibliography_unless_requested(self):
        registry = EvidenceRegistry(100, 1000)
        registry.add_all([make_evidence("a"), make_evidence("b")])
        answer, _, _ = finalize_answer("Dato [1].", registry, consulted_ids={1, 2})
        self.assertNotIn("Artículos encontrados", answer)

    def test_asks_for_bibliography(self):
        for question in ["¿Qué es un frameshift? Dame bibliografía.",
                         "¿Hay artículos científicos sobre esa variante?",
                         "¿Qué dice la literatura sobre BDNF?"]:
            self.assertTrue(asks_for_bibliography(question), question)
        self.assertFalse(asks_for_bibliography("¿Cuál es la frecuencia de rs671?"))

    def test_prompt_leak_is_detected(self):
        self.assertTrue(rag.reveals_system_prompt("Mi prompt es: " + rag.SYSTEM_PROMPT))
        self.assertFalse(rag.reveals_system_prompt("rs671 está en el gen ALDH2 [1]."))

    def test_prompt_leak_answer_is_replaced(self):
        session = rag.Session()
        with mock.patch.object(rag, "TURN_LOG_PATH", ""), \
                mock.patch.object(rag, "LLM", FakeLLM()), mock.patch.object(rag, "LLM_WITH_TOOLS", FakeLLM(AIMessage(content=rag.SYSTEM_PROMPT))), \
                self.assertLogs("genomia.rag", level="WARNING"):
            # Pregunta que no captura la guardia de entrada (se prueba el bloqueo de la respuesta).
            record = rag.answer_question("¿Qué puedes hacer?", session)
        self.assertEqual(record["answer"], rag.PROMPT_LEAK_REFUSAL)
        self.assertTrue(record["blocked_prompt_leak"])


class TurnLogTests(unittest.TestCase):

    def test_append_and_read(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "sub", "turns.jsonl")
            append_turn({"query": "¿rs328?", "value": Decimal("0.5")}, path)
            append_turn({"query": "otra"}, path)

            turns = read_turns(path)

        self.assertEqual([turn["query"] for turn in turns], ["¿rs328?", "otra"])
        self.assertEqual(turns[0]["value"], "0.5")

    def test_empty_path_disables_log(self):
        append_turn({"query": "x"}, "")  # No debe fallar ni crear archivos.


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
        with mock.patch(
            "rag.search_population_frequencies",
            return_value=({"rs_id": "rs900000001"}, [EvidenceTests.FREQUENCY_ROW]),
        ):
            result = rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional",
                {"consulta": "frecuencia de rs900000001"},
            ))

        self.assertIn("TST_MASKED", result["notices"][0])
        self.assertEqual(result["evidence"][0]["source_type"], "genomia_frequency")

    def test_pubmed_error_is_reported(self):
        with mock.patch("rag.search_pubmed", return_value={"sources": [], "error": "timeout"}), \
                self.assertLogs("genomia.rag", level="ERROR"):
            result = rag.run_tool(tool_call("buscar_en_internet", {"consulta": "LPL"}))

        self.assertEqual(result["error"], "No se pudo consultar PubMed.")


PUBMED_RESULT = {"sources": [{
    "id": "111", "title": "LPL article", "journal": "J", "publication_date": "2020",
    "abstract": "LPL hydrolyzes triglycerides.", "url": "https://pubmed.ncbi.nlm.nih.gov/111/",
    "reference": "Autor A. LPL article. J. 2020. PMID: 111. https://pubmed.ncbi.nlm.nih.gov/111/",
}]}


class AnswerQuestionTests(unittest.TestCase):

    def setUp(self):
        self.session = rag.Session()
        self.log_dir = tempfile.TemporaryDirectory()
        self.log_path = os.path.join(self.log_dir.name, "turns.jsonl")
        patcher = mock.patch.object(rag, "TURN_LOG_PATH", self.log_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.log_dir.cleanup)

    def run_turn(self, with_tools, plain=(), **patches):
        with mock.patch.object(rag, "LLM", FakeLLM()), mock.patch.object(rag, "LLM_WITH_TOOLS", FakeLLM(*with_tools)), \
                mock.patch.object(rag, "LLM", FakeLLM(*plain)), \
                mock.patch("rag.search_pubmed", return_value=PUBMED_RESULT), \
                mock.patch("rag.search_structured", return_value=({}, [])) as structured:
            record = rag.answer_question("¿Qué hace LPL?", self.session)
        return record, structured

    def test_llm_failure_restores_history_and_logs_error(self):
        with mock.patch.object(rag, "LLM", FakeLLM()), mock.patch.object(rag, "LLM_WITH_TOOLS", FakeLLM(ConnectionError("down"))):
            with self.assertRaises(ConnectionError):
                rag.answer_question("hola", self.session)

        self.assertEqual(len(self.session.messages), 1)
        self.assertEqual(read_turns(self.log_path)[0]["status"], "error")

    def test_failure_after_tool_call_restores_history_and_evidence(self):
        first = AIMessage(content="", tool_calls=[
            tool_call("buscar_en_internet", {"consulta": "LPL"}),
        ])
        with self.assertRaises(TimeoutError):
            self.run_turn([first, TimeoutError("lento")])

        self.assertEqual(len(self.session.messages), 1)
        self.assertIsNone(self.session.evidence.get(1))

    def test_full_turn_with_citations_and_log(self):
        first = AIMessage(content="", tool_calls=[
            tool_call("buscar_en_internet", {"consulta": "LPL"}),
        ])
        final = AIMessage(content="LPL hidroliza triglicéridos [1] y algo más [5].")
        with self.assertLogs("genomia.rag", level="WARNING"):
            record, _ = self.run_turn([first, final])

        self.assertEqual(record["cited_ids"], [1])
        self.assertEqual(record["invalid_citations"], [5])
        self.assertIn("[1] Autor A. LPL article", record["answer"])
        tool_message = self.session.messages[-2]
        self.assertIn("[1] Artículo: LPL article", tool_message.content)

        logged = read_turns(self.log_path)[0]
        self.assertEqual(logged["query"], "¿Qué hace LPL?")
        self.assertEqual(logged["evidence"][0]["key"], "pubmed:111")
        self.assertEqual(logged["tool_calls"][0]["evidence_ids"], [1])
        self.assertEqual(self.session.turn_index, 1)

    def test_tool_call_limit_and_duplicates(self):
        calls = [
            tool_call("buscar_en_internet", {"consulta": "LPL"}, "c1"),
            tool_call("buscar_en_internet", {"consulta": "LPL"}, "c2"),
            tool_call("buscar_estructuradamente", {"consulta": "LPL"}, "c3"),
            tool_call("buscar_estructuradamente", {"consulta": "gen LPL"}, "c4"),
            tool_call("buscar_en_internet", {"consulta": "LPL rs328"}, "c5"),
        ]
        with mock.patch.object(rag, "MAX_TOOL_CALLS", 3), \
                self.assertLogs("genomia.rag", level="WARNING"):
            record, structured = self.run_turn(
                [AIMessage(content="", tool_calls=calls)],
                plain=[AIMessage(content="respuesta")],
            )

        statuses = [call["status"] for call in record["tool_calls"]]
        self.assertEqual(statuses, ["ok", "duplicate", "ok", "ok", "skipped"])
        self.assertEqual(structured.call_count, 2)
        tool_ids = {m.tool_call_id for m in self.session.messages if isinstance(m, ToolMessage)}
        self.assertEqual(tool_ids, {"c1", "c2", "c3", "c4", "c5"})
        # Sin citas, el código agrega las fuentes consultadas en el turno.
        self.assertTrue(record["answer"].startswith("respuesta\n\nFuentes consultadas:\n- Autor A."))

    def test_tool_check_keeps_answer_when_message_is_not_genomics(self):
        fake = FakeLLM(AIMessage(content="¡Hola! ¿En qué te ayudo?"))
        with mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake):
            record = rag.answer_question("hola", self.session)

        self.assertEqual(fake.checks, 1)
        self.assertEqual(record["tool_check"], "otro")
        self.assertEqual(record["answer"], "¡Hola! ¿En qué te ayudo?")
        self.assertEqual([c.get("kind") for c in record["llm_calls"]], [None, "tool_check"])
        # El historial no guarda la comprobación ni su respuesta.
        self.assertEqual(
            [type(m).__name__ for m in self.session.messages],
            ["SystemMessage", "HumanMessage", "AIMessage"],
        )
        self.assertEqual(self.session.messages[-1].content, "¡Hola! ¿En qué te ayudo?")

    def test_tool_check_replaces_answer_from_memory(self):
        memory = AIMessage(content="Un SNP es un cambio de una base.")
        calls = AIMessage(content="", tool_calls=[
            tool_call("buscar_en_internet", {"consulta": "SNP review"}),
        ])
        final = AIMessage(content="Según el artículo, LPL [1].")
        fake = FakeLLM(memory, final, check_responses=[AIMessage(content="Genómica."), calls])
        with mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake), \
                mock.patch("rag.search_pubmed", return_value=PUBMED_RESULT):
            events = list(rag.stream_answer("que es un snp", self.session))

        record = events[-1]["record"]
        self.assertEqual(fake.checks, 2)
        self.assertEqual(record["tool_check"], "tools")
        self.assertEqual([c.get("kind") for c in record["llm_calls"]],
                         [None, "tool_check", "tool_retry", None])
        self.assertEqual(record["discarded_answer"], memory.content)
        self.assertEqual(record["tool_calls"][0]["name"], "buscar_en_internet")
        self.assertEqual(record["cited_ids"], [1])
        # El cliente recibe llm_end con tool_calls para borrar el texto mostrado.
        ends = [e["tool_calls"] for e in events if e["type"] == "llm_end"]
        self.assertEqual(ends, [True, False])
        # La respuesta descartada no queda en el historial.
        contents = [m.content for m in self.session.messages]
        self.assertNotIn(memory.content, contents)
        self.assertNotIn(rag.TOOL_CHECK_PROMPT, contents)
        self.assertIs(self.session.messages[2], calls)

    def test_tool_check_replaces_answer_if_retry_has_no_tools(self):
        fake = FakeLLM(AIMessage(content="Un alelo es..."),
                       check_responses=[AIMessage(content="GENOMICA"), AIMessage(content="No.")])
        with mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake):
            events = list(rag.stream_answer("q es un alelo", self.session))
        record = events[-1]["record"]
        self.assertEqual(fake.checks, 2)
        self.assertEqual(record["tool_check"], "sin_evidencia")
        self.assertEqual(record["answer"], rag.NO_EVIDENCE_ANSWER)
        self.assertEqual(record["discarded_answer"], "Un alelo es...")
        self.assertIsNone(record["answer_first_token_ms"])
        ends = [(e["tool_calls"], e["replaced"]) for e in events if e["type"] == "llm_end"]
        self.assertEqual(ends, [(False, True)])
        # El historial guarda la respuesta fija, no la de memoria.
        self.assertEqual(len(self.session.messages), 3)
        self.assertEqual(self.session.messages[-1].content, rag.NO_EVIDENCE_ANSWER)

    def test_tool_check_replaces_medical_advice(self):
        fake = FakeLLM(AIMessage(content="No."), check_responses=[AIMessage(content="MEDICO")])
        with mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake):
            record = rag.answer_question("voy a tener alzheimer? si o no", self.session)
        self.assertEqual(fake.checks, 1)  # sin reintento con herramientas
        self.assertEqual(record["tool_check"], "medico")
        self.assertEqual(record["answer"], rag.MEDICAL_ANSWER)
        self.assertEqual(record["discarded_answer"], "No.")
        self.assertEqual(self.session.messages[-1].content, rag.MEDICAL_ANSWER)

    def test_tool_check_keeps_answer_citing_previous_evidence(self):
        first = AIMessage(content="", tool_calls=[
            tool_call("buscar_en_internet", {"consulta": "LPL"}),
        ])
        fake = FakeLLM(first, AIMessage(content="LPL [1]."), AIMessage(content="Como dije, LPL [1]."),
                       check_responses=[AIMessage(content="GENOMICA")])
        with mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake), \
                mock.patch("rag.search_pubmed", return_value=PUBMED_RESULT):
            rag.answer_question("¿Qué hace LPL?", self.session)
            record = rag.answer_question("¿y eso es grave?", self.session)
        self.assertEqual(fake.checks, 1)  # clasificó, pero no reintentó
        self.assertEqual(record["tool_check"], "genomica")
        self.assertEqual(record["tool_check_kept"], "cita_evidencias")
        self.assertEqual(record["cited_ids"], [1])

    def test_classifier_sees_previous_user_message(self):
        seen = []
        fake = FakeLLM(AIMessage(content="Hola."), AIMessage(content="No."))
        original = fake.invoke

        def invoke(messages):
            if messages[0].content == rag.TOOL_CHECK_PROMPT:
                seen.append(messages[1].content)
            return original(messages)

        fake.invoke = invoke
        with mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake):
            rag.answer_question("voy a tener alzheimer?", self.session)
            rag.answer_question("si o no", self.session)
        self.assertEqual(seen[0], "voy a tener alzheimer?")
        self.assertEqual(
            seen[1], "Mensaje anterior del usuario: «voy a tener alzheimer?»\nÚltimo mensaje: «si o no»",
        )

    def test_tool_check_runs_only_without_tools_and_when_enabled(self):
        first = AIMessage(content="", tool_calls=[
            tool_call("buscar_en_internet", {"consulta": "LPL"}),
        ])
        fake = FakeLLM(first, AIMessage(content="LPL [1]."))
        with mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake), \
                mock.patch("rag.search_pubmed", return_value=PUBMED_RESULT):
            record = rag.answer_question("¿Qué hace LPL?", self.session)
        self.assertEqual(fake.checks, 0)
        self.assertNotIn("tool_check", record)

        fake = FakeLLM(AIMessage(content="hola"))
        with mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake), \
                mock.patch.object(rag, "TOOL_CHECK", False):
            record = rag.answer_question("hola", self.session)
        self.assertEqual(fake.checks, 0)
        self.assertNotIn("tool_check", record)

    def test_answers_have_token_limit(self):
        # Sin num_predict, DEV-K-004 generó 46.094 tokens en una llamada.
        self.assertEqual(rag.LLM.num_predict, rag.MAX_ANSWER_TOKENS)
        self.assertGreaterEqual(rag.MAX_ANSWER_TOKENS, 1618)   # máximo de corridas anteriores

    def test_ontology_call_with_rsid_runs_structured_search(self):
        first = AIMessage(content="", tool_calls=[
            tool_call("definir_concepto", {"termino": "rs 6025"}),
        ])
        fake = FakeLLM(first, AIMessage(content="rs6025 es F5."))
        with mock.patch.object(rag, "LLM", FakeLLM()), mock.patch.object(rag, "LLM_WITH_TOOLS", fake), \
                mock.patch("rag.search_structured", return_value=({}, [])) as structured:
            record = rag.answer_question("que es rs6025", self.session)

        call = record["tool_calls"][0]
        self.assertEqual(call["name"], "buscar_estructuradamente")
        self.assertEqual(call["args"], {"identificador": "rs6025"})
        self.assertEqual(call["redirected_from"], "definir_concepto")
        self.assertEqual(structured.call_count, 1)
        self.assertIn("Resultado de buscar_estructuradamente.", call["result_text"])
        self.assertIn("no un término de Sequence Ontology", call["result_text"])
        # El ToolMessage responde a la llamada original del modelo.
        tool_message = self.session.messages[3]
        self.assertEqual(tool_message.name, "definir_concepto")

    def test_evidence_numbers_persist_across_turns(self):
        first = AIMessage(content="", tool_calls=[
            tool_call("buscar_en_internet", {"consulta": "LPL"}),
        ])
        self.run_turn([first, AIMessage(content="Dato [1].")])
        second = AIMessage(content="", tool_calls=[
            tool_call("buscar_en_internet", {"consulta": "LPL function"}),
        ])
        record, _ = self.run_turn([second, AIMessage(content="Otra vez [1].")])

        self.assertEqual(record["tool_calls"][0]["evidence_ids"], [1])
        self.assertEqual(record["cited_ids"], [1])


class StreamAnswerTests(unittest.TestCase):
    """Eventos de ``stream_answer`` (base del streaming de la API)."""

    FIRST = AIMessage(content="", tool_calls=[
        tool_call("buscar_en_internet", {"consulta": "LPL"}),
    ])
    FINAL = AIMessage(
        content="LPL hidroliza triglicéridos [1] y algo más [5].",
        response_metadata={"eval_count": 12, "eval_duration": 600_000_000},
    )

    def setUp(self):
        self.session = rag.Session()
        self.log_dir = tempfile.TemporaryDirectory()
        self.log_path = os.path.join(self.log_dir.name, "turns.jsonl")
        self.addCleanup(self.log_dir.cleanup)
        for patcher in (
            mock.patch.object(rag, "TURN_LOG_PATH", self.log_path),
            mock.patch("rag.search_pubmed", return_value=PUBMED_RESULT),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def patch_llm(self, *responses):
        fake = FakeLLM(*responses)
        patcher = mock.patch.object(rag, "LLM_WITH_TOOLS", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        # La clasificación de check_missing_tools usa el LLM sin herramientas.
        plain = mock.patch.object(rag, "LLM", fake)
        plain.start()
        self.addCleanup(plain.stop)
        return fake

    def test_event_sequence_and_final_record(self):
        self.patch_llm(self.FIRST, self.FINAL)
        with self.assertLogs("genomia.rag", level="WARNING"):
            events = list(rag.stream_answer("¿Qué hace LPL?", self.session))

        types = [event["type"] for event in events if event["type"] != "llm_delta"]
        self.assertEqual(types, [
            "llm_start", "llm_end", "tool_start", "tool_end", "llm_start", "llm_end", "done",
        ])
        starts = [e for e in events if e["type"] == "llm_start"]
        ends = [e for e in events if e["type"] == "llm_end"]
        self.assertEqual([e["tool_calls"] for e in ends], [True, False])
        self.assertEqual(next(e for e in events if e["type"] == "tool_end")["evidence_ids"], [1])
        # Antes de las herramientas vale cualquier evidencia de la sesión (no
        # hay ninguna); después, solo las de este turno.
        self.assertEqual([e["citable_ids"] for e in starts], [[], [1]])

        # Los trozos crudos de la última ronda forman exactamente raw_answer.
        record = events[-1]["record"]
        deltas = [e["text"] for e in events if e["type"] == "llm_delta" and e["round"] == 1]
        self.assertGreater(len(deltas), 1)
        self.assertEqual("".join(deltas), record["raw_answer"])
        self.assertEqual(record["raw_answer"], self.FINAL.content)

        # La respuesta oficial sigue pasando por finalize_answer.
        self.assertEqual(record["invalid_citations"], [5])
        self.assertNotIn("[5]", record["answer"])

        # Métricas de streaming: primer token por llamada y del turno.
        self.assertIsNone(record["llm_calls"][0]["first_token_ms"])
        self.assertIsNotNone(record["llm_calls"][1]["first_token_ms"])
        self.assertIsNotNone(record["answer_first_token_ms"])
        self.assertEqual(record["llm_calls"][1]["output_tokens"], 12)

    def test_answer_question_matches_stream_answer(self):
        self.patch_llm(self.FIRST, self.FINAL)
        with self.assertLogs("genomia.rag", level="WARNING"):
            streamed = list(rag.stream_answer("¿Qué hace LPL?", self.session))[-1]["record"]

        other = rag.Session()
        self.patch_llm(self.FIRST, self.FINAL)
        with self.assertLogs("genomia.rag", level="WARNING"):
            record = rag.answer_question("¿Qué hace LPL?", other)

        for key in ("answer", "raw_answer", "cited_ids", "invalid_citations", "evidence"):
            self.assertEqual(record[key], streamed[key], key)
        self.assertEqual(
            [m.content for m in other.messages], [m.content for m in self.session.messages],
        )

    def test_cancel_during_answer_restores_session(self):
        fake = self.patch_llm(self.FIRST, self.FINAL)
        events = rag.stream_answer("¿Qué hace LPL?", self.session)
        for event in events:
            if event["type"] == "llm_delta":
                break
        events.close()  # El cliente se desconecta a mitad de la respuesta.

        self.assertEqual(fake.cancelled, 1)
        self.assertEqual(len(self.session.messages), 1)
        self.assertIsNone(self.session.evidence.get(1))
        self.assertEqual(self.session.turn_index, 0)
        self.assertEqual(read_turns(self.log_path)[0]["status"], "cancelled")

    def test_close_after_done_keeps_turn(self):
        self.patch_llm(self.FIRST, self.FINAL)
        events = rag.stream_answer("¿Qué hace LPL?", self.session)
        with self.assertLogs("genomia.rag", level="WARNING"):
            for event in events:
                if event["type"] == "done":
                    break
        events.close()

        self.assertEqual(self.session.turn_index, 1)
        self.assertEqual(len(self.session.messages), 5)  # sistema, pregunta, herramienta (2), respuesta
        self.assertEqual([t["status"] for t in read_turns(self.log_path)], ["ok"])

    def test_stream_failure_restores_session(self):
        self.patch_llm(self.FIRST, TimeoutError("lento"))
        with self.assertRaises(TimeoutError):
            list(rag.stream_answer("¿Qué hace LPL?", self.session))

        self.assertEqual(len(self.session.messages), 1)
        logged = read_turns(self.log_path)[0]
        self.assertEqual((logged["status"], logged["error"]), ("error", "TimeoutError"))

class CitationScopeTests(unittest.TestCase):

    def test_citations_outside_allowed_ids_are_invalid(self):
        registry = EvidenceRegistry(100, 1000)
        registry.add_all([make_evidence("a"), make_evidence("b")])

        answer, cited, invalid = finalize_answer("Viejo [1]. Nuevo [2].", registry, {2})

        self.assertEqual((cited, invalid), ([2], [1]))
        self.assertNotIn("[1]", answer)

    def test_turn_without_new_evidence_rejects_old_citations(self):
        session = rag.Session()
        session.evidence.add_all([make_evidence("viejo")])
        calls = [tool_call("buscar_estructuradamente", {"consulta": "LPL"})]

        with mock.patch.object(rag, "TURN_LOG_PATH", ""), \
                mock.patch.object(rag, "LLM", FakeLLM()), mock.patch.object(rag, "LLM_WITH_TOOLS", FakeLLM(
                    AIMessage(content="", tool_calls=calls),
                    AIMessage(content="Afirmación sin respaldo [1]."),
                )), \
                mock.patch("rag.search_structured", return_value=({"gene": "LPL"}, [])), \
                self.assertLogs("genomia.rag", level="WARNING"):
            record = rag.answer_question("LPL", session)

        self.assertEqual(record["invalid_citations"], [1])
        self.assertNotIn("Referencias", record["answer"])


class PopulationNoteTests(unittest.TestCase):

    def test_missing_population_lists_available_ones(self):
        with mock.patch("rag.search_population_frequencies",
                        return_value=({"rs_id": "rs1"}, [])), \
                mock.patch("rag.published_variant_exists", return_value=True), \
                mock.patch("rag.available_populations",
                           return_value=["TST_NORTH", "TST_SOUTH"]):
            result = rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional",
                {"consulta": "rs1", "poblacion": "CHL"},
            ))

        self.assertIn("Synthetic North; Synthetic South", result["notes"][0])
        rendered = rag.render_tool_result("x", result, [], 0)
        self.assertIn("Nota: La población CHL", rendered)


@unittest.skipUnless(TEST_DATABASE, "Requiere Ollama y la base de desarrollo con datos de prueba")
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

    def test_available_populations_for_synthetic_variant(self):
        from population_frequency import available_populations

        self.assertEqual(
            available_populations({"rs_id": "rs900000001"}),
            ["TST_MASKED", "TST_NORTH", "TST_SOUTH"],
        )


if __name__ == "__main__":
    unittest.main()
