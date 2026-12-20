"""Chequeo del entorno antes de usar el asistente en el clúster.

Uso (desde la raíz del proyecto, con las variables de .env cargadas):

    python -m scripts.check_cluster              # chequeo completo
    python -m scripts.check_cluster --sin-llm    # sin generar texto con Ollama
    python -m scripts.check_cluster --pregunta "¿Qué sabes de rs671?"
    python -m scripts.check_cluster --base-prueba   # con la base de scripts/base_prueba.sh

Solo lee la base, con una conexión de solo lectura: no escribe ni carga nada.
Comprueba:

1. Ollama: servidor activo, modelos descargados, una generación corta y si el
   modelo quedó en la GPU.
2. PostgreSQL: conexión, tablas que usa el asistente, releases publicados y
   ausencia de releases de prueba.
3. Cobertura del glosario de Sequence Ontology sobre las consecuencias de la
   base.
4. Cada herramienta con una variante, un gen y dos poblaciones tomados de la
   propia base (no asume identificadores fijos).
5. Acceso a PubMed (los nodos de cómputo pueden no tener internet).
6. Opcional: una pregunta completa de punta a punta.

Termina con código 1 si algún chequeo obligatorio falla.
"""

import argparse
import sys
import time

import psycopg
import requests

import rag
from config import (
    EMBEDDING_MODEL, EXTRACTION_MODEL, LLM_MODEL, OLLAMA_BASE_URL, OLLAMA_NUM_CTX, OLLAMA_TIMEOUT,
)
from data_guard import classify_releases, release_names
from search_variant import connect, published_frequency_condition, published_variant_condition
from sequence_ontology import load_glossary, lookup_term


# Tablas de información genética que consulta el asistente.
REQUIRED_TABLES = (
    "variant", "variant_placement", "variant_annotation", "external_identifier",
    "allele_frequency", "population", "data_release", "release_variant",
)


class Report:
    """Acumula resultados y decide el código de salida."""

    def __init__(self):
        self.failures = 0
        self.warnings = 0

    def ok(self, message):
        print(f"  [OK]    {message}")

    def warn(self, message):
        self.warnings += 1
        print(f"  [AVISO] {message}")

    def fail(self, message):
        self.failures += 1
        print(f"  [FALLA] {message}")


def section(title):
    print(f"\n== {title}")


# --- Ollama -----------------------------------------------------------------

def check_ollama(report, generate):
    section(f"Ollama ({OLLAMA_BASE_URL})")
    try:
        response = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=10)
        response.raise_for_status()
    except requests.RequestException as error:
        report.fail(f"No responde: {type(error).__name__}. ¿Está corriendo 'ollama serve'?")
        return False

    installed = {model["name"] for model in response.json().get("models", [])}
    # EMBEDDING_MODEL: búsqueda vectorial de definir_concepto.
    for model in sorted({LLM_MODEL, EXTRACTION_MODEL, EMBEDDING_MODEL}):
        if model in installed or f"{model}:latest" in installed:
            report.ok(f"Modelo {model} descargado.")
        else:
            report.fail(f"Falta el modelo {model}: ejecuta 'ollama pull {model}' en un nodo con internet.")

    if not generate:
        return True

    payload = {
        "model": LLM_MODEL,
        "prompt": "Responde solo: listo",
        "stream": False,
        "think": False,
        "options": {"num_ctx": OLLAMA_NUM_CTX, "num_predict": 8},
    }
    try:
        started = time.monotonic()
        response = requests.post(f"{OLLAMA_BASE_URL}/api/generate", json=payload, timeout=OLLAMA_TIMEOUT)
        response.raise_for_status()
        data = response.json()
    except requests.RequestException as error:
        report.fail(f"La generación falló: {type(error).__name__}.")
        return False

    seconds = time.monotonic() - started
    load = data.get("load_duration", 0) / 1e9
    eval_count = data.get("eval_count", 0)
    eval_seconds = data.get("eval_duration", 0) / 1e9
    speed = f", {eval_count / eval_seconds:.1f} tokens/s" if eval_seconds else ""
    report.ok(f"Generación en {seconds:.1f} s (carga del modelo {load:.1f} s{speed}).")

    try:
        running = requests.get(f"{OLLAMA_BASE_URL}/api/ps", timeout=10).json().get("models", [])
    except requests.RequestException:
        running = []
    for model in running:
        size, vram = model.get("size") or 0, model.get("size_vram") or 0
        if size and vram >= size:
            report.ok(f"{model['name']} cargado completo en GPU ({vram / 2**30:.1f} GiB).")
        elif vram:
            report.warn(f"{model['name']} solo parcialmente en GPU ({vram / size:.0%}); será más lento.")
        else:
            report.warn(f"{model['name']} corre en CPU: revisa que el trabajo tenga una GPU asignada.")
    return True


# --- PostgreSQL ---------------------------------------------------------------

