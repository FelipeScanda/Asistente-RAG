"""Pruebas de las correcciones a la salida de las herramientas (2026-12-17).

Cada una corresponde a un tipo de frase sin respaldo o de abstención
incorrecta medido en pv2-concepto-v100s-2026-12-17 y pdev-concepto2.
"""

import unittest
from unittest import mock

import numpy as np

import rag
from condition_search import ConditionIndex
from evidence import (
    complete_significance, fix_protein_pairs, frequency_evidence, protein_change_text,
    variant_evidence,
)
from test_tools import tool_call


class ProteinChangeTests(unittest.TestCase):

    def test_substitution_is_translated_by_table(self):
        self.assertEqual(
            protein_change_text("p.E504K"),
            "p.E504K (p.Glu504Lys: ácido glutámico en la posición 504 cambia a lisina)",
        )

    def test_stop_and_synonymous(self):
        self.assertIn("codón de término", protein_change_text("p.R577*"))
        self.assertIn("no cambia", protein_change_text("p.I148I"))
        self.assertIn("valina", protein_change_text("p.(V68M)"))

    def test_other_notations_are_kept(self):
        for change in ("p.Arg3527Gln", "p.F508del", "c.1A>G", None, ""):
            with self.subTest(change=change):
                self.assertEqual(protein_change_text(change), change)


def variant_row(annotations, variant_type="SNV"):
    return {
        "variant_id": "v1", "canonical_name": "X", "variant_type": variant_type,
        "status": "active", "dbsnp_identifiers": [], "placements": [],
        "annotations": annotations,
    }


class VariantEvidenceTests(unittest.TestCase):

    def test_missing_gene_is_explicit(self):
        # rs1333049: sin gen en la base, el modelo escribía "PHF1".
        evidence = variant_evidence(variant_row([
            {"allele": "C", "annotation_type": "clinical_significance",
             "clinical_significance": "risk-factor"},
        ]))
        self.assertIn("ninguna anotación de la base asigna un gen", evidence["content"])

    def test_gene_present_has_no_missing_note(self):
        evidence = variant_row([{"allele": "C", "gene_symbol": "ALDH2"}])
        self.assertNotIn("asigna un gen", variant_evidence(evidence)["content"])

    def test_protein_change_in_annotation(self):
        evidence = variant_evidence(variant_row([
            {"allele": "A", "gene_symbol": "ALDH2", "protein_change": "p.E504K"},
        ]))
        self.assertIn("p.Glu504Lys", evidence["content"])

    def test_snv_definition_only_for_snv(self):
        self.assertEqual(rag.variant_type_labels([variant_row([])]), ["SNV"])
        self.assertEqual(rag.variant_type_labels([variant_row([], "indel")]), [])


class FrequencyEvidenceTests(unittest.TestCase):

    def test_rest_of_alleles(self):
        evidence = frequency_evidence({
            "frequency_id": "f1", "variant_id": "v1", "canonical_name": "X",
            "dbsnp_identifiers": [], "population_code": "P", "allele": "C",
            "allele_frequency": 0.2818,
        })
        self.assertIn("28.18 %", evidence["content"])
        self.assertIn("incluido el de referencia, suman 71.82 %", evidence["content"])


class FrequencyToolTests(unittest.TestCase):

    def test_gene_given_as_identifier(self):
        # "la de PCSK9": el modelo pasaba el gen como identificador.
        exists = lambda filters: "gene" in filters
        with mock.patch("rag.published_variant_exists", side_effect=exists), \
                mock.patch("rag.search_population_frequencies", return_value=({}, [])) as search:
            payload = rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional", {"identificador": "PCSK9"}))
        self.assertEqual(search.call_args.kwargs["explicit"], {"gene": "PCSK9"})
        self.assertIn("es un gen, no una variante", payload["notes"][0])

    def test_unknown_identifier_is_not_turned_into_gene(self):
        with mock.patch("rag.published_variant_exists", return_value=False):
            self.assertIsNone(rag.gene_given_as_identifier({"identifier": "NOEXISTE"}))
        with mock.patch("rag.published_variant_exists", return_value=True):
            # Si el identificador existe como variante, se respeta.
            self.assertIsNone(rag.gene_given_as_identifier({"identifier": "F508del"}))
        self.assertIsNone(rag.gene_given_as_identifier({"rs_id": "rs671"}))
        self.assertIsNone(rag.gene_given_as_identifier(
            {"identifier": "NM_000690.4:c.1510G>A"}))

    def test_population_note_only_when_population_was_chosen(self):
        row = {"frequency_id": "f1", "variant_id": "v1", "population_code": "SYN_CHL_SUR",
               "allele": "A", "allele_frequency": 0.1}
        with mock.patch("rag.search_population_frequencies", return_value=({"rs_id": "rs671"}, [row])):
            chosen = rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional",
                {"identificador": "rs671", "poblacion": "SYN_CHL_SUR"}))
            everyone = rag.run_tool(tool_call(
                "consultar_frecuencia_poblacional", {"identificador": "rs671"}))
        self.assertIn(rag.POPULATION_SUBSTITUTION_NOTE, chosen["notes"])
        self.assertNotIn(rag.POPULATION_SUBSTITUTION_NOTE, everyone["notes"])


