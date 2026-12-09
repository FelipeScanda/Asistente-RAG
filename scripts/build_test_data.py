"""Construye datos de prueba para la base GenomIA.

Uso (desde la raíz del proyecto):

    python -m scripts.build_test_data fetch          # requiere internet
    GENOMIA_ALLOW_TEST_DATA_WRITES=1 python -m scripts.build_test_data load [--chr22] [--reset]
    GENOMIA_ALLOW_TEST_DATA_WRITES=1 python -m scripts.build_test_data reset

Paso ``fetch``
    Descarga desde la API Variation de NCBI un conjunto curado de variantes
    reales (dbSNP), guarda el JSON crudo en ``data/dbsnp/`` (no versionado) y
    escribe un resumen compacto en ``seeds/curated_variants.json``
    (versionado). Así el paso ``load`` funciona sin internet.

IMPORTANTE: son datos de prueba. No deben cargarse en la base oficial de
GenomIA; en el clúster solo van en la base de prueba propia que crea
``scripts/base_prueba.sh``. ``load`` y
``reset`` solo escriben con GENOMIA_ALLOW_TEST_DATA_WRITES=1 y si la base no
tiene releases oficiales; el resto de los comandos usa conexiones de solo
lectura.

Paso ``load``
    Inserta en la base GenomIA:
    - Datos REALES de dbSNP/ClinVar: identificador rsID, ubicación GRCh38,
      alelos, gen, consecuencia, significancia clínica, condiciones y
      frecuencias de estudios externos (1000 Genomes, gnomAD, etc.).
    - Datos SINTÉTICOS: cohortes chilenas ficticias (SYN_CHL_*) con
      frecuencias generadas de forma determinista a partir de las
      frecuencias globales. Su nombre, descripción y metadatos indican que
      son sintéticas. NO representan a la población chilena.
    - Opcionalmente (``--chr22``) las 10.000 variantes de
      ``data/documents.jsonl`` para pruebas de volumen.

    Todos los identificadores son UUID deterministas (uuid5) y cada INSERT
    usa ``ON CONFLICT DO NOTHING``: el script puede ejecutarse varias veces.
    ``reset`` elimina solo las filas creadas por este script.
"""

import argparse
import json
import random
import sys
import time
import uuid
from collections import Counter
from pathlib import Path

import psycopg
import requests

from config import DATABASE_URL, DB_CONNECT_TIMEOUT
from data_guard import release_names, write_refusal


ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "dbsnp"
CURATED_FILE = ROOT / "seeds" / "curated_variants.json"
CHR22_FILE = ROOT / "data" / "documents.jsonl"

REFSNP_URL = "https://api.ncbi.nlm.nih.gov/variation/v0/refsnp/{number}"
REQUEST_TIMEOUT = 30
REQUEST_PAUSE_SECONDS = 1.0  # NCBI pide no superar ~1 solicitud por segundo.

DATASET = "genomia-rag-test-data"
DATASET_CHR22 = "genomia-rag-test-data-chr22"
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://genomia.cl/rag-test-data")


# Variantes curadas: conocidas, con literatura abundante y con distintos tipos
# de consecuencia, significancia clínica, cromosomas (incluye X y MT) e indels.
CURATED_RSIDS = {
    # Lípidos y riesgo cardiovascular
    "rs328": "LPL S474* (S447X), protectora",
    "rs268": "LPL N318S (N291S)",
    "rs1801177": "LPL D36N",
    "rs429358": "APOE, define ε4",
    "rs7412": "APOE, define ε2",
    "rs5742904": "APOB R3527Q, hipercolesterolemia familiar",
    "rs11591147": "PCSK9 R46L, pérdida de función",
    "rs688": "LDLR, sinónima",
    "rs708272": "CETP TaqIB",
    "rs1333049": "9p21 (CDKN2B-AS1), enfermedad coronaria",
    "rs10757278": "9p21 (CDKN2B-AS1)",
    # Metabolismo, obesidad y diabetes tipo 2
    "rs9939609": "FTO, obesidad",
    "rs1421085": "FTO, obesidad",
    "rs17782313": "MC4R, obesidad",
    "rs7903146": "TCF7L2, diabetes tipo 2",
    "rs13342232": "SLC16A11, diabetes tipo 2 en latinoamericanos",
    "rs1801282": "PPARG P12A",
    "rs5219": "KCNJ11 E23K",
    "rs738409": "PNPLA3 I148M, hígado graso",
    "rs58542926": "TM6SF2 E167K, hígado graso",
    # Hemostasia, hierro y otras monogénicas
    "rs6025": "F5 Leiden",
    "rs1799963": "F2 G20210A",
    "rs1801133": "MTHFR C677T",
    "rs1801131": "MTHFR A1298C",
    "rs1800562": "HFE C282Y, hemocromatosis",
    "rs1799945": "HFE H63D",
    "rs113993960": "CFTR F508del (indel)",
    "rs75527207": "CFTR G551D",
    "rs334": "HBB E6V, anemia falciforme",
    "rs28929474": "SERPINA1 Z",
    "rs17580": "SERPINA1 S",
    "rs1050828": "G6PD A- (cromosoma X)",
    "rs199474657": "MT-TL1 m.3243A>G, MELAS (mitocondrial)",
    # Cáncer hereditario
    "rs80357906": "BRCA1 5382insC (indel)",
    "rs80357713": "BRCA1, indel patogénico; dbSNP fusionó este rsID en otro",
    "rs1799966": "BRCA1 S1613G",
    "rs80359550": "BRCA2 6174delT (indel)",
    "rs144848": "BRCA2 N372H",
    "rs1042522": "TP53 P72R",
    # Farmacogenética
    "rs4244285": "CYP2C19*2",
    "rs4986893": "CYP2C19*3",
    "rs12248560": "CYP2C19*17",
    "rs1799853": "CYP2C9*2",
    "rs1057910": "CYP2C9*3",
    "rs9923231": "VKORC1, warfarina",
    "rs4149056": "SLCO1B1, estatinas",
    "rs3918290": "DPYD*2A, fluoropirimidinas",
    "rs1800462": "TPMT*2, tiopurinas",
    "rs2231142": "ABCG2 Q141K, gota y rosuvastatina",
    # Rasgos y otros
    "rs4988235": "MCM6/LCT, persistencia de lactasa",
    "rs671": "ALDH2*2, metabolismo del alcohol",
    "rs1229984": "ADH1B",
    "rs12913832": "HERC2/OCA2, color de ojos",
    "rs1815739": "ACTN3 R577X",
    "rs4680": "COMT V158M",
    "rs6265": "BDNF V66M",
    "rs1799971": "OPRM1 N40D",
}

