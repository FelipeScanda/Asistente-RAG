"""Pruebas del generador del glosario de conceptos (sin servicios externos)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from build_concept_glossary import (  # noqa: E402
    DEFAULT_OUTPUT,
    NHGRI_BASE,
    NHGRI_INDEX_URL,
    CachedFetcher,
    build_glossary,
    clinvar_terms,
    nhgri_terms,
    parse_index,
    parse_term_page,
    so_terms,
    split_name,
)


OBO = r'''format-version: 1.2
data-version: 2099-01-01

[Term]
id: SO:0000704
name: gene
def: "A region that encodes a product." [SO:ke]
synonym: "INSDC_feature:gene" EXACT []

[Term]
id: SO:0001023
name: allele
def: "An allele is one of a set of coexisting sequence variants of a gene." [SO:immuno_workshop]
is_a: SO:0001060 ! sequence_variant

[Term]
id: SO:0001060
name: sequence_variant
def: "A non exact copy." [SO:ke]

[Term]
id: SO:0009999
name: old_term
def: "Obsolete." []
is_obsolete: true

[Term]
id: SO:0008888
name: no_definition
'''


def term_page(name, definition, *, slug=None, es_path=None, narration="Narración libre.", extra="", lang="en"):
    """Página mínima con la estructura real del glosario del NHGRI."""

    alternate = (
        f'<link rel="alternate" hreflang="es" href="{NHGRI_BASE}{es_path}" />' if es_path else ""
    )
    return f'''<html><head>
<link rel="canonical" href="{NHGRI_BASE}/{'es/' if lang == 'es' else ''}genetics-glossary/{slug or name}" />
{alternate}
</head><body>
<div class="tg-title-box"><h1>​{name}</h1></div>
<span class="tg-date">updated: December 10, 2026</span>
<div class="tg-contents">
  <div class="intro tg-box">
    <div class="intro-content dm">
      <audio controls><source src="/a.mp3"></audio>
      <p class="dm {lang}">
        {definition}
      </p>
      <div class="tg-img"><img src="/x.jpg" alt="x"></div>
      {extra}
    </div>
  </div>
  <div class="narration tg-box"><div class="narration-contents"><p class="dm">{narration}</p></div></div>
</div>
<input class="glossary-search" type="text"></input>
<div class="tg-related"><a href="/genetics-glossary/Other">Other</a></div>
</body></html>'''


INDEX = '''<html><body>
<a href="/genetics-glossary">Glossary</a>
<a href="/genetics-glossary/Allele">Allele</a>
<a href="https://www.genome.gov/genetics-glossary/Allele">Allele again</a>
<a href="/genetics-glossary/Copy-Number-Variation-CNV">CNV</a>
<a href="/genetics-glossary/Licensed">Licensed</a>
<a href="/genetics-glossary/DNA-Copy">DNA copy</a>
<a href="/genetics-glossary/Empty">Empty</a>
<a href="/genetics-glossary/Chromatin">Chromatin</a>
<a href="/genetics-glossary/Broken">Broken</a>
<a href="/es/genetics-glossary/Alelo">Alelo</a>
<a href="/about-genomics">Other page</a>
</body></html>'''

PAGES = {
    NHGRI_INDEX_URL: INDEX,
    f"{NHGRI_BASE}/genetics-glossary/Allele": term_page(
        "Allele", "An allele is one of two or more versions of DNA sequence.",
        es_path="/es/genetics-glossary/Alelo",
    ),
    f"{NHGRI_BASE}/es/genetics-glossary/Alelo": term_page(
        "Alelo", "Un alelo es una de dos o más versiones de una secuencia de ADN.", lang="es",
    ),
    f"{NHGRI_BASE}/genetics-glossary/Copy-Number-Variation-CNV": term_page(
        "Copy Number Variation (CNV)", "Copy number variation is a gain or loss of DNA.",
        slug="Copy-Number-Variation-CNV",
    ),
    f"{NHGRI_BASE}/genetics-glossary/Licensed": term_page(
        "Licensed", "A licensed definition.", extra="<p>© Some Publisher, reprinted with permission.</p>",
    ),
    # Misma definición que Allele con otra URL: se descarta por repetida.
    f"{NHGRI_BASE}/genetics-glossary/DNA-Copy": term_page(
        "DNA", "An allele is one of two or more versions of DNA sequence.", slug="DNA-Copy",
    ),
    f"{NHGRI_BASE}/genetics-glossary/Empty": term_page("Empty", ""),
    # Su versión en español no se puede descargar (genome.gov responde 503).
    f"{NHGRI_BASE}/genetics-glossary/Chromatin": term_page(
        "Chromatin", "Chromatin is DNA packaged with proteins.",
        es_path="/es/genetics-glossary/Cromatina",
    ),
}


# Página mínima con la estructura real de ClinVar "Representation of
# classifications" (encabezados h3/h4, tablas con <br>, enlaces a PubMed).
CLINVAR_HTML = """<html><head><title>Representation of classifications in ClinVar</title></head><body>
<h3>Options for germline classification</h3>
<table border="1">
<tr><td>Germline classification</td><td>Guidance for use in ClinVar SCV records</td></tr>
<tr><td>Pathogenic</td><td>As <a href="https://www.ncbi.nlm.nih.gov/pubmed/25741868">recommended by ACMG/AMP</a> for variants classified for Mendelian diseases.</td></tr>
<td>VUS-high<br/>VUS-mid<br/>VUS-low</td>
<td>Consistent with the guidelines: "It should be noted that some laboratories may choose to have additional tiers and this practice is not considered inconsistent with these recommendations at all." However...</td>
<tr><td>drug response</td><td>A general term for a variant that affects a drug response, not a disease.</td></tr>
<tr><td valign="top"><p>not provided</p></td><td><p>For submissions without a classification:</p><ul><li>"literature only" submissions</li></ul></td></tr>
<tr><td>conflicting data from submitters</td><td>Only for submissions from a consortium.</td></tr>
<tr><td>'-'</td><td>This value may not be submitted.</td></tr>
</table>
<h3>Options for somatic classification</h3>
<table border="1">
<tr><td>Somatic classification</td><td>Guidance</td></tr>
<tr><td>Tier I - Strong</td><td>As recommended by AMP/ASCO/CAP for somatic variants classified for their clinical impact.</td></tr>
<tr><td>Benign</td><td>As recommended by ClinGen/CGC/VICC for somatic variants classified for oncogenicity.</td></tr>
</table>
<h3>Source of classifications</h3>
<table border="1">
<tr><td>Key word</td><td>Classification</td></tr>
<tr><td>"POLYMORPHISM"</td><td>Benign</td></tr>
</table>
<h4>VCV records</h4>
<table border="1">
<tr><td>Combination of terms from different submitters</td><td>Aggregate germline classification</td></tr>
<tr><td>Benign AND Likely benign</td><td>Benign/Likely benign</td></tr>
<tr><td><p>Any pathogenic/risk term AND any uncertain term</p><p>Any pathogenic/risk term AND any benign term</p></td>
    <td><p>Conflicting classifications of pathogenicity.</p><p>The conflicting terms are also provided.</p></td></tr>