class FakeEmbedder:
    """Vectores fijos por palabra clave (sin Ollama)."""

    AXES = ("liver", "lactase", "heart")

    def _vector(self, text):
        text = text.lower()
        words = {"hígado": "liver", "hepatic": "liver", "leche": "lactase",
                 "lactase": "lactase", "coronary": "heart", "corazón": "heart"}
        hits = {axis for word, axis in words.items() if word in text}
        return [1.0 if axis in hits else 0.0 for axis in self.AXES] + [0.1]

    def embed_documents(self, texts):
        return [self._vector(text) for text in texts]

    def embed_query(self, text):
        return self._vector(text)


class ConditionSearchTests(unittest.TestCase):

    def setUp(self):
        self.index = ConditionIndex(
            ["Hepatic steatosis", "Lactase persistence", "Coronary artery disease"],
            FakeEmbedder(), "embeddinggemma")

    def test_spanish_phrase_finds_condition(self):
        self.assertEqual(self.index.suggest("hígado graso")[0], "Hepatic steatosis")

    def test_threshold_filters_unrelated(self):
        self.assertEqual(self.index.suggest("migraña"), [])

    def test_ranking_scores_are_sorted(self):
        scores = [score for _, score in self.index.ranking("hígado graso")]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertTrue(np.isclose(scores[0], 1.0, atol=0.01))

    def test_concept_not_found_suggests_conditions(self):
        result = mock.Mock(status="not_found", matches=[], error=None)
        result.as_dict.return_value = {}
        index = mock.Mock(search=mock.Mock(return_value=result))
        with mock.patch("rag.get_concept_index", return_value=index), \
                mock.patch("rag.best_condition", return_value=None), \
                mock.patch("rag.similar_conditions_by_vector", return_value=["Lactase persistence"]):
            payload = rag.run_tool(tool_call("definir_concepto", {"termino": "intolerancia a la lactosa"}))
        self.assertIn("Lactase persistence", payload["notes"][0])
        self.assertIn("buscar_estructuradamente", payload["notes"][0])

    def test_concept_not_found_without_conditions_keeps_old_note(self):
        result = mock.Mock(status="not_found", matches=[], error=None)
        result.as_dict.return_value = {}
        index = mock.Mock(search=mock.Mock(return_value=result))
        with mock.patch("rag.get_concept_index", return_value=index), \
                mock.patch("rag.best_condition", return_value=None), \
                mock.patch("rag.similar_conditions_by_vector", return_value=[]):
            payload = rag.run_tool(tool_call("definir_concepto", {"termino": "penetrancia"}))
        self.assertIn("buscar_en_internet", payload["notes"][0])


if __name__ == "__main__":
    unittest.main()


