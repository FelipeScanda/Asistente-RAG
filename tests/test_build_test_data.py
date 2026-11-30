"""Pruebas del generador de datos de prueba (sin base de datos ni internet)."""

import json
import unittest

from scripts.build_test_data import (
    DATASET,
    SYNTHETIC_REGIONS,
    build_rows,
    chromosome_from_seq_id,
    make_id,
    population_rows,
    summarize_refsnp,
    synthetic_counts,
)


def allele(deleted, inserted, frequency=None, clinical=None, genes=None):
    return {"allele": {"spdi": {
        "seq_id": "NC_000008.11", "position": 99, "deleted_sequence": deleted,
        "inserted_sequence": inserted,
    }}, "hgvs": f"NC_000008.11:g.100{deleted}>{inserted}"}


REFSNP = {
    "last_update_build_id": "157",
    "citations": [1, 2, 3],
    "mane_select_ids": ["NM_1.1"],
    "primary_snapshot_data": {
        "variant_type": "snv",
        "placements_with_allele": [{
            "seq_id": "NC_000008.11",
            "placement_annot": {"seq_id_traits_by_assembly": [{
                "assembly_name": "GRCh38.p14", "is_chromosome": True, "is_top_level": True,
            }]},
            "alleles": [allele("C", "C"), allele("C", "G")],
        }],
        "allele_annotations": [
            {"frequency": [], "clinical": [], "assembly_annotation": []},
            {
                "frequency": [
                    {"study_name": "GnomAD_genomes", "study_version": 4,
                     "observation": {"inserted_sequence": "G"},
                     "allele_count": 100, "total_count": 1000},
                    {"study_name": "OtroEstudio", "study_version": 1,
                     "observation": {"inserted_sequence": "G"},
                     "allele_count": 1, "total_count": 10},
                ],
                "clinical": [{
                    "clinical_significances": ["benign", "not-provided"],
                    "disease_names": ["not provided", "Hiperlipidemia"],
                    "accession_version": "RCV1.1",
                    "review_status": "criteria_provided_single_submitter",
                }],
                "assembly_annotation": [{"genes": [{"locus": "LPL", "rnas": [
                    {"id": "NM_2.1", "hgvs": "NM_2.1:c.1C>G",
                     "sequence_ontology": [{"name": "coding_sequence_variant"}],
                     "protein": {"variant": {"spdi": {"position": 9, "deleted_sequence": "S",
                                                       "inserted_sequence": "*"}},
                                 "sequence_ontology": [{"name": "stop_gained"}]}},
                    {"id": "NM_1.1", "hgvs": "NM_1.1:c.1C>G",
                     "sequence_ontology": [{"name": "coding_sequence_variant"}],
                     "protein": {"variant": {"spdi": {"position": 9, "deleted_sequence": "S",
                                                       "inserted_sequence": "*"}},
                                 "sequence_ontology": [{"name": "stop_gained"}]}},
                ]}, {"locus": "VECINO", "rnas": [{"id": "NR_1"}]}]}],
            },
        ],
    },
}


class SummarizeTests(unittest.TestCase):

    def setUp(self):
        self.record = summarize_refsnp("rs1", REFSNP)
        self.alt = self.record["alleles"][0]

    def test_alleles_and_coordinates(self):
        self.assertEqual(self.record["chromosome"], "8")
        self.assertEqual(self.record["reference_allele"], "C")
        self.assertEqual((self.alt["ref"], self.alt["alt"], self.alt["start"]), ("C", "G", 100))

    def test_prefers_mane_transcript_and_skips_genes_without_consequence(self):
        self.assertEqual(len(self.alt["genes"]), 1)
        gene = self.alt["genes"][0]
        self.assertEqual((gene["symbol"], gene["transcript"]), ("LPL", "NM_1.1"))
        self.assertEqual((gene["consequence"], gene["protein_change"]), ("stop_gained", "p.S10*"))

    def test_clinvar_filters_uninformative_values(self):
        clinvar = self.alt["clinvar"]
        self.assertEqual(clinvar["significances"], ["benign"])
        self.assertEqual(clinvar["conditions"], ["Hiperlipidemia"])

    def test_chromosome_names(self):
        self.assertEqual(chromosome_from_seq_id("NC_000023.11"), "X")
        self.assertEqual(chromosome_from_seq_id("NC_012920.1"), "MT")


class SyntheticTests(unittest.TestCase):

    def test_counts_are_deterministic_and_consistent(self):
        first = synthetic_counts("rs1", "G", "SYN_CHL_SUR", 220, 0.1)
        self.assertEqual(first, synthetic_counts("rs1", "G", "SYN_CHL_SUR", 220, 0.1))
        self.assertEqual(first["allele_number"], 440)
        self.assertEqual(
            first["allele_count"],
            2 * first["homozygote_count"] + first["heterozygote_count"],
        )
        self.assertLessEqual(first["homozygote_count"] + first["heterozygote_count"], 220)


class BuildRowsTests(unittest.TestCase):

    def setUp(self):
        record = summarize_refsnp("rs1", REFSNP)
        record["merged_from"] = ["rs99"]
        record["description"] = "prueba"
        self.populations = {row["code"]: row["population_id"] for row in population_rows()}
        self.rows = build_rows([record], make_id("release"), self.populations)

    def test_total_equals_sum_of_regions(self):
        synthetic = [r for r in self.rows["allele_frequency"] if r["source_name"] == "SyntheticGenomIA"]
        by_population = {r["population_id"]: r for r in synthetic}
        regions = [by_population[self.populations[code]] for code, *_ in SYNTHETIC_REGIONS]
        total = by_population[self.populations["SYN_CHL"]]

        self.assertEqual(total["allele_count"], sum(r["allele_count"] for r in regions))
        self.assertEqual(total["sample_count"], sum(r["sample_count"] for r in regions))

    def test_only_known_external_studies_are_loaded(self):
        external = [r for r in self.rows["allele_frequency"] if r["release_id"] is None]
        self.assertEqual([r["source_name"] for r in external], ["GnomAD_genomes"])

    def test_merged_identifier_points_to_primary(self):
        primary, merged = self.rows["external_identifier"]
        self.assertEqual(merged["accession"], "rs99")
        self.assertEqual(merged["status"], "merged")
        self.assertEqual(merged["replaced_by_identifier_id"], primary["external_identifier_id"])

    def test_rows_are_tagged_with_dataset(self):
        metadata = json.loads(self.rows["variant"][0]["metadata"])
        self.assertEqual(metadata["dataset"], DATASET)


if __name__ == "__main__":
    unittest.main()