# Huecos intencionales para probar la abstención (precisión de rechazo).
NO_SYNTHETIC_FREQUENCIES = {"rs199474657", "rs80357906", "rs3918290", "rs75527207"}
MISSING_REGIONS = {
    "rs1815739": {"SYN_CHL_NORTE"},
    "rs671": {"SYN_CHL_SUR"},
    "rs4680": {"SYN_CHL_NORTE", "SYN_CHL_CENTRO"},
}

# Estudios de dbSNP que se cargan como poblaciones externas.
EXTERNAL_STUDIES = {
    "1000Genomes": ("1000G", "1000 Genomes (global)", "Global"),
    "GnomAD_genomes": ("GNOMAD_GENOMES", "gnomAD genomas (global)", "Global"),
    "TOPMED": ("TOPMED", "TOPMed (Estados Unidos)", "Estados Unidos"),
    "PAGE_STUDY": ("PAGE", "PAGE Study (multiétnico, Estados Unidos)", "Estados Unidos"),
    "KOREAN": ("KOREAN", "Korean Reference Genome Database", "Corea del Sur"),
}

# Cohortes sintéticas: (código, nombre, región, individuos, enmascarada).
SYNTHETIC_REGIONS = [
    ("SYN_CHL_NORTE", "Cohorte chilena sintética - Norte", "Norte de Chile (sintético)", 150),
    ("SYN_CHL_CENTRO", "Cohorte chilena sintética - Centro", "Centro de Chile (sintético)", 400),
    ("SYN_CHL_SUR", "Cohorte chilena sintética - Sur", "Sur de Chile (sintético)", 220),
]
SYNTHETIC_TOTAL = ("SYN_CHL", "Cohorte chilena sintética - Total", "Chile (sintético)")
SYNTHETIC_MASKED = (
    "SYN_CHL_ENMASCARADA",
    "Cohorte chilena sintética enmascarada",
    "Chile (sintético)",
    80,
)
SYNTHETIC_SOURCE = ("SyntheticGenomIA", "1.0")

RELEASE = {
    "name": "genomia-datos-prueba-rag",
    "version": "1.0",
    "description": (
        "Datos de prueba del asistente RAG. Identidades, ubicaciones, anotaciones "
        "y frecuencias externas provienen de dbSNP/ClinVar. Las frecuencias de "
        "las poblaciones SYN_CHL_* son sintéticas y no representan a la "
        "población chilena."
    ),
}

# Consecuencias de más a menos severas (términos Sequence Ontology de dbSNP).
CONSEQUENCE_SEVERITY = [
    "transcript_ablation", "splice_acceptor_variant", "splice_donor_variant",
    "stop_gained", "frameshift_variant", "stop_lost", "start_lost",
    "inframe_insertion", "inframe_deletion", "inframe_indel", "missense_variant",
    "protein_altering_variant", "splice_region_variant", "synonymous_variant",
    "stop_retained_variant", "coding_sequence_variant", "5_prime_UTR_variant",
    "3_prime_UTR_variant", "non_coding_transcript_exon_variant",
    "non_coding_transcript_variant", "intron_variant",
    "genic_upstream_transcript_variant", "upstream_transcript_variant",
    "2KB_upstream_variant", "500B_downstream_variant",
    "genic_downstream_transcript_variant", "downstream_transcript_variant",
]