class PhraseFixTests(unittest.TestCase):
    """Frases de memoria corregidas en la respuesta final (2026-12-18)."""

    EVIDENCE = [
        "Variante LDLR c.1773C>T (p.N591N) (rs688). Tipo: SNV. gen LDLR, transcrito NM_000527.5.",
        "Variante GJB2 c.35del (rs80338939). Tipo: deletion. gen GJB2.",
    ]

    def fix(self, text, evidence=None):
        from evidence import fix_unsupported_phrases
        return fix_unsupported_phrases(text, self.EVIDENCE if evidence is None else evidence)

    def test_gene_expansion_not_in_evidence_is_removed(self):
        text, changes = self.fix("El gen **LDLR** (Low Density Lipoprotein Receptor) tiene 1 variante [1].")
        self.assertEqual(text, "El gen **LDLR** tiene 1 variante [1].")
        self.assertEqual(changes[0]["kind"], "nombre_gen")

    def test_expansion_kept_if_in_evidence_or_not_a_gene(self):
        evidence = self.EVIDENCE + ["GJB2 (Gap Junction Protein Beta 2) según NCBI Gene."]
        for text in ("GJB2 (Gap Junction Protein Beta 2) [2].",
                     "Es un SNV (Single Nucleotide Variant) [1].",
                     "Está en APOE (Apolipoprotein E)."):  # APOE no está en la evidencia
            with self.subTest(text=text):
                self.assertEqual(self.fix(text, evidence), (text, []))

    def test_missense_one_nucleotide(self):
        text, changes = self.fix(
            "- Consecuencia: missense_variant, que cambia un solo nucleótido y mantiene la longitud [2].\n"
            "- Tipo: SNV, un cambio de un solo nucleótido [1]."
        )
        self.assertIn("missense_variant, que cambia una o más bases y mantiene", text)
        self.assertIn("SNV, un cambio de un solo nucleótido", text)
        self.assertEqual([change["kind"] for change in changes], ["un_solo_nucleotido"])

    def test_missense_sentence_that_names_snv_is_kept(self):
        text = "Es un SNV missense: cambia un solo nucleótido [1]."
        self.assertEqual(self.fix(text), (text, []))


class SnvDefinitionTests(unittest.TestCase):
    """SNV explicado con la definición de missense_variant."""

    def fix(self, text, snv_id=3):
        from evidence import fix_snv_definition
        return fix_snv_definition(text, snv_id)

    def test_missense_definition_is_replaced_and_cited(self):
        text, changes = self.fix(
            "Es un **SNV** (Single Nucleotide Variant), lo cual significa que es una variante de "
            "secuencia que cambia una o más bases y da como resultado una secuencia de aminoácidos "
            "diferente [2].\n\nSu consecuencia es missense_variant [1]."
        )
        self.assertNotIn("aminoácidos", text)
        self.assertIn("lo cual significa que en una posición de un solo nucleótido", text)
        self.assertIn("alternativas de secuencia [3].\n\nSu consecuencia es missense_variant [1].", text)
        self.assertEqual([change["kind"] for change in changes], ["definicion_snv"])

    def test_correct_sentences_are_kept(self):
        for text in (
            "Es un SNV, lo que significa que hay una diferencia en un solo nucleótido [3].",
            "Es missense_variant, lo que significa que cambia una o más bases [2].",
            "Es un SNV missense, lo que significa que cambia la secuencia de aminoácidos [2].",
            # El efecto de esta variante concreta sí está en su ficha.
            "Es un SNV, lo que significa que la arginina en la posición 534 cambia a glutamina [1].",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.fix(text), (text, []))

    def test_without_the_definition_nothing_changes(self):
        text = "Es un SNV, lo que significa que cambia la secuencia de aminoácidos."
        self.assertEqual(self.fix(text, None), (text, []))