def check_database(report, test_database=False):
    section("PostgreSQL")
    try:
        conn = connect()
    except psycopg.Error as error:
        report.fail(f"No se pudo conectar ({type(error).__name__}). Revisa GENOMIA_DATABASE_URL.")
        return None

    with conn:
        tables = {
            row["table_name"] for row in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
            )
        }
        missing = [table for table in REQUIRED_TABLES if table not in tables]
        if missing:
            report.fail("Faltan tablas: " + ", ".join(missing))
            return None
        report.ok("Existen las tablas que usa el asistente.")

        if conn.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"] == "on":
            report.ok("La conexión del asistente es de solo lectura.")
        else:
            report.fail("La conexión del asistente NO es de solo lectura.")

        timeout = conn.execute("SHOW statement_timeout").fetchone()["statement_timeout"]
        if timeout in ("0", "0ms"):
            report.fail("Las consultas del asistente no tienen tiempo máximo (statement_timeout).")
        else:
            report.ok(f"Tiempo máximo por consulta: {timeout}.")

        writable = [
            row["table_name"] for row in conn.execute(
                "SELECT table_name FROM unnest(%s::text[]) AS t(table_name) "
                "WHERE has_table_privilege(current_user, table_name, 'INSERT, UPDATE, DELETE, TRUNCATE')",
                (list(REQUIRED_TABLES),),
            )
        ]
        if writable:
            report.warn(
                "El usuario de la base puede escribir en " + ", ".join(writable) + ". El código no "
                "escribe, pero conviene usar un rol con solo SELECT (ver README)."
            )
        else:
            report.ok("El usuario de la base no tiene permisos de escritura.")

        test, official = classify_releases(release_names(conn))
        if test and test_database:
            report.warn("Base de PRUEBA (--base-prueba): releases de prueba " + ", ".join(test) + ".")
        elif test:
            report.fail(
                "Hay releases de prueba (" + ", ".join(test) + "). En el clúster solo "
                "deben estar los datos oficiales."
            )
        published = conn.execute(
            "SELECT name, version FROM data_release WHERE status = 'published' ORDER BY name"
        ).fetchall()
        if not published or not (official or test_database):
            report.fail("No hay releases oficiales publicados: el asistente no mostrará variantes.")
        else:
            report.ok("Releases publicados: " + ", ".join(f"{r['name']} {r['version']}" for r in published))

        counts = conn.execute(f"""
            SELECT
              (SELECT count(*) FROM variant v WHERE {published_variant_condition('v.variant_id')}) AS variants,
              (SELECT count(*) FROM population) AS populations,
              (SELECT count(*) FROM allele_frequency af WHERE {published_frequency_condition('af')}) AS frequencies
        """).fetchone()
        report.ok(
            f"Variantes visibles: {counts['variants']}; poblaciones: {counts['populations']}; "
            f"frecuencias visibles: {counts['frequencies']}."
        )
        if not counts["variants"]:
            report.fail("No hay variantes visibles.")
        return sample_data(conn)


def sample_data(conn):
    """Toma de la base una variante con frecuencias, su gen y dos poblaciones."""

    row = conn.execute(f"""
        SELECT ei.accession, va.gene_symbol, count(DISTINCT af.population_id) AS populations
        FROM allele_frequency af
        JOIN external_identifier ei ON ei.variant_id = af.variant_id AND lower(ei.namespace) = 'dbsnp'
        LEFT JOIN variant_annotation va ON va.variant_id = af.variant_id AND va.gene_symbol IS NOT NULL
        WHERE {published_variant_condition('af.variant_id')} AND {published_frequency_condition('af')}
        GROUP BY ei.accession, va.gene_symbol
        ORDER BY va.gene_symbol IS NULL, populations DESC, ei.accession
        LIMIT 1
    """).fetchone()
    if row is None:
        return {}
    codes = [r["code"] for r in conn.execute("""
        SELECT DISTINCT p.code
        FROM allele_frequency af
        JOIN external_identifier ei ON ei.variant_id = af.variant_id
        JOIN population p ON p.population_id = af.population_id
        WHERE ei.accession = %s
        ORDER BY p.code LIMIT 2
    """, (row["accession"],))]
    return {"rs_id": row["accession"], "gene": row["gene_symbol"], "populations": codes}


def check_glossary(report):
    section("Glosario de Sequence Ontology")
    try:
        glossary, _, _ = load_glossary()
    except RuntimeError as error:
        report.fail(str(error))
        return
    report.ok(f"{len(glossary['terms'])} términos, versión {glossary['data_version']}.")

    with connect() as conn:
        labels = [row["consequence"] for row in conn.execute(
            "SELECT DISTINCT consequence FROM variant_annotation WHERE consequence IS NOT NULL"
        )]
    missing = [label for label in labels if not lookup_term(label)[0]]
    if missing:
        report.warn(
            f"{len(missing)} de {len(labels)} consecuencias sin definición: "
            + ", ".join(sorted(missing)[:10])
            + ". Agrega sus términos con scripts/build_so_glossary.py."
        )
    else:
        report.ok(f"Las {len(labels)} consecuencias de la base tienen definición.")


