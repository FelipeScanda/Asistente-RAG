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

> **No cargar en el clúster.** Estos datos existen solo para probar el
> asistente en local. En el clúster se usará la base GenomIA con los datos
> oficiales.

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
python -m scripts.build_test_data load --chr22   # idempotente; --reset para recargar
python -m scripts.build_test_data summary        # resumen para la caracterización
python -m scripts.build_test_data reset          # elimina solo estos datos
```

## Evaluación ASTRID

Implementa las métricas originales de ASTRID (Chowdhury et al.,
arXiv:2501.08208): **Context Relevance** (binaria), **Refusal Accuracy**
(binaria) y **Conversational Faithfulness** (oraciones informativas
respaldadas / oraciones informativas). El juez sigue
`evaluation/JUDGE_GUIDE.md`; en local el juez es Claude (Claude Code).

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

## Ejecutar

```bash
ollama serve                # en otra terminal, si no está activo
python rag.py
```

## Pruebas

```bash
python -m unittest discover -s tests -v
```

Las pruebas de integración se omiten si Ollama o la base GenomIA no responden.