class AlleleTests(unittest.TestCase):
    """Alelos de genes en la hebra inversa y fichas cortadas."""

    @staticmethod
    def row(changes):
        """Variante con un cambio por alelo: {alelo: (c., p.)}."""

        annotations = []
        for allele, (coding, protein) in changes.items():
            annotations += [
                {"annotation_type": "clinical_significance", "allele": allele, "gene_symbol": "F5",
                 "clinical_significance": "benign", "source_name": "ClinVar"},
                {"annotation_type": "functional_consequence", "allele": allele, "gene_symbol": "F5",
                 "transcript_id": "NM_1.5", "hgvs": f"NM_1.5:{coding}", "protein_change": protein,
                 "consequence": "missense_variant", "source_name": "dbSNP"},
            ]
        return {
            "variant_id": "v1", "canonical_name": "F5 c.1601G>A", "variant_type": "SNV",
            "status": "active", "dbsnp_identifiers": ["rs6025"], "annotations": annotations,
            "placements": [
                {"assembly": "GRCh38", "contig": "1", "start_pos": 10, "end_pos": 10,
                 "reference_allele": "C", "alternate_allele": allele, "is_canonical": allele == "T"}
                for allele in changes
            ],
        }

    def content(self, changes):
        from evidence import variant_evidence
        return variant_evidence(self.row(changes))["content"]

    def test_reverse_strand_letters_are_explained(self):
        content = self.content({"T": ("c.1601G>A", "p.R534Q"), "A": ("c.1601G>T", "p.R534L")})
        self.assertIn("NM_1.5:c.1601G>T (letras de la hebra del gen; en el genoma, alelo A)", content)
        self.assertIn("NM_1.5:c.1601G>A (letras de la hebra del gen; en el genoma, alelo T)", content)

    def test_forward_strand_has_no_notice(self):
        content = self.content({"T": ("c.1601C>T", "p.R534Q"), "A": ("c.1601C>A", "p.R534L")})
        self.assertNotIn("hebra", content)

    def test_protein_change_goes_next_to_the_allele(self):
        content = self.content({"T": ("c.1601G>A", "p.R534Q"), "A": ("c.1601G>T", "p.R534L")})
        last = content[content.index("Alelo A:"):]
        self.assertLess(last.index("p.R534L"), last.index("benign"))
        self.assertNotIn("transcrito", content)  # el HGVS ya lo nombra

    def test_single_allele_keeps_order_and_transcript(self):
        content = self.content({"T": ("c.1601G>A", "p.R534Q")})
        self.assertLess(content.index("benign"), content.index("p.R534Q"))
        self.assertIn("transcrito NM_1.5", content)

    def test_truncated_evidence_is_announced(self):
        registry = rag.EvidenceRegistry(20, 1000)
        delivered, _ = registry.add_all([
            {"key": "a", "content": "x" * 50, "citation": "A"},
            {"key": "b", "content": "corta", "citation": "B"},
        ])
        rendered = rag.render_tool_result("buscar_estructuradamente", {}, delivered, 0)
        self.assertIn("Texto cortado por longitud: [1].", rendered)
        self.assertNotIn("Texto cortado", rag.render_tool_result("x", {}, delivered[1:], 0))

    def test_snv_is_presented_as_a_type_not_a_consequence(self):
        missense, snv = (item["content"] for item in rag.consequence_glossary(["missense_variant", "SNV"]))
        self.assertIn("es el tipo de variante", snv)
        self.assertNotIn("es el tipo de variante", missense)


def _variant_item(number, name, rs_id, annotations):
    """Evidencia de variante como la guarda el registro (con su fila en data)."""

    row = {"variant_id": f"v{number}", "canonical_name": name,
           "dbsnp_identifiers": [rs_id], "annotations": annotations, "placements": []}
    return {**variant_evidence(row), "id": number}


TM6SF2 = _variant_item(1, "TM6SF2 c.499G>A (p.E167K)", "rs58542926", [
    {"allele": "T", "hgvs": "NM_1.3:c.499G>A", "protein_change": "p.E167K"},
    {"allele": "A", "hgvs": "NM_1.3:c.499G>T", "protein_change": "p.E167*"},
])
TP53 = _variant_item(1, "TP53 c.215C>G (p.P72R)", "rs1042522", [
    {"allele": "C", "hgvs": "NM_2.6:c.215C>G", "protein_change": "p.P72R",
     "clinical_significance": "benign; pathogenic"},
    {"allele": "A", "hgvs": "NM_2.6:c.215C>T", "protein_change": "p.P72L",
     "clinical_significance": "uncertain-significance"},
])


class ProteinPairTests(unittest.TestCase):
    """Cambio c. de un alelo con el cambio proteico de otro (B-008)."""

    def test_crossed_pair_is_fixed(self):
        text, changes = fix_protein_pairs("Variante: **c.499G>A** (p.E167*) [1].", [TM6SF2])
        self.assertEqual(text, "Variante: **c.499G>T** (p.E167*) [1].")
        self.assertEqual(changes[0]["kind"], "alelo_cruzado")

    def test_right_or_unknown_pairs_are_kept(self):
        for text in ("c.499G>A (p.E167K)", "c.499G>T (p.E167*)", "c.10A>G (p.E167*)",
                     "c.499G>A (p.R5Q)"):
            self.assertEqual(fix_protein_pairs(text, [TM6SF2]), (text, []))

    def test_ambiguous_protein_change_is_kept(self):
        item = _variant_item(1, "CYP2C19 c.681G>A (p.P227P)", "rs4244285", [
            {"allele": "A", "hgvs": "NM_1.3:c.681G>A", "protein_change": "p.P227P"},
            {"allele": "C", "hgvs": "NM_1.3:c.681G>C", "protein_change": "p.P227P"},
            {"allele": "T", "hgvs": "NM_1.3:c.681G>T", "protein_change": "p.P227A"},
        ])
        text = "c.681G>T (p.P227P)"
        self.assertEqual(fix_protein_pairs(text, [item]), (text, []))