REVIEW_STATUS_RANK = [
    "practice_guideline", "reviewed_by_expert_panel",
    "criteria_provided_multiple_submitters_no_conflicts",
    "criteria_provided_conflicting_interpretations",
    "criteria_provided_single_submitter", "no_assertion_criteria_provided",
    "no_assertion_provided", "no_interpretation_for_the_single_variant",
]

UNINFORMATIVE_CONDITIONS = {"not provided", "not specified", "see cases"}
UNINFORMATIVE_SIGNIFICANCES = {
    "not-provided", "other", "no-classifications-from-unflagged-records",
}


def make_id(*parts):
    return uuid.uuid5(NAMESPACE, ":".join(str(part) for part in parts))


# ---------------------------------------------------------------------------
# fetch: descarga y resumen de dbSNP
# ---------------------------------------------------------------------------

def download_refsnp(rs_id, force=False):
    """Descarga el JSON de dbSNP (o lo lee de la caché local)."""

    path = RAW_DIR / f"{rs_id}.json"
    if path.exists() and not force:
        return json.loads(path.read_text())

    response = requests.get(
        REFSNP_URL.format(number=rs_id[2:]),
        headers={"User-Agent": "GenomIA-RAG/1.0"},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(response.text)
    time.sleep(REQUEST_PAUSE_SECONDS)
    return response.json()


def chromosome_from_seq_id(seq_id):
    """NC_000008.11 -> 8, NC_000023 -> X, NC_000024 -> Y, NC_012920 -> MT."""

    if seq_id.startswith("NC_012920"):
        return "MT"
    number = int(seq_id.split("_")[1].split(".")[0])
    return {23: "X", 24: "Y"}.get(number, str(number))


def grch38_placement(psd):
    for placement in psd["placements_with_allele"]:
        for trait in placement["placement_annot"].get("seq_id_traits_by_assembly", []):
            if (
                trait.get("assembly_name", "").startswith("GRCh38")
                and trait.get("is_chromosome")
                and trait.get("is_top_level")
            ):
                return placement, trait["assembly_name"]
    # Mitocondria: dbSNP la ubica en NC_012920 sin rasgo "is_top_level".
    for placement in psd["placements_with_allele"]:
        if placement["seq_id"].startswith("NC_012920"):
            return placement, "GRCh38"
    return None, None


def severity(term):
    try:
        return CONSEQUENCE_SEVERITY.index(term)
    except ValueError:
        return len(CONSEQUENCE_SEVERITY)


def gene_annotations(allele_annotation, mane_ids):
    """Gen, transcrito y consecuencia más severa por gen para un alelo."""

    genes = []
    for assembly in allele_annotation.get("assembly_annotation", [])[:1]:
        for gene in assembly.get("genes", []):
            best = None
            for rna in gene.get("rnas", []):
                protein = rna.get("protein") or {}
                terms = [so["name"] for so in protein.get("sequence_ontology", [])]
                terms += [so["name"] for so in rna.get("sequence_ontology", [])]
                if not terms:
                    continue
                term = min(terms, key=severity)
                is_mane = rna.get("id") in mane_ids
                rank = (severity(term), not is_mane)
                if best is None or rank < best[0]:
                    spdi = (protein.get("variant") or {}).get("spdi") or {}
                    protein_change = None
                    if spdi and len(spdi.get("deleted_sequence", "")) == 1 \
                            and len(spdi.get("inserted_sequence", "")) == 1:
                        protein_change = (
                            f"p.{spdi['deleted_sequence']}{spdi['position'] + 1}"
                            f"{spdi['inserted_sequence']}"
                        )
                    best = (rank, {
                        "symbol": gene["locus"],
                        "transcript": rna.get("id"),
                        "consequence": term,
                        "hgvs_c": rna.get("hgvs"),
                        "protein_change": protein_change,
                    })
            # Genes sin consecuencia (p. ej., vecinos en el ADN mitocondrial)
            # se omiten para no atribuir la variante a un gen incorrecto.
            if best:
                genes.append(best[1])
    return genes


def clinvar_summary(allele_annotation):
    records = allele_annotation.get("clinical", [])
    if not records:
        return None

    significances = Counter()
    conditions = []
    accessions = []
    review = []
    for record in records:
        significances.update(
            name for name in record.get("clinical_significances", [])
            if name not in UNINFORMATIVE_SIGNIFICANCES
        )
        for name in record.get("disease_names", []):
            if name.lower() not in UNINFORMATIVE_CONDITIONS and name not in conditions:
                conditions.append(name)
        accessions.append(record.get("accession_version"))
        review.append(record.get("review_status"))

    def review_rank(status):
        return REVIEW_STATUS_RANK.index(status) if status in REVIEW_STATUS_RANK else 99

    return {
        "significances": [name for name, _ in significances.most_common()],
        "conditions": conditions[:8],
        "rcv_accessions": [acc for acc in accessions if acc][:20],
        "best_review_status": min(review, key=review_rank) if review else None,
    }


def summarize_refsnp(rs_id, data):
    """Convierte el JSON de dbSNP en un registro compacto para ``load``."""

    psd = data.get("primary_snapshot_data")
    if psd is None:
        raise ValueError(f"{rs_id} no tiene datos primarios (¿fusionado o retirado?).")

    placement, assembly = grch38_placement(psd)
    if placement is None:
        raise ValueError(f"{rs_id} no tiene ubicación GRCh38 en un cromosoma.")

    mane_ids = set(data.get("mane_select_ids", []))
    alleles = []
    reference = None

    for index, allele in enumerate(placement["alleles"]):
        spdi = allele["allele"]["spdi"]
        deleted, inserted = spdi["deleted_sequence"], spdi["inserted_sequence"]
        if deleted == inserted:
            reference = deleted
            continue

        annotation = psd["allele_annotations"][index]
        start = spdi["position"] + 1
        alleles.append({
            "ref": deleted or "-",
            "alt": inserted or "-",
            "start": start,
            "end": start + max(len(deleted), 1) - 1,
            "hgvs_g": allele.get("hgvs"),
            "genes": gene_annotations(annotation, mane_ids),
            "clinvar": clinvar_summary(annotation),
            "frequencies": [
                {
                    "study": frequency["study_name"],
                    "study_version": frequency.get("study_version"),
                    "allele_count": frequency["allele_count"],
                    "total_count": frequency["total_count"],
                }
                for frequency in annotation.get("frequency", [])
                if frequency["observation"]["inserted_sequence"] == inserted
                and frequency.get("total_count")
            ],
        })

    variant_type = psd.get("variant_type", "").lower()
    return {
        "rs_id": rs_id,
        "description": CURATED_RSIDS.get(rs_id),
        "dbsnp_build": data.get("last_update_build_id"),
        "variant_type": {"snv": "SNV", "mnv": "MNV"}.get(variant_type, "indel"),
        "assembly": assembly,
        "chromosome": chromosome_from_seq_id(placement["seq_id"]),
        "reference_allele": reference,
        "alleles": alleles,
        "pubmed_citation_count": len(data.get("citations", [])),
        "pubmed_citations": data.get("citations", [])[:20],
    }


def resolve_merges(rs_id, data, force=False):
    """Sigue las fusiones de dbSNP hasta el rsID vigente.

    Devuelve (rsID vigente, JSON vigente, rsIDs fusionados en el camino).
    """

    merged_from = []
    while "primary_snapshot_data" not in data:
        targets = (data.get("merged_snapshot_data") or {}).get("merged_into") or []
        if not targets:
            break
        merged_from.append(rs_id)
        rs_id = f"rs{targets[0]}"
        data = download_refsnp(rs_id, force=force)
    return rs_id, data, merged_from


def command_fetch(args):
    records = []
    failures = []
    for curated_id in CURATED_RSIDS:
        try:
            data = download_refsnp(curated_id, force=args.force)
            rs_id, data, merged_from = resolve_merges(curated_id, data, args.force)
            record = summarize_refsnp(rs_id, data)
            record["description"] = CURATED_RSIDS[curated_id]
            record["merged_from"] = merged_from
            records.append(record)
            suffix = f" (fusionado desde {', '.join(merged_from)})" if merged_from else ""
            print(f"✓ {rs_id}{suffix}")
        except (requests.RequestException, ValueError, KeyError, IndexError) as error:
            failures.append(curated_id)
            print(f"✗ {curated_id}: {error}", file=sys.stderr)

    CURATED_FILE.parent.mkdir(parents=True, exist_ok=True)
    CURATED_FILE.write_text(json.dumps(records, ensure_ascii=False, indent=1) + "\n")
    print(f"\n{len(records)} variantes guardadas en {CURATED_FILE.relative_to(ROOT)}")
    if failures:
        print(f"Fallaron: {', '.join(failures)}", file=sys.stderr)


# ---------------------------------------------------------------------------
# load: inserción en GenomIA
# ---------------------------------------------------------------------------

def reference_frequency(allele):
    """Frecuencia global de referencia para generar las sintéticas."""

    by_study = {f["study"]: f for f in allele["frequencies"]}
    for study in ("GnomAD_genomes", "1000Genomes", "TOPMED"):
        if study in by_study:
            data = by_study[study]
            return data["allele_count"] / data["total_count"]
    return None


def canonical_allele(record):
    """Alelo alternativo más frecuente (o el primero si no hay frecuencias)."""

    return max(
        record["alleles"],
        key=lambda allele: (reference_frequency(allele) or 0, allele["clinvar"] is not None),
    )


def synthetic_counts(rs_id, alt, code, individuals, base_frequency):
    """Genera conteos sintéticos deterministas para una cohorte.

    La frecuencia de la cohorte se obtiene perturbando la frecuencia global
    (factor log-normal) y luego se simula el muestreo de alelos. La semilla
    depende de la variante, el alelo y la cohorte: el resultado es siempre el
    mismo.
    """

    rng = random.Random(f"{rs_id}:{alt}:{code}")
    frequency = min(max(base_frequency * rng.lognormvariate(0, 0.35), 0.0), 0.95)
    allele_number = 2 * individuals
    allele_count = sum(rng.random() < frequency for _ in range(allele_number))

    observed = allele_count / allele_number
    homozygotes = min(round(individuals * observed ** 2), allele_count // 2)
    heterozygotes = allele_count - 2 * homozygotes
    return {
        "allele_count": allele_count,
        "allele_number": allele_number,
        "sample_count": individuals,
        "homozygote_count": homozygotes,
        "heterozygote_count": heterozygotes,
    }


def frequency_row(variant_id, population_id, allele, source, counts, release_id, metadata):
    source_name, source_version = source
    return {
        "frequency_id": make_id("frequency", variant_id, population_id, source_name, allele),
        "release_id": release_id,
        "variant_id": variant_id,
        "population_id": population_id,
        "source_name": source_name,
        "source_version": source_version,
        "allele": allele,
        "allele_count": counts["allele_count"],
        "allele_number": counts["allele_number"],
        "allele_frequency": (
            counts["allele_count"] / counts["allele_number"] if counts["allele_number"] else None
        ),
        "homozygote_count": counts.get("homozygote_count"),
        "heterozygote_count": counts.get("heterozygote_count"),
        "sample_count": counts.get("sample_count"),
        "quality_flags": json.dumps(metadata),
    }


def build_rows(records, release_id, populations):
    """Transforma los registros curados en filas por tabla."""

    rows = {name: [] for name in (
        "variant", "variant_placement", "external_identifier",
        "variant_annotation", "release_variant", "allele_frequency",
    )}

    for record in records:
        if not record["alleles"]:
            continue

        rs_id = record["rs_id"]
        variant_id = make_id("variant", rs_id)
        build = f"b{record['dbsnp_build']}"
        canonical = canonical_allele(record)
        gene = canonical["genes"][0] if canonical["genes"] else None

        if gene and gene.get("hgvs_c"):
            name = f"{gene['symbol']} {gene['hgvs_c'].split(':', 1)[1]}"
            if gene.get("protein_change"):
                name += f" ({gene['protein_change']})"
        else:
            name = canonical["hgvs_g"] or rs_id

        rows["variant"].append({
            "variant_id": variant_id,
            "variant_type": record["variant_type"],
            "canonical_name": name[:255],
            "metadata": json.dumps({
                "dataset": DATASET,
                "origin": "dbSNP",
                "description": record["description"],
                "pubmed_citation_count": record["pubmed_citation_count"],
                "pubmed_citations": record["pubmed_citations"],
            }, ensure_ascii=False),
        })
        primary_identifier_id = make_id("identifier", rs_id)
        rows["external_identifier"].append({
            "external_identifier_id": primary_identifier_id,
            "variant_id": variant_id,
            "replaced_by_identifier_id": None,
            "namespace": "dbSNP",
            "accession": rs_id,
            "version": build,
            "status": "active",
            "source_release": f"dbSNP {build}",
            "is_primary": True,
        })
        # rsIDs antiguos que dbSNP fusionó en el vigente.
        for old_rs_id in record.get("merged_from", []):
            rows["external_identifier"].append({
                "external_identifier_id": make_id("identifier", old_rs_id),
                "variant_id": variant_id,
                "replaced_by_identifier_id": primary_identifier_id,
                "namespace": "dbSNP",
                "accession": old_rs_id,
                "version": build,
                "status": "merged",
                "source_release": f"dbSNP {build}",
                "is_primary": False,
            })

        canonical_placement_id = None
        for allele in record["alleles"]:
            placement_id = make_id("placement", rs_id, allele["alt"])
            is_canonical = allele is canonical
            if is_canonical:
                canonical_placement_id = placement_id
            rows["variant_placement"].append({
                "placement_id": placement_id,
                "variant_id": variant_id,
                "reference_assembly": record["assembly"],
                "contig": record["chromosome"],
                "start_pos": allele["start"],
                "end_pos": allele["end"],
                "reference_allele": allele["ref"],
                "alternate_allele": allele["alt"],
                "is_canonical": is_canonical,
                "metadata": json.dumps({"dataset": DATASET, "hgvs_g": allele["hgvs_g"]}),
            })

            for gene_data in allele["genes"]:
                rows["variant_annotation"].append({
                    "annotation_id": make_id("annotation", rs_id, allele["alt"], gene_data["symbol"]),
                    "variant_id": variant_id,
                    "placement_id": placement_id,
                    "source_name": "dbSNP",
                    "source_version": build,
                    "annotation_type": "functional_consequence",
                    "gene_symbol": gene_data["symbol"],
                    "transcript_id": gene_data["transcript"],
                    "consequence": gene_data["consequence"],
                    "clinical_significance": None,
                    "evidence_level": None,
                    "citation_id": None,
                    "payload": json.dumps({
                        "dataset": DATASET,
                        "allele": allele["alt"],
                        "hgvs": gene_data["hgvs_c"],
                        "protein_change": gene_data["protein_change"],
                    }),
                })

            clinvar = allele["clinvar"]
            if clinvar:
                rows["variant_annotation"].append({
                    "annotation_id": make_id("annotation", rs_id, allele["alt"], "ClinVar"),
                    "variant_id": variant_id,
                    "placement_id": placement_id,
                    "source_name": "ClinVar (vía dbSNP)",
                    "source_version": build,
                    "annotation_type": "clinical_significance",
                    "gene_symbol": allele["genes"][0]["symbol"] if allele["genes"] else None,
                    "transcript_id": None,
                    "consequence": None,
                    "clinical_significance": "; ".join(clinvar["significances"][:3])[:128] or None,
                    "evidence_level": (clinvar["best_review_status"] or "")[:64] or None,
                    "citation_id": clinvar["rcv_accessions"][0] if clinvar["rcv_accessions"] else None,
                    "payload": json.dumps({
                        "dataset": DATASET,
                        "allele": allele["alt"],
                        "conditions": clinvar["conditions"],
                        "rcv_accessions": clinvar["rcv_accessions"],
                    }, ensure_ascii=False),
                })

            # Frecuencias externas reales (dbSNP).
            for frequency in allele["frequencies"]:
                study = EXTERNAL_STUDIES.get(frequency["study"])
                if not study:
                    continue
                rows["allele_frequency"].append(frequency_row(
                    variant_id, populations[study[0]], allele["alt"],
                    (frequency["study"], f"dbSNP {build}"),
                    {"allele_count": frequency["allele_count"],
                     "allele_number": frequency["total_count"]},
                    None,
                    {"dataset": DATASET, "origin": "dbSNP", "study_version": frequency["study_version"]},
                ))

        rows["release_variant"].append({
            "release_id": release_id,
            "variant_id": variant_id,
            "placement_id": canonical_placement_id,
        })

        # Frecuencias sintéticas de cohortes chilenas ficticias.
        base = reference_frequency(canonical)
        if rs_id in NO_SYNTHETIC_FREQUENCIES or base is None:
            continue

        flags = {"dataset": DATASET, "synthetic": True}
        missing = MISSING_REGIONS.get(rs_id, set())
        totals = Counter()
        regions_included = []
        for code, _, _, individuals in SYNTHETIC_REGIONS:
            if code in missing:
                continue
            counts = synthetic_counts(rs_id, canonical["alt"], code, individuals, base)
            totals.update(counts)
            regions_included.append(code)
            rows["allele_frequency"].append(frequency_row(
                variant_id, populations[code], canonical["alt"], SYNTHETIC_SOURCE,
                counts, release_id, flags,
            ))

        rows["allele_frequency"].append(frequency_row(
            variant_id, populations[SYNTHETIC_TOTAL[0]], canonical["alt"], SYNTHETIC_SOURCE,
            totals, release_id, {**flags, "aggregated_regions": regions_included},
        ))

        code, _, _, individuals = SYNTHETIC_MASKED
        rows["allele_frequency"].append(frequency_row(
            variant_id, populations[code], canonical["alt"], SYNTHETIC_SOURCE,
            synthetic_counts(rs_id, canonical["alt"], code, individuals, base),
            release_id, flags,
        ))

    return rows


def chr22_rows(release_id, path):
    """Filas para las variantes de ``data/documents.jsonl`` (volumen)."""

    rows = {name: [] for name in (
        "variant", "variant_placement", "external_identifier",
        "variant_annotation", "release_variant",
    )}

    with open(path, encoding="utf-8") as documents:
        for line in documents:
            document = json.loads(line)
            rs_id = f"rs{document['rs_id']}"
            variant_id = make_id("variant", rs_id)
            reference, *alternates = document["alleles"]
            is_snv = all(len(allele) == 1 for allele in document["alleles"])

            rows["variant"].append({
                "variant_id": variant_id,
                "variant_type": "SNV" if is_snv else "indel",
                "canonical_name": rs_id,
                "metadata": json.dumps({"dataset": DATASET_CHR22, "origin": "dbSNP"}),
            })
            rows["external_identifier"].append({
                "external_identifier_id": make_id("identifier", rs_id),
                "variant_id": variant_id,
                "replaced_by_identifier_id": None,
                "namespace": "dbSNP",
                "accession": rs_id,
                "version": "chr22-sample",
                "status": "active",
                "source_release": "dbSNP refsnp-chr22",
                "is_primary": True,
            })

            canonical_placement_id = None
            for index, alternate in enumerate(alternates):
                placement_id = make_id("placement", rs_id, alternate)
                canonical_placement_id = canonical_placement_id or placement_id
                rows["variant_placement"].append({
                    "placement_id": placement_id,
                    "variant_id": variant_id,
                    "reference_assembly": document["assembly"],
                    "contig": document["chromosome"],
                    "start_pos": document["position"],
                    "end_pos": document["position"] + max(len(reference), 1) - 1,
                    "reference_allele": reference or "-",
                    "alternate_allele": alternate or "-",
                    "is_canonical": index == 0,
                    "metadata": json.dumps({"dataset": DATASET_CHR22}),
                })

            for gene in filter(None, (document.get("gene") or "").split(", ")):
                rows["variant_annotation"].append({
                    "annotation_id": make_id("annotation", rs_id, "gene", gene),
                    "variant_id": variant_id,
                    "placement_id": None,
                    "source_name": "dbSNP",
                    "source_version": "refsnp-chr22",
                    "annotation_type": "gene_mapping",
                    "gene_symbol": gene,
                    "transcript_id": None,
                    "consequence": None,
                    "clinical_significance": None,
                    "evidence_level": None,
                    "citation_id": None,
                    "payload": json.dumps({"dataset": DATASET_CHR22}),
                })

            rows["release_variant"].append({
                "release_id": release_id,
                "variant_id": variant_id,
                "placement_id": canonical_placement_id,
            })

    return rows


def population_rows():
    rows = []
    for study, (code, name, region) in EXTERNAL_STUDIES.items():
        rows.append({
            "population_id": make_id("population", code), "parent_population_id": None,
            "code": code, "name": name,
            "description": f"Frecuencias del estudio {study} informadas por dbSNP.",
            "geographic_region": region, "is_internal": False, "is_masked": False,
            "metadata": json.dumps({"dataset": DATASET, "origin": "dbSNP", "study": study}),
        })

    total_code, total_name, total_region = SYNTHETIC_TOTAL
    total_id = make_id("population", total_code)
    synthetic = {"dataset": DATASET, "synthetic": True}
    rows.append({
        "population_id": total_id, "parent_population_id": None,
        "code": total_code, "name": total_name,
        "description": "Cohorte ficticia para pruebas: suma de las cohortes regionales sintéticas.",
        "geographic_region": total_region, "is_internal": True, "is_masked": False,
        "metadata": json.dumps(synthetic),
    })
    for code, name, region, individuals in SYNTHETIC_REGIONS:
        rows.append({
            "population_id": make_id("population", code), "parent_population_id": total_id,
            "code": code, "name": name,
            "description": f"Cohorte ficticia para pruebas ({individuals} individuos).",
            "geographic_region": region, "is_internal": True, "is_masked": False,
            "metadata": json.dumps(synthetic),
        })

    code, name, region, individuals = SYNTHETIC_MASKED
    rows.append({
        "population_id": make_id("population", code), "parent_population_id": None,
        "code": code, "name": name,
        "description": f"Cohorte ficticia enmascarada para probar avisos de privacidad ({individuals} individuos).",
        "geographic_region": region, "is_internal": True, "is_masked": True,
        "metadata": json.dumps(synthetic),
    })
    return rows


def insert_rows(cur, table, rows, conflict):
    if not rows:
        return 0
    columns = list(rows[0])
    sql = (
        f"INSERT INTO {table} ({', '.join(columns)}) "
        f"VALUES ({', '.join(f'%({column})s' for column in columns)}) "
        f"ON CONFLICT ({conflict}) DO NOTHING"
    )
    cur.executemany(sql, rows)
    return len(rows)


TABLE_ORDER = [
    ("variant", "variant_id"),
    ("external_identifier", "external_identifier_id"),
    ("variant_placement", "placement_id"),
    ("variant_annotation", "annotation_id"),
    ("release_variant", "release_id, variant_id"),
    ("allele_frequency", "frequency_id"),
]


def connect(write=False):
    """Conexión de solo lectura salvo que se pida escribir (load y reset)."""

    conn = psycopg.connect(DATABASE_URL, connect_timeout=DB_CONNECT_TIMEOUT)
    conn.read_only = not write
    return conn


def delete_dataset(cur):
    """Elimina solo las filas creadas por este script."""

    datasets = [DATASET, DATASET_CHR22]
    cur.execute(
        "CREATE TEMP TABLE tmp_variants ON COMMIT DROP AS "
        "SELECT variant_id FROM variant WHERE metadata->>'dataset' = ANY(%s)",
        (datasets,),
    )
    cur.execute(
        "CREATE TEMP TABLE tmp_populations ON COMMIT DROP AS "
        "SELECT population_id FROM population WHERE metadata->>'dataset' = ANY(%s)",
        (datasets,),
    )
    cur.execute(
        "DELETE FROM allele_frequency WHERE variant_id IN (SELECT variant_id FROM tmp_variants) "
        "OR population_id IN (SELECT population_id FROM tmp_populations)"
    )
    for table in ("variant_annotation", "release_variant", "external_identifier", "variant_placement"):
        cur.execute(f"DELETE FROM {table} WHERE variant_id IN (SELECT variant_id FROM tmp_variants)")
    cur.execute("DELETE FROM variant WHERE variant_id IN (SELECT variant_id FROM tmp_variants)")
    cur.execute("UPDATE population SET parent_population_id = NULL "
                "WHERE population_id IN (SELECT population_id FROM tmp_populations)")
    cur.execute("DELETE FROM population WHERE population_id IN (SELECT population_id FROM tmp_populations)")
    cur.execute("DELETE FROM data_release WHERE name = %s AND version = %s",
                (RELEASE["name"], RELEASE["version"]))


def command_reset(args):
    with connect(write=True) as conn, conn.cursor() as cur:
        refuse_official_database(conn)
        delete_dataset(cur)
    print("Datos de prueba eliminados.")


def refuse_official_database(conn):
    """Detiene el comando si no está autorizado a escribir en esta base.

    Los datos de prueba solo sirven para desarrollo local: la base oficial no
    se modifica nunca, ni siquiera si está vacía (ver data_guard.write_refusal).
    """

    reason = write_refusal(release_names(conn))
    if reason:
        sys.exit(reason)


def command_load(args):
    if not CURATED_FILE.exists():
        sys.exit(f"No existe {CURATED_FILE}. Ejecuta primero el paso 'fetch'.")

    records = json.loads(CURATED_FILE.read_text())
    release_id = make_id("release", RELEASE["name"], RELEASE["version"])
    populations = {row["code"]: row["population_id"] for row in population_rows()}

    with connect(write=True) as conn, conn.cursor() as cur:
        refuse_official_database(conn)
        if args.reset:
            delete_dataset(cur)

        cur.execute(
            "INSERT INTO data_release (release_id, name, version, status, reference_assembly, description) "
            "VALUES (%s, %s, %s, 'published', 'GRCh38', %s) ON CONFLICT (release_id) DO NOTHING",
            (release_id, RELEASE["name"], RELEASE["version"], RELEASE["description"]),
        )
        insert_rows(cur, "population", population_rows(), "population_id")

        batches = [build_rows(records, release_id, populations)]
        if args.chr22:
            if not CHR22_FILE.exists():
                sys.exit(
                    f"No existe {CHR22_FILE}. Lo generaba extract_dbsnp.py "
                    "(git show 9d2f9e5:extract_dbsnp.py); o quita --chr22."
                )
            batches.append(chr22_rows(release_id, CHR22_FILE))

        for rows in batches:
            for table, conflict in TABLE_ORDER:
                insert_rows(cur, table, rows.get(table, []), conflict)

    print_summary()


def print_summary():
    """Resumen de la base, útil para la caracterización (Etapa 1)."""

    queries = {
        "Variantes": "SELECT count(*) FROM variant",
        "Ubicaciones": "SELECT count(*) FROM variant_placement",
        "Anotaciones": "SELECT count(*) FROM variant_annotation",
        "Anotaciones ClinVar": "SELECT count(*) FROM variant_annotation WHERE annotation_type = 'clinical_significance'",
        "Genes distintos": "SELECT count(DISTINCT gene_symbol) FROM variant_annotation",
        "Poblaciones": "SELECT count(*) FROM population",
        "Frecuencias": "SELECT count(*) FROM allele_frequency",
        "Frecuencias sintéticas": "SELECT count(*) FROM allele_frequency WHERE source_name = 'SyntheticGenomIA'",
        "Variantes curadas sin frecuencia chilena sintética": (
            "SELECT count(*) FROM variant v WHERE v.metadata->>'dataset' = %(dataset)s "
            "AND NOT EXISTS (SELECT 1 FROM allele_frequency af WHERE af.variant_id = v.variant_id "
            "AND af.source_name = 'SyntheticGenomIA')"
        ),
    }
    with connect() as conn, conn.cursor() as cur:
        print("\nResumen de la base GenomIA")
        for label, sql in queries.items():
            cur.execute(sql, {"dataset": DATASET})
            print(f"  {label}: {cur.fetchone()[0]:,}")
        cur.execute(
            "SELECT contig, count(DISTINCT variant_id) FROM variant_placement "
            "GROUP BY contig ORDER BY count(DISTINCT variant_id) DESC"
        )
        print("  Variantes por cromosoma: " + ", ".join(f"{c}={n}" for c, n in cur.fetchall()))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)

    fetch = commands.add_parser("fetch", help="Descarga variantes curadas desde dbSNP.")
    fetch.add_argument("--force", action="store_true", help="Ignora la caché local.")
    fetch.set_defaults(handler=command_fetch)

    load = commands.add_parser("load", help="Carga los datos de prueba en GenomIA.")
    load.add_argument("--chr22", action="store_true", help="Agrega las 10.000 variantes de chr22.")
    load.add_argument("--reset", action="store_true", help="Elimina antes los datos de prueba.")
    load.set_defaults(handler=command_load)

    reset = commands.add_parser("reset", help="Elimina los datos creados por este script.")
    reset.set_defaults(handler=command_reset)

    summary = commands.add_parser("summary", help="Muestra un resumen de la base.")
    summary.set_defaults(handler=lambda args: print_summary())

    args = parser.parse_args()
    args.handler(args)


if __name__ == "__main__":
    main()