<tr><td>A consortium does not agree</td><td><p>Conflicting data from submitters</p><p>Only early submissions.</p></td></tr>
</table>
<p>Last updated: 2025-08-15T20:46:46Z</p>
</body></html>"""


def fake_fetch(url):
    if url.endswith(("/es/genetics-glossary/Cromatina", "/genetics-glossary/Broken")):
        raise RuntimeError("No se pudo descargar: 503")
    try:
        return PAGES[url]
    except KeyError:
        raise AssertionError(f"Pedido inesperado: {url}") from None


class SequenceOntologyTermsTest(unittest.TestCase):
    def test_keeps_all_branches_and_skips_obsolete_or_undefined(self):
        version, terms = so_terms(OBO)
        self.assertEqual(version, "2099-01-01")
        self.assertEqual([term["name"] for term in terms], ["gene", "allele", "sequence_variant"])

    def test_term_fields(self):
        _, terms = so_terms(OBO)
        allele = next(term for term in terms if term["name"] == "allele")
        self.assertEqual(allele["source"], "SO")
        self.assertEqual(allele["url"], "http://purl.obolibrary.org/obo/SO_0001023")
        self.assertEqual(allele["parents"], [{"id": "SO:0001060", "name": "sequence_variant"}])
        gene = next(term for term in terms if term["name"] == "gene")
        self.assertEqual(gene["synonyms"], [], "los sinónimos con prefijo de herramienta se omiten")


class NhgriParsingTest(unittest.TestCase):
    def test_index_keeps_term_pages_once(self):
        self.assertEqual(parse_index(INDEX), [
            "/genetics-glossary/Allele",
            "/genetics-glossary/Copy-Number-Variation-CNV",
            "/genetics-glossary/Licensed",
            "/genetics-glossary/DNA-Copy",
            "/genetics-glossary/Empty",
            "/genetics-glossary/Chromatin",
            "/genetics-glossary/Broken",
        ])

    def test_term_page_reads_definition_but_not_narration(self):
        page = parse_term_page(PAGES[f"{NHGRI_BASE}/genetics-glossary/Allele"])
        self.assertEqual(page["name"], "Allele")
        self.assertEqual(page["definition"], "An allele is one of two or more versions of DNA sequence.")
        self.assertNotIn("Narración", page["definition"])
        self.assertEqual(page["updated"], "2026-12-10")
        self.assertEqual(page["alternate_es"], f"{NHGRI_BASE}/es/genetics-glossary/Alelo")
        self.assertFalse(page["third_party"])

    def test_third_party_notice_is_detected(self):
        self.assertTrue(parse_term_page(PAGES[f"{NHGRI_BASE}/genetics-glossary/Licensed"])["third_party"])

    def test_split_name(self):
        self.assertEqual(split_name("Copy Number Variation (CNV)"), ("Copy Number Variation", ["CNV"]))
        self.assertEqual(split_name("Ácido desoxirribonucleico (ADN)"), ("Ácido desoxirribonucleico", ["ADN"]))
        self.assertEqual(split_name("Allele"), ("Allele", []))


class NhgriTermsTest(unittest.TestCase):
    def setUp(self):
        self.terms, self.excluded = nhgri_terms(fake_fetch)

    def test_terms_with_spanish_version(self):
        self.assertEqual(
            [term["id"] for term in self.terms],
            ["NHGRI:Allele", "NHGRI:Chromatin", "NHGRI:Copy-Number-Variation-CNV"],
        )
        allele = self.terms[0]
        self.assertEqual(allele["name_es"], "Alelo")
        self.assertTrue(allele["definition_es"].startswith("Un alelo"))
        self.assertEqual(allele["url_es"], f"{NHGRI_BASE}/es/genetics-glossary/Alelo")
        cnv = self.terms[2]
        self.assertEqual((cnv["name"], cnv["synonyms"]), ("Copy Number Variation", ["CNV"]))
        self.assertIsNone(cnv["definition_es"])

    def test_exclusions_are_reported(self):
        reasons = dict(self.excluded)
        self.assertIn("excluido: contenido con derechos de terceros", reasons["/genetics-glossary/Licensed"])
        self.assertIn("repite NHGRI:Allele", reasons["/genetics-glossary/DNA-Copy"])
        self.assertIn("sin definición", reasons["/genetics-glossary/Empty"])

    def test_failed_spanish_page_keeps_english_term(self):
        chromatin = next(term for term in self.terms if term["id"] == "NHGRI:Chromatin")
        self.assertIsNone(chromatin["definition_es"])
        self.assertIn("solo en inglés", dict(self.excluded)["/es/genetics-glossary/Cromatina"])

    def test_failed_english_page_is_excluded_not_fatal(self):
        self.assertEqual(dict(self.excluded)["/genetics-glossary/Broken"], "excluido: no se pudo descargar")

    def test_failed_index_is_fatal(self):
        def broken_index(url):
            raise RuntimeError("503")
        with self.assertRaises(RuntimeError):
            nhgri_terms(broken_index)


class ClinVarTermsTest(unittest.TestCase):
    def setUp(self):
        self.version, terms, self.notes = clinvar_terms(CLINVAR_HTML)
        self.terms = {term["id"]: term for term in terms}

    def test_version_and_ids(self):
        self.assertEqual(self.version, "2025-08-15")
        self.assertEqual(sorted(self.terms), [
            "ClinVar:aggregate_germline:Conflicting-classifications-of-pathogenicity",
            "ClinVar:germline:Pathogenic",
            "ClinVar:germline:conflicting-data-from-submitters",
            "ClinVar:germline:drug-response",
            "ClinVar:germline:not-provided",
            "ClinVar:somatic_clinical_impact:Tier-I-Strong",
            "ClinVar:somatic_oncogenicity:Benign",
        ])

    def test_delegated_terms_keep_the_reference(self):
        pathogenic = self.terms["ClinVar:germline:Pathogenic"]
        self.assertEqual(pathogenic["definition_type"], "delegated")
        self.assertEqual(pathogenic["references"], ["https://www.ncbi.nlm.nih.gov/pubmed/25741868"])
        drug = self.terms["ClinVar:germline:drug-response"]
        self.assertEqual(drug["definition_type"], "usage")
        self.assertEqual(drug["definition"], "A general term for a variant that affects a drug response, not a disease.")

    def test_cell_lines_are_joined(self):
        self.assertEqual(
            self.terms["ClinVar:germline:not-provided"]["definition"],
            'For submissions without a classification: "literature only" submissions',
        )

    def test_long_third_party_quote_is_excluded(self):
        self.assertEqual(self.notes, [("VUS-high", "excluido: cita textual de otra fuente")])

    def test_aggregate_rule_only_for_named_new_terms(self):
        conflicting = self.terms["ClinVar:aggregate_germline:Conflicting-classifications-of-pathogenicity"]
        self.assertEqual(conflicting["definition_type"], "aggregate_rule")
        self.assertEqual(conflicting["applies_when"], [
            "Any pathogenic/risk term AND any uncertain term",
            "Any pathogenic/risk term AND any benign term",
        ])
        self.assertNotIn("ClinVar:aggregate_germline:Conflicting-data-from-submitters", self.terms)

    def test_bot_check_page_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "no es la página"):
            clinvar_terms("<html><title>Checking your browser - reCAPTCHA</title></html>")

    def test_changed_structure_is_rejected(self):
        html = CLINVAR_HTML.replace("Options for somatic classification", "Somatic options")
        with self.assertRaisesRegex(ValueError, "cambió"):
            clinvar_terms(html)


class BuildGlossaryTest(unittest.TestCase):
    def test_sources_and_terms(self):
        glossary, _ = build_glossary(OBO, fake_fetch)
        self.assertEqual(glossary["sources"]["SO"]["version"], "2099-01-01")
        self.assertEqual(glossary["sources"]["SO"]["license"], "CC BY 4.0")
        self.assertEqual(glossary["sources"]["NHGRI"]["terms"], 3)
        self.assertEqual(len(glossary["terms"]), 6)
        self.assertEqual(
            glossary["sources"]["NHGRI"]["unavailable"],
            ["/es/genetics-glossary/Cromatina", "/genetics-glossary/Broken"],
        )
        self.assertNotIn("ClinVar", glossary["sources"])

    def test_with_clinvar(self):
        glossary, notes = build_glossary(OBO, fake_fetch, clinvar_html=CLINVAR_HTML)
        self.assertEqual(glossary["sources"]["ClinVar"]["version"], "2025-08-15")
        self.assertEqual(glossary["sources"]["ClinVar"]["terms"], 7)
        self.assertEqual(len(glossary["terms"]), 6 + 7)
        self.assertIn(("ClinVar: VUS-high", "excluido: cita textual de otra fuente"), notes)
        self.assertEqual({term["definition_type"] for term in glossary["terms"] if term["source"] != "ClinVar"},
                         {"definition"})


class CachedFetcherTest(unittest.TestCase):
    def test_offline_uses_cache_and_fails_when_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            fetcher = CachedFetcher(directory, offline=True)
            url = f"{NHGRI_BASE}/genetics-glossary/Allele"
            with self.assertRaises(RuntimeError):
                fetcher(url)
            fetcher.path_for(url).write_text("<html>cached</html>", encoding="utf-8")
            self.assertEqual(fetcher(url), "<html>cached</html>")
            self.assertEqual(fetcher.downloaded, 0)


class _Response:
    def __init__(self, status, text="", headers=None):
        self.status_code = status
        self.text = text
        self.headers = headers or {}
        self.ok = status < 400

    def raise_for_status(self):
        if not self.ok:
            raise requests.HTTPError(f"{self.status_code}", response=self)


class _Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.headers = {}
        self.calls = 0

    def get(self, url, timeout):
        self.calls += 1
        return self.responses.pop(0)


class FetcherRetryTest(unittest.TestCase):
    def fetch(self, responses):
        with tempfile.TemporaryDirectory() as directory, mock.patch("time.sleep") as sleep:
            session = _Session(responses)
            fetcher = CachedFetcher(directory, delay=0, session=session)
            try:
                return fetcher(f"{NHGRI_BASE}/genetics-glossary/Allele"), session, sleep
            except RuntimeError as error:
                return error, session, sleep

    def test_retries_server_errors_respecting_retry_after(self):
        text, session, sleep = self.fetch([
            _Response(503, headers={"Retry-After": "7"}), _Response(200, "<html>ok</html>"),
        ])
        self.assertEqual(text, "<html>ok</html>")
        self.assertEqual(session.calls, 2)
        sleep.assert_called_once_with(7)

    def test_does_not_retry_not_found(self):
        error, session, _ = self.fetch([_Response(404)])
        self.assertIsInstance(error, RuntimeError)
        self.assertEqual(session.calls, 1)


@unittest.skipUnless(DEFAULT_OUTPUT.exists(), "glosario de conceptos no generado")
class VersionedGlossaryTest(unittest.TestCase):
    """El glosario versionado está completo y es coherente."""

    @classmethod
    def setUpClass(cls):
        cls.glossary = json.loads(DEFAULT_OUTPUT.read_text(encoding="utf-8"))

    def test_every_term_is_defined_and_attributed(self):
        ids = [term["id"] for term in self.glossary["terms"]]
        self.assertEqual(len(ids), len(set(ids)))
        for term in self.glossary["terms"]:
            self.assertIn(term["source"], self.glossary["sources"], term["id"])
            self.assertTrue(term["definition"].strip(), term["id"])
            self.assertTrue(term["url"].startswith("http"), term["id"])

    def test_sources_have_license(self):
        for source in self.glossary["sources"].values():
            self.assertTrue(source["license"] and source["license_url"] and source["version"])

    def test_every_term_has_definition_type(self):
        types = {"definition", "usage", "delegated", "aggregate_rule"}
        for term in self.glossary["terms"]:
            self.assertIn(term["definition_type"], types, term["id"])

    def test_includes_general_concepts_missing_from_variant_glossary(self):
        by_id = {term["id"]: term for term in self.glossary["terms"]}
        self.assertEqual(by_id["SO:0001023"]["name"], "allele")
        self.assertEqual(by_id["NHGRI:Allele"]["name_es"], "Alelo")


if __name__ == "__main__":
    unittest.main()