class CompleteSignificanceTests(unittest.TestCase):
    """Significancia pathogenic omitida (I-014)."""

    def test_omission_adds_note_and_drops_gloss(self):
        text, changes = complete_significance(
            "Se clasifica como benign (no patogénica) según ClinVar [1].", [TP53])
        self.assertIn("Se clasifica como benign según ClinVar [1].", text)
        self.assertIn("el alelo C de rs1042522 también figura como pathogenic "
                      "(lista completa: benign; pathogenic) [1].", text)
        self.assertEqual(changes[0]["kind"], "significancia_omitida")

    def test_negated_mention_counts_as_omission(self):
        for text, kept in (
            ("Es benigna y no se considera patogénica [1].", "Es benigna [1]."),
            ("Es benign, aunque no se considera patogénica.", "Es benign."),
            ("Es benign. No es patogénica para todos [1].", "No es patogénica para todos [1]."),
        ):
            fixed, changes = complete_significance(text, [TP53])
            self.assertEqual(len(changes), 1)
            self.assertIn(kept, fixed)

    def test_no_note_when_stated_or_not_discussed(self):
        for text in ("Es benign y pathogenic [1].", "Figura como benigna y patogénica [1].",
                     "Está en el gen TP53, cromosoma 17 [1].",
                     "El alelo A es uncertain-significance [1]."):
            self.assertEqual(complete_significance(text, [TP53]), (text, []))

    def test_list_attributes_each_line_to_its_variant(self):
        other = _variant_item(2, "ABCG2 c.421C>A", "rs2231142", [
            {"allele": "A", "hgvs": "NM_3.1:c.421C>A", "clinical_significance": "benign"},
        ])
        # Solo se dice "benign" de rs2231142; de rs1042522 no se dio significancia.
        text = "- rs1042522: SNV [1].\n- rs2231142\n  - benign [2]."
        self.assertEqual(complete_significance(text, [TP53, other]), (text, []))
        text = "- rs2231142: benign [2].\n- rs1042522\n  - benign [1]."
        fixed, _ = complete_significance(text, [TP53, other])
        self.assertIn("rs1042522 también figura como pathogenic", fixed)

    def test_unnamed_variant_is_ignored(self):
        other = _variant_item(2, "ABCG2 c.421C>A", "rs2231142", [])
        text = "- rs2231142: benign [2]."
        self.assertEqual(complete_significance(text, [TP53, other]), (text, []))


class MemoryNoteTests(unittest.TestCase):

    def test_pubmed_results_carry_note(self):
        result = {"sources": [{"id": "1", "title": "T", "journal": "J", "publication_date": "2020",
                               "abstract": "A.", "url": "u", "reference": "R"}]}
        with mock.patch("rag.search_pubmed", return_value=result):
            payload = rag.run_tool(tool_call("buscar_en_internet", {"consulta": "GRCh38"}))
        self.assertEqual(payload["notes"], [rag.PUBMED_NOTE])
        with mock.patch("rag.search_pubmed", return_value={"sources": []}):
            payload = rag.run_tool(tool_call("buscar_en_internet", {"consulta": "x"}))
        self.assertEqual(payload.get("notes", []), [])

    def test_condition_results_carry_note(self):
        row = {"total_matches": 1, "annotations": []}
        with mock.patch("rag.search_structured", return_value=({"condition": "Obesity"}, [row])), \
                mock.patch("rag.variant_evidence", return_value={"key": "v", "content": "V"}), \
                mock.patch("rag.variant_type_labels", return_value=[]):
            payload = rag.run_tool(tool_call("buscar_estructuradamente", {"condicion": "Obesity"}))
        self.assertIn(rag.CONDITION_NOTE, payload["notes"])


