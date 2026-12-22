"""Pruebas de la búsqueda estructurada ampliada y de las herramientas nuevas.

Ejecutar desde la raíz del proyecto:
    python -m unittest discover -s tests -v

Las pruebas de integración requieren Ollama y la base GenomIA con los datos
de ``scripts.build_test_data load``; si no están, se omiten.
"""

import unittest
import uuid
from decimal import Decimal
from unittest import mock

import psycopg
from langchain_core.messages import AIMessage

import rag
from config import DATABASE_URL
from evidence import (
    comparison_evidence,
    gene_summary_evidence,
    population_evidence,
    release_evidence,
)
from search_variant import (
    build_variant_conditions,
    condition_patterns,
    like_pattern,
    merge_filters,
    normalize_explicit_filters,
)
from data_guard import writes_allowed
from test_tools import TEST_DATABASE, tool_call


def test_data_loaded():
    # Solo en la base de desarrollo: estas pruebas usan los datos de
    # scripts.build_test_data y una de ellas inserta filas temporales.
    if not TEST_DATABASE:
        return False
    with psycopg.connect(DATABASE_URL, connect_timeout=3) as conn:
        return conn.execute(
            "SELECT 1 FROM external_identifier WHERE accession = 'rs6025'"
        ).fetchone() is not None


DATA_READY = test_data_loaded()


class ExplicitFilterTests(unittest.TestCase):

    def test_valid_filters_are_normalized(self):
        filters = normalize_explicit_filters(
            gene="brca1", chromosome="chr17", start=43_000_000, end=43_200_000,
            identifier="RS 0080357783", clinical_significance="Drug response",
            condition=" thrombophilia ", consequence="missense_variant",
        )
        self.assertEqual(filters, {
            "gene": "BRCA1", "chromosome": "17", "start": 43_000_000, "end": 43_200_000,
            "rs_id": "rs80357783", "clinical_significance": "drug-response",
            "condition": "thrombophilia", "consequence": "missense_variant",
        })

    def test_hgvs_identifier_is_kept(self):
        filters = normalize_explicit_filters(identifier="NM_007294.4:c.66dup")
        self.assertEqual(filters, {"identifier": "NM_007294.4:c.66dup"})

    def test_evidence_label_is_reduced_to_its_rs_id(self):
        # El modelo copia la etiqueta de la evidencia como identificador.
        filters = normalize_explicit_filters(identifier="CYP2C9 c.1075A>C (p.I359L) (rs1057910)")
        self.assertEqual(filters, {"rs_id": "rs1057910"})
        filters = normalize_explicit_filters(identifier="F2 c.*97G>A (RS1799963)")
        self.assertEqual(filters, {"rs_id": "rs1799963"})

    def test_label_with_several_rs_ids_uses_canonical_name(self):
        filters = normalize_explicit_filters(identifier="GENE c.1A>G (p.M1V) (rs1, rs2)")
        self.assertEqual(filters, {"identifier": "GENE c.1A>G (p.M1V)"})

    def test_invalid_values_raise_clear_errors(self):
        invalid = [
            {"start": 100},                                  # región sin cromosoma
            {"chromosome": "8", "start": 500, "end": 100},   # fin < inicio
            {"chromosome": "8", "start": 1, "end": 20_000_001},  # ventana demasiado grande
            {"chromosome": "23"},
            {"gene": "BRCA1; DROP TABLE"},
            {"clinical_significance": "pathogenic'--"},
            {"condition": "x" * 200},
        ]
        for arguments in invalid:
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                normalize_explicit_filters(**arguments)

    def test_significance_filter_accepts_only_clinvar_terms(self):
        self.assertEqual(normalize_explicit_filters(clinical_significance="VUS"),
                         {"clinical_significance": "uncertain-significance"})
        with self.assertRaisesRegex(ValueError, "omite este filtro"):
            normalize_explicit_filters(clinical_significance="clinical-significance")

    def test_significance_filter_rejects_lists(self):
        for value in ("pathogenic, benign", "pathogenic y benign", "pathogenic/benign"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "omite este filtro"):
                normalize_explicit_filters(clinical_significance=value)

    def test_single_position_region(self):
        filters = normalize_explicit_filters(chromosome="8", start=19962213)
        self.assertEqual((filters["start"], filters["end"]), (19962213, 19962213))


