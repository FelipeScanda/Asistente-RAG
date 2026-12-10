# Genomin — asistente RAG de GenomIA

Asistente conversacional (Ollama + LangChain) que responde preguntas genómicas
usando herramientas de recuperación:

| Herramienta | Módulo | Qué responde |
|---|---|---|
| `buscar_estructuradamente` | `search_variant.py` | Variantes y anotaciones por rsID, HGVS, gen, cromosoma, región, significancia clínica, condición o consecuencia (filtros combinables) |
| `consultar_frecuencia_poblacional` | `population_frequency.py` | Frecuencias alélicas de una variante por población |
| `comparar_frecuencias` | `population_frequency.py` | Diferencia de frecuencia de cada alelo entre dos poblaciones |
| `resumir_gen` | `catalog.py` | Conteos agregados de las variantes de un gen |
| `listar_poblaciones` | `population_frequency.py` | Poblaciones, descripción, tamaño, si son internas o enmascaradas |
| `consultar_release` | `catalog.py` | Versiones publicadas de la base |
| `definir_termino_variante` | `sequence_ontology.py` | Definición oficial de Sequence Ontology de un tipo de variante o consecuencia (missense_variant, frameshift_variant, SNV...) |
| `buscar_en_internet` | `web_search.py` | Literatura de PubMed (NCBI E-utilities) |

Las herramientas solo consultan tablas de información genética. No acceden a
`participant`, `sample`, `observation`, `genotype`, `analysis_result`,
`app_user` ni a las tablas de compras o servicios. Solo se muestran variantes y
frecuencias de releases publicados (`data_release.status = 'published'`) o sin
release asociado.

LangExtract extrae rsID, gen y cromosoma de la pregunta; los filtros
explícitos que entrega el LLM tienen prioridad. El chat y LangExtract usan el
mismo `OLLAMA_NUM_CTX` para que Ollama no recargue el modelo en cada llamada.

El glosario de Sequence Ontology (`seeds/so_variant_terms.json`, términos
que descienden de `sequence_variant` y `sequence_alteration`) se genera desde
el archivo oficial `so.obo` con `python scripts/build_so_glossary.py` y se
versiona en git. Es una fuente oficial: a diferencia de los datos de prueba,
sí se usa en el clúster.

La búsqueda semántica (`semantic_search.py`, base antigua `rag_demo`) está
desconectada por ahora; se retomará más adelante.

## Flujo de una pregunta

1. El LLM decide qué herramientas usar (hasta `GENOMIA_MAX_TOOL_CALLS`, en
   hasta `GENOMIA_MAX_TOOL_ROUNDS` rondas). Las llamadas repetidas no se
   ejecutan dos veces.
2. `evidence.py` convierte cada resultado en una evidencia numerada `[n]`
   (texto con campos etiquetados, cita y clave para deduplicar) y limita el
   texto que llega al LLM. Una variante multialélica se presenta como un solo
   registro, con sus anotaciones agrupadas por alelo. Los resultados de
   `buscar_estructuradamente` y `resumir_gen` adjuntan la definición breve de
   Sequence Ontology de cada consecuencia presente (hasta 4), como evidencias
   citables aparte: si el modelo explica qué es un missense_variant, lo hace
   con la definición oficial y no con su conocimiento interno.
3. El LLM responde citando `[n]`. `finalize_answer` elimina citas inválidas o
   a evidencias de otras preguntas y agrega la sección "Referencias" desde el
   código: el modelo no escribe referencias. Si la respuesta no cita nada,
   agrega "Fuentes consultadas". Si la pregunta pide bibliografía, artículos
   o literatura, agrega "Artículos encontrados en PubMed" con los artículos
   recuperados que la respuesta no citó. Antes, el código elimina las URL escritas
   por el modelo y bloquea respuestas que reproducen el prompt del sistema.
4. `turn_log.py` guarda el turno completo en `logs/turns.jsonl` (consulta,
   herramientas, evidencias, respuesta, citas, tiempos) para la evaluación
   con ASTRID. `turn_log.read_turns()` lo lee. Cada llamada al LLM queda en
   `llm_calls` con sus tokens de entrada y salida y los tiempos que informa
   Ollama (`load_ms` alto indica que el modelo se recargó).

## Configuración

Toda la configuración está en `config.py` y se lee de variables de entorno
(ver `.env.example`). Sin variables, usa los valores locales por omisión.

```bash
cp .env.example .env        # ajustar valores
set -a; source .env; set +a
```

Para el esquema y los datos de prueba de GenomIA, ver el repositorio
`genomia-db-main` (`desing/GenomIA v01.5.sql` y `seeds/test_genetic_data.sql`).

## Datos de prueba (solo desarrollo local)

> **No cargar en la base oficial.** Estos datos existen solo para probar el
> asistente: en local o, en el clúster, en la base de prueba propia que crea
> `scripts/base_prueba.sh` (ver "Base de prueba en el clúster"). `load` y `reset` solo escriben si se autoriza explícitamente con
> `GENOMIA_ALLOW_TEST_DATA_WRITES=1` **y** la base no tiene releases oficiales
> (`data_guard.py`); una base vacía no basta. Las pruebas de integración que
> dependen de estos datos se omiten fuera de la base de desarrollo, y la que
> escribe filas temporales también exige esa autorización.