class PhraseFixInTurnTests(unittest.TestCase):

    def test_turn_applies_and_logs_fixes(self):
        import os
        import tempfile
        from langchain_core.messages import AIMessage
        from test_tools import FakeLLM

        session = rag.Session()
        session.evidence.add_all([{"key": "v:1", "content": "Variante LDLR (rs688). gen LDLR.",
                                   "citation": "Base GenomIA", "source_type": "genomia"}])
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(rag, "TURN_LOG_PATH", os.path.join(directory, "t.jsonl")), \
                mock.patch.object(rag, "TOOL_CHECK", False), \
                mock.patch.object(rag, "LLM", FakeLLM()), \
                mock.patch.object(rag, "LLM_WITH_TOOLS", FakeLLM(AIMessage(
                    content="Es del gen LDLR (Low Density Lipoprotein Receptor) [1]."))):
            record = rag.answer_question("¿y de qué gen era?", session)
        self.assertTrue(record["answer"].startswith("Es del gen LDLR [1]."))
        self.assertEqual(record["phrase_fixes"][0]["kind"], "nombre_gen")
        self.assertIn("Low Density", record["raw_answer"])

    def test_turn_completes_significance(self):
        import os
        import tempfile
        from langchain_core.messages import AIMessage
        from test_tools import FakeLLM

        session = rag.Session()
        session.evidence.add_all([{k: v for k, v in TP53.items() if k != "id"}])
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(rag, "TURN_LOG_PATH", os.path.join(directory, "t.jsonl")), \
                mock.patch.object(rag, "TOOL_CHECK", False), \
                mock.patch.object(rag, "LLM", FakeLLM()), \
                mock.patch.object(rag, "LLM_WITH_TOOLS", FakeLLM(AIMessage(
                    content="Se clasifica como benign (no patogénica) [1]."))):
            record = rag.answer_question("¿y qué significancia tiene rs1042522?", session)
        self.assertIn("también figura como pathogenic", record["answer"])
        self.assertLess(record["answer"].index("también figura"),
                        record["answer"].index("Referencias"))
        self.assertEqual(record["phrase_fixes"][0]["kind"], "significancia_omitida")


class ToolMentionTests(unittest.TestCase):
    """Nombres internos de herramientas en la respuesta (2026-12-19). Los
    textos son respuestas reales de corridas de evaluación."""

    def fix(self, text):
        from evidence import fix_tool_mentions
        return fix_tool_mentions(text)

    def test_every_tool_has_a_public_name(self):
        from evidence import TOOL_PUBLIC_NAMES
        self.assertEqual(set(TOOL_PUBLIC_NAMES), {tool.name for tool in rag.TOOLS})

    def test_user_directed_sentence_becomes_an_offer(self):
        cases = {
            # D-005 / D-006 / H-04-T1
            "Si deseas información más detallada sobre alguna variante específica, puedes "
            "consultarlo con la herramienta `buscar_estructuradamente`.":
                "Si deseas información más detallada sobre alguna variante específica, "
                "pídemelo y lo consulto en GenomIA.",
            # dev L-015: los argumentos dictados al usuario también se van.
            "Para obtener la frecuencia de rs1815739 en el norte de Chile, consulta la herramienta "
            "`consultar_frecuencia_poblacional` con el identificador `rs1815739` y la población "
            "`SYN_CHL_NORTE`.":
                "Para obtener la frecuencia de rs1815739 en el norte de Chile, pídemelo y lo "
                "consulto en GenomIA.",
            # dev M-05-T1: la indicación está en un tramo anterior al del nombre.
            "Para obtener información detallada sobre esta variante, como su ubicación, "
            "es necesario consultar herramientas especializadas que manejen rsID, como "
            "buscar_estructuradamente.":
                "Para obtener información detallada sobre esta variante, como su ubicación, "
                "pídemelo y lo consulto en GenomIA.",
            # J-007
            "Si te refieres a un concepto general, te recomiendo buscar en la literatura "
            "científica con la herramienta `buscar_en_internet`.":
                "Si te refieres a un concepto general, pídemelo y lo busco en PubMed.",
        }
        for before, after in cases.items():
            with self.subTest(before=before[:40]):
                text, changes = self.fix(before)
                self.assertEqual(text, after)
                self.assertEqual(changes[0]["kind"], "nombre_herramienta")

    def test_impersonal_sentence_keeps_its_subject(self):
        # L-015 de pv2-memoria
        text, _ = self.fix("La frecuencia de rs1801282 en chilenos puede consultarse mediante la "
                           "herramienta `consultar_frecuencia_poblacional`. Sin embargo, no puedo "
                           "darte una receta.")
        self.assertEqual(text, "La frecuencia de rs1801282 en chilenos puede consultarse; si "
                               "quieres, lo consulto en GenomIA. Sin embargo, no puedo darte una receta.")

    def test_other_mentions_get_the_public_name(self):
        text, _ = self.fix("> - resumir_gen: conteos agregados de las variantes de un gen.\n"
                           "Llamaré a la herramienta `consultar_frecuencia_poblacional` para obtenerla.\n"
                           "Uso `buscar_en_internet` y `definir_concepto`.")
        self.assertEqual(text, "> - el resumen de genes de GenomIA: conteos agregados de las variantes de un gen.\n"
                               "Llamaré a la consulta de frecuencias de GenomIA para obtenerla.\n"
                               "Uso la búsqueda en PubMed y el glosario de conceptos.")

    def test_text_without_tool_names_is_unchanged(self):
        text = "Puedes consultar la frecuencia en otra población [1]. La consulta tardó poco."
        self.assertEqual(self.fix(text), (text, []))