# --- Herramientas ---------------------------------------------------------------

def tool_calls(sample):
    rs_id, gene, codes = sample.get("rs_id"), sample.get("gene"), sample.get("populations", [])
    calls = [("listar_poblaciones", {}), ("consultar_release", {}),
             ("definir_concepto", {"termino": "missense_variant"}),
             # Llega a la búsqueda vectorial: la primera vez calcula los
             # vectores del glosario (~1 min) y los deja en la caché.
             ("definir_concepto", {"termino": "herencia recesiva"})]
    if rs_id:
        calls += [
            ("buscar_estructuradamente", {"consulta": f"¿Qué sabes de {rs_id}?", "identificador": rs_id}),
            ("consultar_frecuencia_poblacional", {"consulta": f"frecuencia de {rs_id}", "identificador": rs_id}),
        ]
    if gene:
        calls.append(("resumir_gen", {"gen": gene}))
    if rs_id and len(codes) == 2:
        calls.append(("comparar_frecuencias", {
            "consulta": f"compara {rs_id}", "identificador": rs_id,
            "poblacion_a": codes[0], "poblacion_b": codes[1],
        }))
    return calls


def check_tools(report, sample):
    section("Herramientas")
    if not sample:
        report.warn("No hay una variante con frecuencias: solo se prueban las herramientas generales.")
    else:
        print(f"  Muestra tomada de la base: {sample}")

    for name, args in tool_calls(sample):
        started = time.monotonic()
        payload = rag.run_tool({"name": name, "args": args, "id": f"check-{name}"})
        seconds = time.monotonic() - started
        concept_error = (payload.get("concept_search") or {}).get("error")
        if payload.get("error"):
            report.fail(f"{name}: {payload['error']} (detalle en el log)")
        elif concept_error:
            report.fail(f"{name}({args}): {concept_error}")
        elif not payload.get("evidence"):
            report.warn(f"{name}: sin evidencias ({seconds:.1f} s). Notas: {payload.get('notes')}")
        else:
            report.ok(f"{name}: {len(payload['evidence'])} evidencias en {seconds:.1f} s.")


def check_pubmed(report):
    section("PubMed (NCBI E-utilities)")
    payload = rag.run_tool({"name": "buscar_en_internet",
                            "args": {"consulta": "BRCA1 frameshift", "limite": 1}, "id": "check-pubmed"})
    if payload.get("error") or not payload.get("evidence"):
        report.warn(
            "PubMed no respondió. Si el nodo no tiene internet, la herramienta "
            "bibliográfica fallará y el asistente lo informará al usuario."
        )
    else:
        report.ok("PubMed responde.")


def check_question(report, question):
    section("Pregunta de punta a punta")
    started = time.monotonic()
    try:
        record = rag.answer_question(question, rag.Session())
    except Exception as error:
        report.fail(f"answer_question falló: {type(error).__name__}.")
        return
    tools = ", ".join(call["name"] for call in record["tool_calls"]) or "ninguna"
    report.ok(f"Respondió en {time.monotonic() - started:.1f} s (herramientas: {tools}).")
    print("\n" + record["answer"])


def check_api(report):
    """Dependencias y clave de la API (api.py). Son avisos: la evaluación no las usa."""

    section("API")
    import importlib.metadata
    import os

    missing = []
    for package in ("fastapi", "uvicorn"):
        try:
            report.ok(f"{package} {importlib.metadata.version(package)} instalado.")
        except importlib.metadata.PackageNotFoundError:
            missing.append(package)
    if missing:
        report.warn(
            "Falta " + ", ".join(missing) + ": la API no funcionará. Instálalo en el entorno "
            "desde un nodo con internet: pip install " + " ".join(missing)
        )
    if os.getenv("GENOMIA_API_KEY"):
        report.ok("GENOMIA_API_KEY definida.")
    else:
        report.warn("GENOMIA_API_KEY no está definida: api.py no inicia sin ella (agrégala a .env).")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--sin-llm", action="store_true",
                        help="no genera texto (omite la generación y las herramientas que usan LangExtract)")
    parser.add_argument("--pregunta", help="pregunta para probar el flujo completo")
    parser.add_argument("--base-prueba", action="store_true",
                        help="la base es la de prueba (scripts/base_prueba.sh): los releases "
                             "de prueba son un aviso y no una falla")
    args = parser.parse_args(argv)

    report = Report()
    ollama_ok = check_ollama(report, generate=not args.sin_llm)
    sample = check_database(report, test_database=args.base_prueba)
    if sample is not None:
        check_glossary(report)
        if ollama_ok and not args.sin_llm:
            check_tools(report, sample)
    check_pubmed(report)
    check_api(report)
    if args.pregunta and ollama_ok and not args.sin_llm:
        check_question(report, args.pregunta)

    print(f"\nResultado: {report.failures} fallas, {report.warnings} avisos.")
    return 1 if report.failures else 0


if __name__ == "__main__":
    sys.exit(main())