`scripts/build_test_data.py` carga en GenomIA un conjunto de prueba híbrido:

- **Real (dbSNP/ClinVar):** 57 variantes curadas (`seeds/curated_variants.json`)
  con ubicación GRCh38, gen, consecuencia, significancia clínica, condiciones y
  frecuencias de 1000 Genomes, gnomAD, TOPMed, PAGE y KRGDB.
- **Sintético:** cohortes chilenas ficticias `SYN_CHL_*` (Norte, Centro, Sur,
  Total y una enmascarada) con frecuencias deterministas. **No representan a la
  población chilena.**
- **Huecos intencionales** para probar el rechazo: variantes sin frecuencias
  chilenas (`rs199474657`, `rs80357906`, `rs3918290`, `rs75527207`) o sin
  alguna región (`rs1815739`, `rs671`, `rs4680`), y un rsID fusionado
  (`rs80357713` → `rs80357783`).
- Opcional `--chr22`: 10.000 variantes de `data/documents.jsonl` para volumen
  (archivo local no versionado; lo generaba `extract_dbsnp.py`, recuperable con
  `git show 9d2f9e5:extract_dbsnp.py`).

```bash
python -m scripts.build_test_data fetch          # solo si cambia la lista; requiere internet
GENOMIA_ALLOW_TEST_DATA_WRITES=1 python -m scripts.build_test_data load --chr22   # idempotente; --reset para recargar
python -m scripts.build_test_data summary        # resumen (solo lectura)
GENOMIA_ALLOW_TEST_DATA_WRITES=1 python -m scripts.build_test_data reset          # elimina solo estos datos
```

## Evaluación ASTRID

Implementa las métricas originales de ASTRID (Chowdhury et al.,
arXiv:2501.08208): **Context Relevance** (binaria), **Refusal Accuracy**
(binaria) y **Conversational Faithfulness** (oraciones informativas
respaldadas / oraciones informativas). El juez sigue
`evaluation/JUDGE_GUIDE.md`. El juez es Claude (Claude Code) en todas las
corridas, también las del clúster (ver "Juzgar una corrida del clúster").

```bash
python -m evaluation.build_queries                     # → evaluation/queries.jsonl
python -m evaluation.run_queries --run-id <nombre>     # ejecuta (reanudable; --ids/--categories)
python -m evaluation.judge export evaluation/runs/<nombre>
#   el juez escribe evaluation/runs/<nombre>/judge/judgments.jsonl
python -m evaluation.judge validate evaluation/runs/<nombre>
python -m evaluation.report score evaluation/runs/<nombre>      # → report.md, summary.json
python -m evaluation.report sample evaluation/runs/<nombre>     # → manual_review.csv
python -m evaluation.report agreement evaluation/runs/<nombre>  # kappa juez vs. revisión manual
```

- Las consultas se generan desde la base con plantillas (categorías A–F y H);
  las de fuera de alcance (G) están en `evaluation/manual_queries.json`.
- Las tareas del juez son a ciegas: ids anónimos y sin la conducta esperada.
- `evaluation/runs/` no se versiona.

### Juzgar una corrida del clúster

Las preguntas se ejecutan en el clúster (con GPU) y el juicio se hace en el
computador local:

1. En el clúster: `sbatch scripts/genomia.sbatch python -m evaluation.run_queries --queries evaluation/queries_cluster.jsonl --run-id cluster-AAAA-MM-DD`.
2. En el computador local, copiar la carpeta de la corrida (solo hacen falta
   `results.jsonl` y `run.json`):

   ```bash
   rsync -av <usuario>@<nodo-de-acceso>:/mnt/beegfs/home/fscanda/RAG-demo/evaluation/runs/cluster-AAAA-MM-DD evaluation/runs/
   ```

3. En local: `python -m evaluation.judge export ...`, el juicio de Claude,
   `judge validate` y `report score`, como en cualquier corrida.

Los resultados contienen evidencias de la base oficial (datos genéticos
agregados, sin datos de participantes) y se envían al servicio de Claude al
juzgarlos: confirma que el uso de los datos de GenomIA lo permite.

### Prompt congelado

El prompt del sistema evaluado al cierre del desarrollo local
(`v3-2026-12-02`: CR 100 %, CF 95,2 %, RA 100 %) es la versión
`16072cd5a706`. `tests/test_migration.py` falla si el prompt cambia: cualquier
cambio debe justificarse, volver a evaluarse completo y actualizar
`FROZEN_PROMPT_VERSION`. No se ajusta el prompt con las preguntas de la
evaluación final, para no sobreajustarlo a ellas.

## Migración al clúster

**La base oficial no se modifica nunca**, ni siquiera si está vacía:

- El asistente, la evaluación y el chequeo abren conexiones de solo lectura
  (`search_variant.connect`): PostgreSQL rechaza cualquier escritura en ellas.