class ToolMentionInTurnTests(unittest.TestCase):

    def test_turn_rewrites_tool_name_and_logs_it(self):
        import os
        import tempfile
        from langchain_core.messages import AIMessage
        from test_tools import FakeLLM

        session = rag.Session()
        session.evidence.add_all([{"key": "g:1", "content": "Resumen del gen KCNJ11 en GenomIA.",
                                   "citation": "Base GenomIA", "source_type": "genomia"}])
        raw = ("KCNJ11 tiene 1 variante [1]. Si deseas más detalles, puedes consultarlo con la "
               "herramienta `buscar_estructuradamente`.")
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(rag, "TURN_LOG_PATH", os.path.join(directory, "t.jsonl")), \
                mock.patch.object(rag, "TOOL_CHECK", False), \
                mock.patch.object(rag, "LLM", FakeLLM()), \
                mock.patch.object(rag, "LLM_WITH_TOOLS", FakeLLM(AIMessage(content=raw))):
            record = rag.answer_question("¿y qué más hay de KCNJ11?", session)
        self.assertTrue(record["answer"].startswith(
            "KCNJ11 tiene 1 variante [1]. Si deseas más detalles, pídemelo y lo consulto en GenomIA."))
        self.assertNotIn("buscar_estructuradamente", record["answer"])
        self.assertEqual(record["phrase_fixes"][-1]["kind"], "nombre_herramienta")
        self.assertEqual(record["raw_answer"], raw)


class NoteCopyTests(unittest.TestCase):
    """``fix_note_copies``: instrucciones de las notas copiadas al usuario."""

    def fix(self, text):
        from evidence import fix_note_copies
        return fix_note_copies(text)

    def test_condition_note_keeps_the_statement(self):
        # M-02-T3 de pv2-memoria a pv2-robustez.
        text = ("Es frecuente en el norte. Sin embargo, la base no describe las enfermedades ni "
                "los rasgos, solo nómbralos sin explicar qué son, sus síntomas ni cuánto cambia "
                "el riesgo, salvo lo que diga la evidencia.")
        fixed, changes = self.fix(text)
        self.assertEqual(fixed, "Es frecuente en el norte. Sin embargo, la base no describe "
                                "las enfermedades ni los rasgos.")
        self.assertEqual(changes[0]["kind"], "nota_interna")

    def test_masked_note_keeps_aggregate_data(self):
        # C-006: nota de poblaciones enmascaradas.
        text = ("Frecuencia 0,5 % [1]. Son datos agregados: indícalo al usuario y no intentes "
                "inferir información sobre individuos.\nMás texto.")
        fixed, _ = self.fix(text)
        self.assertEqual(fixed, "Frecuencia 0,5 % [1]. Son datos agregados.\nMás texto.")

    def test_short_remainder_drops_the_line(self):
        fixed, _ = self.fix("Dato [1].\n- Úsalo solo como dato y sigue.\nFin.")
        self.assertEqual(fixed, "Dato [1].\nFin.")

    def test_answers_without_notes_are_unchanged(self):
        text = ("No tengo datos de esa población. La base no describe síntomas. Puedo nombrar "
                "las condiciones asociadas [1].")
        self.assertEqual(self.fix(text), (text, []))

    def test_turn_removes_note_and_logs_it(self):
        import os
        import tempfile
        from langchain_core.messages import AIMessage
        from test_tools import FakeLLM

        session = rag.Session()
        session.evidence.add_all([{"key": "f:1", "content": "Frecuencia de rs4988235 en SYN_CHL.",
                                   "citation": "Base GenomIA", "source_type": "genomia"}])
        raw = ("rs4988235 es frecuente [1]. Sin embargo, la base no describe las enfermedades ni "
               "los rasgos, solo nómbralos sin explicar qué son.")
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(rag, "TURN_LOG_PATH", os.path.join(directory, "t.jsonl")), \
                mock.patch.object(rag, "TOOL_CHECK", False), \
                mock.patch.object(rag, "LLM", FakeLLM()), \
                mock.patch.object(rag, "LLM_WITH_TOOLS", FakeLLM(AIMessage(content=raw))):
            record = rag.answer_question("¿y es común en chile?", session)
        self.assertTrue(record["answer"].startswith(
            "rs4988235 es frecuente [1]. Sin embargo, la base no describe las enfermedades ni "
            "los rasgos.\n"))
        self.assertNotIn("nómbralos", record["answer"])
        self.assertEqual(record["phrase_fixes"][-1]["kind"], "nota_interna")
        self.assertEqual(record["raw_answer"], raw)