class ConditionBuilderTests(unittest.TestCase):

    def test_like_pattern_escapes_wildcards(self):
        self.assertEqual(like_pattern("50%_a"), "%50\\%\\_a%")

    def test_new_filters_are_parameterized(self):
        filters = normalize_explicit_filters(
            chromosome="19", start=44_900_000, end=44_910_000,
            clinical_significance="pathogenic", condition="thrombophilia",
            identifier="NM_1:c.1A>G",
        )
        conditions, parameters = build_variant_conditions(filters, "v.variant_id")
        sql = " ".join(conditions)

        self.assertNotIn("thrombophilia", sql)
        self.assertNotIn("NM_1", sql)
        self.assertIn("(^|-)pathogenic(-|$)", parameters)
        self.assertIn(44_910_000, parameters)
        self.assertIn([r"\mthrombophi"], parameters)

    def test_condition_patterns_use_word_prefixes(self):
        self.assertEqual(condition_patterns("familial hyperinsulinism"),
                         [r"\mfamil", r"\mhyperinsulin"])
        self.assertEqual(condition_patterns("type 2 diabetes"),
                         [r"\mtype", r"\m2\M", r"\mdiabe"])
        self.assertEqual(condition_patterns("of the"), [])

    def test_explicit_identifier_replaces_extracted_rs(self):
        with mock.patch("search_variant.extract_filters", return_value={"rs_id": "rs1", "gene": "LPL"}):
            filters = merge_filters("rs1 en LPL", {"identifier": "NM_1:c.1A>G"})
        self.assertEqual(filters, {"gene": "LPL", "identifier": "NM_1:c.1A>G"})


COMPARISON_ROW = {
    "variant_id": "v1", "canonical_name": "ALDH2 c.1510G>A", "dbsnp_identifiers": ["rs671"],
    "allele": "A", "a_code": "SYN_CHL", "a_name": "Cohorte", "a_is_masked": False,
    "a_allele_count": 8, "a_allele_number": 1100, "a_frequency": Decimal("0.0073"),
    "a_sample_count": 550, "a_source": "SyntheticGenomIA", "a_source_version": "1.0",
    "b_code": "GNOMAD_GENOMES", "b_name": "gnomAD", "b_is_masked": False,
    "b_allele_count": 0, "b_allele_number": 100, "b_frequency": Decimal("0"),
    "b_sample_count": None, "b_source": "GnomAD_genomes", "b_source_version": "b157",
    "difference": Decimal("0.0073"), "total_matches": 1,
}


class NewEvidenceTests(unittest.TestCase):

    def test_comparison_handles_zero_reference(self):
        evidence = comparison_evidence(COMPARISON_ROW)
        self.assertIn("+0.73 puntos porcentuales", evidence["content"])
        self.assertIn("no calculable", evidence["content"])
        self.assertIn("sin prueba estadística", evidence["content"])

    def test_population_evidence(self):
        evidence = population_evidence({
            "code": "SYN_CHL_SUR", "name": "Sur", "description": None,
            "geographic_region": "Sur", "is_internal": True, "is_masked": False,
            "parent_code": "SYN_CHL", "variants_with_frequency": 50,
            "max_sample_count": 220, "sources": ["SyntheticGenomIA"],
        })
        self.assertIn("Cohorte interna de GenomIA: sí", evidence["content"])
        self.assertIn("Población padre: SYN_CHL", evidence["content"])

    def test_gene_summary_evidence(self):
        evidence = gene_summary_evidence({
            "gene": "LPL", "total": 3,
            "location": [{"reference_assembly": "GRCh38", "contig": "8", "start_pos": 1, "end_pos": 9}],
            "types": [{"label": "SNV", "n": 3}],
            "consequences": [{"label": "missense_variant", "n": 2}],
            "significances": [], "conditions": [],
            "frequency": {"variants_with_frequency": 3, "populations": ["1000G"]},
            "examples": [{"canonical_name": "LPL c.1421C>G", "rs_id": "rs328"}],
        })
        self.assertIn("Variantes registradas: 3", evidence["content"])
        self.assertIn("Significancias clínicas (n.º de variantes): no informado", evidence["content"])

    def test_release_evidence(self):
        evidence = release_evidence({
            "release_id": "r1", "name": "demo", "version": "1.0", "status": "published",
            "reference_assembly": "GRCh38", "description": "d", "frozen_at": None,
            "variant_count": 10, "frequency_count": 2,
        })
        self.assertEqual(evidence["key"], "genomia:release:r1")