- Los únicos comandos que escriben (`scripts.build_test_data load/reset` y una
  prueba de integración) exigen `GENOMIA_ALLOW_TEST_DATA_WRITES=1` y una base
  sin releases oficiales. Esa variable no está en `.env.example` y
  `scripts/genomia.sbatch` la elimina.
- `scripts/genomia.sbatch` no inicia, detiene ni modifica PostgreSQL.
- Recomendado: conectarse a la base oficial con un rol que solo tenga `SELECT`
  sobre las tablas genéticas (el chequeo avisa si el usuario puede escribir).
  Lo crea el administrador de la base, por ejemplo:

  ```sql
  CREATE ROLE genomia_rag_lector LOGIN PASSWORD '...';
  GRANT CONNECT ON DATABASE genomia TO genomia_rag_lector;
  GRANT USAGE ON SCHEMA public TO genomia_rag_lector;
  GRANT SELECT ON variant, variant_placement, variant_annotation, external_identifier,
      allele_frequency, population, data_release, release_variant TO genomia_rag_lector;
  ```

  Además de impedir escrituras, este rol no puede leer las tablas de
  participantes, muestras ni usuarios.

Pasos:

1. Copiar el repositorio a `/mnt/beegfs/home/fscanda/RAG-demo/` y preparar el
   entorno Python 3.11 (`~/software/rag-env`, de micromamba o venv) con
   `pip install -r requirements.txt`. `genomia.sbatch` acepta ambos tipos.
2. Descargar los modelos con `ollama pull qwen3:8b` en un nodo con internet
   (los nodos de cómputo pueden no tenerlo) y, si corresponde, definir
   `OLLAMA_MODELS`.
3. Crear `.env` desde `.env.example` con la conexión a la base **oficial**
   (`GENOMIA_DATABASE_URL`, idealmente con el rol de solo lectura). No ejecutar
   `scripts.build_test_data` ni `test_genetic_data.sql` en esa base.
4. Ejecutar el chequeo en un nodo con GPU:

   ```bash
   mkdir -p logs
   sbatch scripts/genomia.sbatch                  # → logs/slurm-<id>.out
   ```

   `scripts/check_cluster.py` solo lee la base: comprueba Ollama (modelo en
   GPU), las tablas, que la conexión sea de solo lectura y si el usuario tiene
   permisos de escritura, que haya releases oficiales publicados y ningún release
   de prueba, la cobertura del glosario de Sequence Ontology, cada
   herramienta con una variante tomada de la propia base y el acceso a PubMed.
   Termina con código 1 si algo obligatorio falla.
5. Generar un conjunto de evaluación nuevo desde los datos oficiales
   (`python -m evaluation.build_queries --output evaluation/queries_cluster.jsonl`)
   y correrlo con
   `sbatch scripts/genomia.sbatch python -m evaluation.run_queries --queries evaluation/queries_cluster.jsonl --run-id cluster-AAAA-MM-DD`.
6. Copiar `evaluation/runs/cluster-AAAA-MM-DD/` al computador local y juzgarla
   allí (ver "Juzgar una corrida del clúster").

### Base de prueba en el clúster (mientras la oficial no está en producción)

`scripts/base_prueba.sh` crea una instancia **propia** de PostgreSQL en una
carpeta personal (`~/genomia-prueba` por omisión) con los mismos datos que la
base de desarrollo local: esquema v1.5 y `seeds/test_genetic_data.sql` de
`../genomia-db-main`, más `scripts.build_test_data load --chr22` (sin `--chr22`
si no existe `data/documents.jsonl`, que no está versionado: cópialo al
clúster con `rsync` si quieres las 10.000 variantes de chr22). No se conecta a
la base oficial, no abre puertos de red (solo un socket local con permisos 700)
y la autorización de escritura se limita a la carga en esa instancia.

```bash
eval "$(micromamba shell hook -s bash)"       # el entorno del clúster es de micromamba
micromamba activate ~/software/rag-env
scripts/base_prueba.sh crear            # una vez (unos segundos)
sbatch --export=ALL,BASE_PRUEBA_DIR=$HOME/genomia-prueba scripts/genomia.sbatch \
    python -m scripts.check_cluster --base-prueba
```

Con `BASE_PRUEBA_DIR`, el trabajo inicia la base en el nodo con GPU, la usa en
lugar de `GENOMIA_DATABASE_URL` y la detiene al terminar. Como la carpeta está
en un disco compartido, el script se niega a iniciarla en un nodo si figura en
marcha en otro (`servidor.nodo`). Otros comandos: `iniciar`, `detener`,
`estado`, `url` y `borrar` (solo borra carpetas creadas por el script).

## Ejecutar

```bash
ollama serve                # en otra terminal, si no está activo
python rag.py
```

## Pruebas

```bash
python -m unittest discover -s tests -v
```

Las pruebas de integración se ejecutan solo si Ollama está activo y la base es
la de desarrollo (únicamente releases de prueba). La única que escribe filas
temporales requiere además `GENOMIA_ALLOW_TEST_DATA_WRITES=1`.

Las pruebas de integración se omiten si Ollama o la base GenomIA no responden.