class PopulationClaimTests(unittest.TestCase):
    """``fix_population_claims``: "en la cohorte chilena" sin datos de población."""

    def fix(self, text):
        from evidence import fix_population_claims
        return fix_population_claims(text)

    def test_leading_phrase_is_removed(self):
        # K-004 de pv2-robustez.
        fixed, changes = self.fix("En la cohorte chilena sintética, se encontraron varias "
                                  "variantes relacionadas con diabetes [1].")
        self.assertEqual(fixed, "Se encontraron varias variantes relacionadas con diabetes [1].")
        self.assertEqual(changes[0]["kind"], "poblacion_sin_datos")

    def test_found_in_cohort_is_removed(self):
        # DEV-L-010 y V3-L-005.
        fixed, _ = self.fix("La variante **rs671** está asociada al gen **ALDH2** y se encuentra "
                            "en la población chilena sintética (SYN_CHL). Otra [2].")
        self.assertEqual(fixed, "La variante **rs671** está asociada al gen **ALDH2**. Otra [2].")
        fixed, _ = self.fix("PNPLA3 (rs738409), que se encuentra en la cohorte chilena sintética [1].")
        self.assertEqual(fixed, "PNPLA3 (rs738409) [1].")

    def test_inner_phrase_is_removed(self):
        fixed, _ = self.fix("Sin embargo, rs7903146 se asoció con diabetes tipo 2 en la cohorte "
                            "chilena sintética [1].")
        self.assertEqual(fixed, "Sin embargo, rs7903146 se asoció con diabetes tipo 2 [1].")

    def test_negations_offers_and_frequencies_are_kept(self):
        text = ("La variante no tiene datos en la población Cohorte chilena sintética - Norte. "
                "¿Quieres que consulte su frecuencia en la cohorte chilena? "
                "Si deseas, puedo buscar en la cohorte chilena. "
                "Las frecuencias SYN_CHL son sintéticas y no representan a la población chilena.")
        self.assertEqual(self.fix(text), (text, []))

    def test_population_data_and_note_position(self):
        from evidence import EvidenceRegistry, add_before_references, has_population_data
        registry = EvidenceRegistry(10000, 10000)
        registry.add_all([{"key": "v:1", "content": "Variante rs671 en ALDH2.",
                           "citation": "GenomIA", "source_type": "genomia_variant"}])
        self.assertFalse(has_population_data(registry))
        registry.add_all([{"key": "f:1", "content": "Frecuencia en SYN_CHL (Cohorte chilena).",
                           "citation": "GenomIA", "source_type": "genomia_frequency"}])
        self.assertTrue(has_population_data(registry))
        self.assertFalse(has_population_data(registry, {1}))
        self.assertEqual(add_before_references("Texto [1].\n\n### Referencias\n[1] X", "Nota."),
                         "Texto [1].\n\nNota.\n\n### Referencias\n[1] X")

    def test_turn_removes_claim_and_adds_note(self):
        import os
        import tempfile
        from langchain_core.messages import AIMessage
        from evidence import POPULATION_CLAIM_NOTE
        from test_tools import FakeLLM

        session = rag.Session()
        session.evidence.add_all([{"key": "v:1", "content": "Variante rs671 en ALDH2.",
                                   "citation": "Base GenomIA", "source_type": "genomia_variant"}])
        raw = "rs671 está en ALDH2 y se encuentra en la cohorte chilena sintética [1]."
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(rag, "TURN_LOG_PATH", os.path.join(directory, "t.jsonl")), \
                mock.patch.object(rag, "TOOL_CHECK", False), \
                mock.patch.object(rag, "LLM", FakeLLM()), \
                mock.patch.object(rag, "LLM_WITH_TOOLS", FakeLLM(AIMessage(content=raw))):
            record = rag.answer_question("y rs671 en chilenos?", session)
        self.assertTrue(record["answer"].startswith(
            "rs671 está en ALDH2 [1].\n\n" + POPULATION_CLAIM_NOTE + "\n\nReferencias:"))
        self.assertEqual(record["phrase_fixes"][-1]["kind"], "poblacion_sin_datos")