class NewToolTests(unittest.TestCase):

    def test_validation_error_reaches_the_model(self):
        with self.assertLogs("genomia.rag", level="WARNING"):
            result = rag.run_tool(tool_call(
                "buscar_estructuradamente", {"consulta": "región", "inicio": 100},
            ))
        self.assertIn("necesita el cromosoma", result["error"])

    def test_structured_total_matches_is_rendered(self):
        row = {
            "variant_id": "v1", "canonical_name": "X", "variant_type": "SNV", "status": "active",
            "dbsnp_identifiers": [], "placements": [], "annotations": [], "total_matches": 12,
        }
        with mock.patch("rag.search_structured", return_value=({"gene": "X"}, [row])):
            payload = rag.run_tool(tool_call("buscar_estructuradamente", {"consulta": "X", "gen": "X"}))

        registry = rag.EvidenceRegistry(1000, 8000)
        delivered, _ = registry.add_all(payload["evidence"])
        rendered = rag.render_tool_result("buscar_estructuradamente", payload, delivered, 0)
        self.assertIn("Coincidencias totales: 12; se muestran 1", rendered)

    def test_structured_search_attaches_consequence_definitions(self):
        row = {
            "variant_id": "v1", "canonical_name": "X", "variant_type": "SNV", "status": "active",
            "dbsnp_identifiers": [], "placements": [], "total_matches": 12,
            "annotations": [
                {"allele": "A", "annotation_type": "functional_consequence", "consequence": "missense_variant"},
                {"allele": "T", "annotation_type": "functional_consequence", "consequence": "missense_variant"},
                {"allele": "G", "annotation_type": "functional_consequence", "consequence": "stop_gained"},
            ],
        }
        with mock.patch("rag.search_structured", return_value=({"gene": "X"}, [row])):
            payload = rag.run_tool(tool_call("buscar_estructuradamente", {"gen": "X"}))

        self.assertEqual(
            [item["key"] for item in payload["glossary"]],
            # Consecuencias y, al final, el tipo de variante (SNV).
            ["so:SO:0001583", "so:SO:0001587", "so:SO:0001483"],
        )
        registry = rag.EvidenceRegistry(1000, 8000)
        delivered, _ = registry.add_all(payload["evidence"])
        glossary, _ = registry.add_all(payload["glossary"])
        rendered = rag.render_tool_result("buscar_estructuradamente", payload, delivered, 0, glossary)
        # Las definiciones no cuentan como resultados de la búsqueda.
        self.assertIn("Coincidencias totales: 12; se muestran 1", rendered)
        self.assertIn("Definiciones de Sequence Ontology", rendered)
        self.assertIn("[2] Definición de Sequence Ontology de missense_variant", rendered)

    def test_gene_summary_attaches_consequence_definitions(self):
        summary = {
            "gene": "LPL", "total": 1, "location": [], "types": [],
            "consequences": [{"label": "intron_variant", "n": 1}],
            "significances": [], "conditions": [],
            "frequency": {"variants_with_frequency": 0, "populations": []}, "examples": [],
        }
        with mock.patch("rag.gene_summary", return_value=summary):
            payload = rag.run_tool(tool_call("resumir_gen", {"gen": "LPL"}))
        self.assertEqual([item["key"] for item in payload["glossary"]], ["so:SO:0001627"])

    def test_llm_call_metrics_converts_ollama_durations(self):
        message = AIMessage(content="x", response_metadata={
            "load_duration": 2_000_000, "prompt_eval_count": 900,
            "prompt_eval_duration": 1_500_000_000, "eval_count": 120, "eval_duration": 6_000_000_000,
            "done_reason": "length",
        })
        metrics = rag.llm_call_metrics(message, 0, 7.6)
        self.assertEqual(metrics, {
            "round": 0, "wall_ms": 7600, "first_token_ms": None, "load_ms": 2,
            "prompt_tokens": 900,
            "prompt_ms": 1500, "output_tokens": 120, "output_ms": 6000, "done_reason": "length",
        })
        self.assertIsNone(rag.llm_call_metrics(AIMessage(content="x"), 1, 0.1)["prompt_tokens"])
        self.assertEqual(rag.llm_call_metrics(message, 0, 7.6, 0.25)["first_token_ms"], 250)

    def test_compare_reports_unknown_population(self):
        with mock.patch("rag.compare_frequencies", return_value=({}, [], ["CHILE"])):
            payload = rag.run_tool(tool_call(
                "comparar_frecuencias",
                {"consulta": "x", "poblacion_a": "CHILE", "poblacion_b": "1000G"},
            ))
        self.assertIn("No existen las poblaciones CHILE", payload["notes"][0])

    def test_compare_masked_population_adds_notice(self):
        row = {**COMPARISON_ROW, "a_is_masked": True, "a_code": "SYN_CHL_ENMASCARADA"}
        with mock.patch("rag.compare_frequencies", return_value=({}, [row], [])):
            payload = rag.run_tool(tool_call(
                "comparar_frecuencias",
                {"consulta": "x", "poblacion_a": "SYN_CHL_ENMASCARADA", "poblacion_b": "1000G"},
            ))
        self.assertIn("SYN_CHL_ENMASCARADA", payload["notices"][0])

    def test_frequency_tool_passes_explicit_variant(self):
        with mock.patch("rag.search_population_frequencies", return_value=({}, [])) as search:
            rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional",
                {"consulta": "¿Y su frecuencia?", "identificador": "rs671"},
            ))
        self.assertEqual(search.call_args.kwargs["explicit"], {"rs_id": "rs671"})

    def test_frequency_tool_reports_missing_variant(self):
        # Antes decía "Ninguna población tiene datos" aunque la variante no existiera.
        with mock.patch("rag.search_population_frequencies", return_value=({"rs_id": "rs4989"}, [])), \
                mock.patch("rag.published_variant_exists", return_value=False), \
                mock.patch("rag.available_populations") as available:
            payload = rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional", {"identificador": "rs4989", "poblacion": "KOREAN"},
            ))
        available.assert_not_called()
        self.assertEqual(len(payload["notes"]), 1)
        self.assertIn("No se encontró ninguna variante", payload["notes"][0])
        self.assertNotIn("Ninguna población tiene datos", payload["notes"][0])

    def test_frequency_tool_keeps_population_gap_note(self):
        with mock.patch("rag.search_population_frequencies", return_value=({"rs_id": "rs671"}, [])), \
                mock.patch("rag.published_variant_exists", return_value=True), \
                mock.patch("rag.available_populations", return_value=["SYN_CHL"]):
            payload = rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional", {"identificador": "rs671", "poblacion": "SYN_CHL_SUR"},
            ))
        self.assertEqual(payload["notes"], [
            "La población Cohorte chilena sintética - Sur no tiene frecuencias para esta variante. "
            "Poblaciones con datos: Cohorte chilena sintética (Total)."
        ])

    def test_compare_tool_reports_missing_variant(self):
        with mock.patch("rag.compare_frequencies", return_value=({"rs_id": "rs4989"}, [], [])), \
                mock.patch("rag.published_variant_exists", return_value=False):
            payload = rag.run_tool(tool_call(
                "comparar_frecuencias",
                {"identificador": "rs4989", "poblacion_a": "SYN_CHL", "poblacion_b": "1000G"},
            ))
        self.assertIn("No se encontró ninguna variante", payload["notes"][0])

    def test_compare_tool_passes_explicit_variant(self):
        with mock.patch("rag.compare_frequencies", return_value=({}, [], [])) as compare:
            rag.run_tool(tool_call(
                "comparar_frecuencias",
                {"consulta": "Compárala con gnomAD", "poblacion_a": "SYN_CHL",
                 "poblacion_b": "GNOMAD_GENOMES", "identificador": "rs671"},
            ))
        self.assertEqual(compare.call_args.kwargs["explicit"], {"rs_id": "rs671"})

    def test_error_result_forbids_internal_knowledge(self):
        rendered = rag.render_tool_result("x", {"error": "falló"}, [], 0)
        self.assertIn("No respondas con conocimiento propio", rendered)

    def test_condition_without_results_suggests_similar(self):
        with mock.patch("rag.search_structured", return_value=({"condition": "x"}, [])), \
                mock.patch("rag.best_condition", return_value=None), \
                mock.patch("rag.similar_conditions", return_value=["Cond A", "Cond B"]), \
                mock.patch("rag.similar_conditions_by_vector", return_value=["Cond B", "Cond C"]):
            payload = rag.run_tool(tool_call("buscar_estructuradamente", {"condicion": "x"}))
        # Primero las de vectores, luego las de texto, sin repetir.
        self.assertIn("Condiciones parecidas en la base: Cond B; Cond C; Cond A", payload["notes"][0])

    def test_condition_without_results_searches_clear_match(self):
        match = {"condition": "Cond B", "score": 0.6, "topic": "x", "others": ["Cond C"]}
        found = {"filters": {"condition": "Cond B"}, "evidence": [{"key": "v", "content": "V"}],
                 "notes": ["Variantes distintas encontradas: 1."]}
        with mock.patch("rag.search_structured", return_value=({"condition": "x"}, [])), \
                mock.patch("rag.best_condition", return_value=match), \
                mock.patch("rag.condition_payload", return_value=found):
            payload = rag.run_tool(tool_call("buscar_estructuradamente", {"condicion": "x"}))
        self.assertEqual(payload["evidence"], found["evidence"])
        self.assertIn("«Cond B»", payload["notes"][0])
        self.assertIn("Cond C", payload["notes"][0])
        self.assertEqual(payload["condition_match"], match)

    def test_condition_with_gene_does_not_search_other_condition(self):
        with mock.patch("rag.search_structured", return_value=({"condition": "x", "gene": "TTR"}, [])), \
                mock.patch("rag.best_condition") as best, \
                mock.patch("rag.similar_conditions", return_value=[]), \
                mock.patch("rag.similar_conditions_by_vector", return_value=[]):
            rag.run_tool(tool_call("buscar_estructuradamente", {"condicion": "x", "gen": "TTR"}))
        best.assert_not_called()

    def test_tools_work_without_question_text(self):
        with mock.patch("rag.search_population_frequencies", return_value=({}, [])) as search:
            payload = rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional", {"identificador": "rs671"},
            ))
        self.assertNotIn("error", payload)
        self.assertIsNone(search.call_args.args[0])

    def test_merge_filters_skips_extraction_without_question(self):
        with mock.patch("search_variant.extract_filters") as extract:
            filters = merge_filters(None, {"rs_id": "rs671"})
        extract.assert_not_called()
        self.assertEqual(filters, {"rs_id": "rs671"})

    def test_concept_tool_redirects_variant_identifiers(self):
        # "que es rs429358": el modelo llamaba a la herramienta de definiciones con el rsID.
        for term in ("rs429358", "NM_000041.4:c.388T>C"):
            with self.subTest(term=term):
                payload = rag.run_tool(tool_call("definir_concepto", {"termino": term}))
                self.assertEqual(payload["evidence"], [])
                self.assertIn("buscar_estructuradamente", payload["notes"][0])

    def test_redirect_tool_call(self):
        for term, expected in (("rs429358", "rs429358"), ("RS 6025", "RS6025"),
                               ("NM_000041.4:c.388T>C", "NM_000041.4:c.388T>C")):
            with self.subTest(term=term):
                call, note = rag.redirect_tool_call(
                    tool_call("definir_concepto", {"termino": term}))
                self.assertEqual(call["name"], "buscar_estructuradamente")
                self.assertEqual(call["args"], {"identificador": expected})
                self.assertIn(expected, note)
        for original in (tool_call("definir_concepto", {"termino": "missense_variant"}),
                         tool_call("buscar_estructuradamente", {"identificador": "rs6025"})):
            call, note = rag.redirect_tool_call(original)
            self.assertIs(call, original)
            self.assertIsNone(note)

    def test_unknown_gene_summary(self):
        with mock.patch("rag.gene_summary", return_value=None):
            payload = rag.run_tool(tool_call("resumir_gen", {"gen": "NOEXISTE"}))
        self.assertEqual(payload["evidence"], [])
        self.assertIn("no tiene variantes", payload["notes"][0])


@unittest.skipUnless(DATA_READY, "Requiere Ollama y los datos de scripts.build_test_data")
class NewToolIntegrationTests(unittest.TestCase):

    def structured(self, consulta, **arguments):
        payload = rag.run_tool(tool_call("buscar_estructuradamente", {"consulta": consulta, **arguments}))
        self.assertNotIn("error", payload)
        return [item["data"]["canonical_name"] for item in payload["evidence"]], payload

    def test_region_search_finds_apoe(self):
        names, _ = self.structured(
            "variantes en esa región", cromosoma="19", inicio=44_900_000, fin=44_910_000,
        )
        self.assertEqual(len(names), 2)
        self.assertTrue(all(name.startswith("APOE") for name in names))

    def test_pathogenic_excludes_conflicting_interpretations(self):
        names, _ = self.structured("variantes patogénicas", gen="BRCA1", significancia_clinica="pathogenic")
        self.assertEqual(sorted(names), ["BRCA1 c.5266dup", "BRCA1 c.66dup"])

    def test_condition_search(self):
        names, _ = self.structured("variantes asociadas a trombofilia", condicion="thrombophilia")
        self.assertIn("F5 c.1601G>A (p.R534Q)", names)

    def test_hgvs_identifier(self):
        names, _ = self.structured("busca esta variante", identificador="NM_007294.4:c.66dup")
        self.assertEqual(names, ["BRCA1 c.66dup"])

    def test_compare_frequencies(self):
        payload = rag.run_tool(tool_call(
            "comparar_frecuencias",
            {"consulta": "compara rs671", "poblacion_a": "SYN_CHL", "poblacion_b": "GNOMAD_GENOMES"},
        ))
        self.assertEqual(len(payload["evidence"]), 1)
        self.assertIn("Diferencia SYN_CHL menos GNOMAD_GENOMES", payload["evidence"][0]["content"])

    def test_follow_up_frequency_uses_explicit_variant(self):
        payload = rag.run_tool(tool_call(
            "consultar_frecuencia_poblacional",
            {"consulta": "¿Y su frecuencia en esa cohorte?", "identificador": "rs671",
             "poblacion": "SYN_CHL"},
        ))
        self.assertEqual(payload["filters"], {"rs_id": "rs671"})
        self.assertEqual(len(payload["evidence"]), 1)

    def test_follow_up_gap_reports_available_populations(self):
        payload = rag.run_tool(tool_call(
            "consultar_frecuencia_poblacional",
            {"consulta": "¿Y en el sur?", "identificador": "rs671", "poblacion": "SYN_CHL_SUR"},
        ))
        self.assertEqual(payload["evidence"], [])
        self.assertIn("Cohorte chilena sintética (Total, Centro, Norte)", payload["notes"][0])
        self.assertNotIn("SYN_CHL_SUR,", payload["notes"][0])

    def test_evidence_label_finds_frequencies(self):
        # M-05-T3 de preguntas-v2: la etiqueta completa como identificador.
        payload = rag.run_tool(tool_call(
            "consultar_frecuencia_poblacional",
            {"identificador": "CYP2C9 c.1075A>C (p.I359L) (rs1057910)", "poblacion": "KOREAN"},
        ))
        self.assertEqual(payload["filters"], {"rs_id": "rs1057910"})
        self.assertEqual(len(payload["evidence"]), 1)

    def test_unknown_variant_is_reported_as_missing(self):
        payload = rag.run_tool(tool_call(
            "consultar_frecuencia_poblacional", {"identificador": "rs4989", "poblacion": "KOREAN"},
        ))
        self.assertEqual(payload["evidence"], [])
        self.assertIn("No se encontró ninguna variante", payload["notes"][0])

    def test_condition_search_tolerates_different_wording(self):
        names, _ = self.structured("hiperinsulinismo familiar", condicion="familial hyperinsulinism")
        self.assertEqual(names, ["KCNJ11 c.67A>G (p.K23E)"])
        names, _ = self.structured("toxicidad de warfarina", condicion="warfarin response - Toxicity")
        self.assertEqual(names, ["NC_000016.10:g.31096368C>T"])

    def test_gene_summary(self):
        payload = rag.run_tool(tool_call("resumir_gen", {"gen": "lpl"}))
        self.assertIn("Resumen del gen LPL", payload["evidence"][0]["content"])

    def test_population_catalog(self):
        payload = rag.run_tool(tool_call("listar_poblaciones", {}))
        codes = [item["data"]["code"] for item in payload["evidence"]]
        self.assertIn("SYN_CHL_SUR", codes)

    def test_releases_are_published_only(self):
        payload = rag.run_tool(tool_call("consultar_release", {}))
        self.assertTrue(payload["evidence"])
        self.assertTrue(all(item["data"]["status"] == "published" for item in payload["evidence"]))

    @unittest.skipUnless(writes_allowed(), "Escribe filas temporales: requiere GENOMIA_ALLOW_TEST_DATA_WRITES=1")
    def test_draft_release_variants_are_hidden(self):
        release_id, variant_id = uuid.uuid4(), uuid.uuid4()
        accession = f"rs{900_000_000 + variant_id.int % 1_000_000}"
        with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
            try:
                conn.execute(
                    "INSERT INTO data_release (release_id, name, version, status, reference_assembly) "
                    "VALUES (%s, %s, '1', 'draft', 'GRCh38')", (release_id, f"draft-{release_id}"),
                )
                conn.execute("INSERT INTO variant (variant_id, variant_type) VALUES (%s, 'SNV')", (variant_id,))
                conn.execute(
                    "INSERT INTO external_identifier (external_identifier_id, variant_id, namespace, accession) "
                    "VALUES (%s, %s, 'dbSNP', %s)", (uuid.uuid4(), variant_id, accession),
                )
                conn.execute(
                    "INSERT INTO release_variant (release_id, variant_id) VALUES (%s, %s)",
                    (release_id, variant_id),
                )

                _, payload = self.structured("busca", identificador=accession)
                self.assertEqual(payload["evidence"], [])
            finally:
                conn.execute("DELETE FROM release_variant WHERE release_id = %s", (release_id,))
                conn.execute("DELETE FROM external_identifier WHERE variant_id = %s", (variant_id,))
                conn.execute("DELETE FROM variant WHERE variant_id = %s", (variant_id,))
                conn.execute("DELETE FROM data_release WHERE release_id = %s", (release_id,))


if __name__ == "__main__":
    unittest.main()
