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
   Ollama (`load_ms` alto indica que el modelo se recargó). `first_token_ms`
   es lo que tardó el primer trozo de texto de esa llamada, y
   `answer_first_token_ms` (del turno) lo que tardó desde la pregunta el
   primer trozo de la respuesta final: la espera que el streaming reduce.

### Eventos (`stream_answer`)

`rag.stream_answer(pregunta, sesion)` hace el mismo trabajo que
`answer_question`, pero como un generador de eventos, base del streaming de la
futura API. `answer_question` (terminal, evaluación, `check_cluster.py`)
solo recorre esos eventos y devuelve el registro final, así que todos usan el
mismo código.

| Evento | Campos | Significado |
|---|---|---|
| `llm_start` | `round`, `citable_ids` | Empieza una llamada al LLM; `citable_ids` son los números que esa respuesta puede citar (mismas reglas que `finalize_answer`) |
| `llm_delta` | `round`, `text` | Trozo de texto **crudo** del LLM. Sin filtrar: no mostrarlo tal cual al usuario |
| `llm_end` | `round`, `tool_calls` | Terminó una llamada al LLM; si `tool_calls` es verdadero, el texto de esa ronda no es la respuesta |
| `tool_start` | `round`, `name` | Empieza una herramienta |
| `tool_end` | `round`, `name`, `status`, `evidence_ids` | Terminó una herramienta (`ok`, `error`, `duplicate`, `skipped`) |
| `done` | `record` | Registro del turno con la respuesta validada por `finalize_answer` (la versión oficial) |

`ChatOllama.invoke` ya pedía a Ollama la respuesta en streaming y juntaba los
trozos, así que la petición a Ollama no cambia. Si quien consume el generador
lo cierra antes de `done` (un cliente que se desconecta), se cierra la
conexión con Ollama, se deshacen el historial y las evidencias del turno, y el
turno queda en el log con `status` `cancelled`.

### Filtro de streaming (`stream_filter.py`)

El texto de `llm_delta` no pasó por `finalize_answer`: puede traer citas
inválidas, URL inventadas o una sección de referencias escrita por el modelo.
`stream_filter.public_events(stream_answer(...), leak_check)` lo convierte en
eventos que sí se pueden mostrar:

| Evento | Campos | Significado |
|---|---|---|
| `status` | `tool`, `message` | Herramienta en curso ("Buscando artículos en PubMed…") |
| `delta` | `text` | Texto provisional ya filtrado |
| `reset` | — | Borrar el texto provisional (el modelo escribió antes de pedir herramientas, o empezó a revelar el prompt) |
| `done` | `record` | Registro del turno; `record["answer"]` **reemplaza** al texto provisional |

Cómo filtra (`SafeTextFilter`): con cada trozo toma el prefijo estable del
texto crudo y lo limpia con las mismas funciones que la respuesta oficial
(`strip_urls` y `evidence.clean_answer_text`, que también usa
`finalize_answer`). Retiene la última palabra (puede estar incompleta: `htt`,
`[1`), todo lo que siga a un `[` sin cerrar o a un enlace `[texto](url` sin
terminar, y la línea que podría ser un encabezado de referencias (`### Ref`).
Así el texto provisional siempre es el comienzo de la respuesta oficial.
`leak_check` recibe el texto crudo; la API usará
`rag.reveals_system_prompt(texto, threshold=1)`, más estricto que la respuesta
final (2 líneas), para detener el texto apenas aparece una línea completa del
prompt. Como la línea se detecta al completarse su última palabra, que todavía
está retenida, esa línea nunca llega a mostrarse entera.

Medido (2026-12-15):

- Las 91 respuestas crudas revisables de `v3-2026-12-02`, cortadas en trozos
  de 1, 3, 4 y 9 caracteres, dieron siempre un texto provisional que es el
  comienzo exacto de la respuesta oficial guardada. Antes de `done` ya se
  había mostrado entre el 94 % y el 99 % del cuerpo (falta la última palabra).
- El filtro tarda ~0,13 ms por trozo en la respuesta más larga (2.166
  caracteres); el modelo escribe un token cada 25–50 ms.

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
python -m evaluation.report speed evaluation/runs/<base> evaluation/runs/<otra>  # velocidad, sin juicio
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

### Velocidad: flash attention y caché KV

Flash attention y el tipo de caché KV son opciones del **servidor** de Ollama
(`ollama serve`), no del cliente: se definen con variables de entorno al
iniciarlo, y no cambian el modelo, el prompt ni el flujo.

| Variable | Valores | Sin definir |
|---|---|---|
| `OLLAMA_FLASH_ATTENTION` | `1` fuerza flash attention | `auto`: Ollama la activa si la GPU la admite |
| `OLLAMA_KV_CACHE_TYPE` | `f16`, `q8_0` (mitad de memoria), `q4_0` | `f16` |

La caché cuantizada requiere flash attention; si no está activa, Ollama la
ignora. Con Ollama 0.34.4 en el Mac (Metal), `auto` ya activa flash attention
(medido el 2026-12-11) y `q8_0` reduce la caché KV de qwen3:8b con 16.384
tokens de 2.304 a 1.224 MiB.

- **Clúster**: `sbatch --export=ALL,OLLAMA_FLASH_ATTENTION=1,OLLAMA_KV_CACHE_TYPE=q8_0 scripts/genomia.sbatch ...`.
  El trabajo valida los valores y, al terminar, muestra lo que Ollama aplicó
  de verdad (líneas `flash_attn`, "Flash Attention enabled" y `K (tipo)` de
  `logs/ollama-<id>.log`). Con `auto`, solo la línea "Flash Attention
  enabled" confirma que se activó.
- **Local**: `OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 ollama serve`
  (y exportar las mismas variables en la terminal de `run_queries`, que las
  registra; con `brew services` no se aplican).

**Resultado en la Tesla P40 (qwen3:8b, 2026-12-12):** sin mejora. La corrida
`cluster-p40-kvq8-2026-12-12` (flash attention forzada y caché `q8_0`,
confirmadas en el log de Ollama) escribe a 21,2 tokens/s y tarda 17,4 s de
media, igual que `cluster-p40-2026-12-10` con los valores por omisión. La
calidad se mantiene (CR 100 %, CF 95,3 %, RA y F1 de abstención 100 %).
`q8_0` solo ahorra memoria (caché KV de 2.304 a 1.224 MiB), que en la P40 no
es el límite: lo lento es escribir la respuesta. Por eso se mantienen los
valores por omisión (variables sin definir en `.env`).

`run_queries` guarda las variables en `run.json` (`ollama_server`), y
`report speed` compara ejecuciones sobre las mismas preguntas: latencia,
tokens/s de lectura del contexto y de escritura, y recargas del modelo. La
escritura de tokens/s es la medida más limpia (no depende de la red ni del
largo de las respuestas). Un cambio de configuración solo se adopta si la
evaluación completa (93 preguntas, juicio de Claude) mantiene RA y F1 de
abstención en 100 % y CF de al menos ~93 %.

### Elegir la GPU del clúster

`genomia.sbatch` pide cualquier GPU de la partición (`--gres=gpu:1`). Para
una tarjeta concreta, `--gres` en la línea de comando reemplaza al del
script; el tipo se escribe tal como aparece en la columna `GRES` de
`sinfo -p ngen-ko -o "%N %G %T"` (mayúsculas incluidas):

| Nodo | Tipo en `--gres` | Tarjeta |
|---|---|---|
| `wuruwe` | `p40` | Tesla P40 (24 GB) |
| `v100` | `V100S-PCIE-32GB` | Tesla V100S (32 GB) |
| `tokikura` | `a100` | A100 |

```bash
sbatch --gres=gpu:V100S-PCIE-32GB:1 --export=ALL,BASE_PRUEBA_DIR=$HOME/genomia-prueba scripts/genomia.sbatch python -m evaluation.run_queries --run-id cluster-v100s-AAAA-MM-DD
```

Con `BASE_PRUEBA_DIR` hay que enviar un trabajo a la vez: la base de prueba
está en el disco compartido y la usa un solo servidor PostgreSQL.

Al terminar, el trabajo muestra el **backend** con que Ollama usó la GPU
(línea `Backend:` del resumen). Debe ser CUDA. Si la detección de CUDA se
pasa de tiempo, por ejemplo con el nodo cargado, Ollama cae a Vulkan, que en
NVIDIA es mucho más lento, y el resumen lo avisa. Esa corrida no sirve para
medir la velocidad de la tarjeta. Pasó en la A100 el 2026-12-13: carga del
modelo de 72 s y 37,6 s en la pregunta de prueba, frente a ~8 s en la V100S.
Fijar la librería con `OLLAMA_LLM_LIBRARY=cuda_v12` no lo resuelve: la
detección de CUDA vuelve a pasarse de tiempo y, sin Vulkan, Ollama queda solo
en la CPU (trabajo 1152006, 2026-12-13). Mientras la detección de CUDA falle
en un nodo, ese nodo no sirve para medir velocidad: hay que reintentar cuando
esté libre (`squeue -w <nodo>`) o usar otra tarjeta. Si la primera carga es
lenta pero CUDA funciona, subir `OLLAMA_TIMEOUT` (120 s por omisión, por
ejemplo `--export=ALL,...,OLLAMA_TIMEOUT=600`) evita que corte la primera
pregunta.

**Resultado en la V100S (2026-12-12, valores por omisión de Ollama):**

| Corrida | CR | CF | RA | F1 abst. | Sin citas | Media / mediana | Escritura |
|---|---|---|---|---|---|---|---|
| qwen3:8b · P40 (`cluster-p40-2026-12-10`) | 100 % | 94,2 % | 100 % | 100 % | 0 % | 17,4 s / 15,3 s | 21,2 tokens/s |
| qwen3:8b · V100S (`cluster-v100s-2026-12-12`) | 100 % | 95,4 % | 100 % | 100 % | 3,2 % | 8,4 s / 7,7 s | 39,1 tokens/s |
| qwen3.5:4b · V100S (`cluster-v100s-qwen35-4b-2026-12-12`) | 95,0 % | 91,0 % | 92,5 % | 91,2 % | 17,2 % | 8,8 s / 7,4 s | 35,5 tokens/s |

Con qwen3:8b la V100S escribe un 84 % más rápido y la latencia baja a la
mitad, con la misma calidad (la diferencia de CF está dentro de la variación
entre corridas). qwen3.5:4b vuelve a fallar la abstención, igual que en la
P40. qwen3:30b cabe entero en la V100S (18,8 GiB) y escribe a 60,7 tokens/s,
pero sigue dejando su razonamiento con `</think>` en la respuesta y tardó
62,1 s en la pregunta de prueba, por lo que sigue descartado. La V100S y la
A100 no siempre están libres: el asistente no debe depender de ellas.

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

## API (`api.py`)

API HTTP para la plataforma GenomIA (FastAPI + uvicorn). Usa el mismo flujo
que la terminal (`stream_answer`) y el filtro de streaming.

```bash
export GENOMIA_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(24))')"
python api.py               # escucha en 127.0.0.1:8000; documentación en /docs
```

Todas las rutas, salvo `/v1/health`, exigen `Authorization: Bearer <clave>`.
Sin `GENOMIA_API_KEY` la API no inicia.

| Método | Ruta | Qué hace |
|---|---|---|
| `GET` | `/v1/health` | Estado de Ollama (y del modelo) y de la base; 503 si falta alguno |
| `POST` | `/v1/sessions` | Crea una conversación → `session_id` |
| `DELETE` | `/v1/sessions/{id}` | Cierra la conversación |
| `POST` | `/v1/sessions/{id}/messages` | `{"message": "..."}` → respuesta completa en JSON |
| `POST` | `/v1/sessions/{id}/messages/stream` | `{"message": "..."}` → respuesta por SSE |

Ejemplo con `curl`:

```bash
SID=$(curl -s -X POST localhost:8000/v1/sessions -H "Authorization: Bearer $GENOMIA_API_KEY" | python -c 'import json,sys; print(json.load(sys.stdin)["session_id"])')
curl -N -X POST localhost:8000/v1/sessions/$SID/messages/stream \
  -H "Authorization: Bearer $GENOMIA_API_KEY" -H "Content-Type: application/json" \
  -d '{"message": "¿Cuál es la frecuencia de rs1042522 en la población Cohorte chilena sintética - Total?"}'
```

Eventos SSE (`event: <tipo>` y `data: <json>`):

| Evento | Datos | Qué hace el cliente |
|---|---|---|
| `status` | `stage` (`queue` o `tool`), `message`, `position` o `tool` | Mostrar el aviso ("En cola (posición 1)…", "Buscando artículos en PubMed…") |
| `delta` | `text` | Agregar el texto provisional |
| `reset` | — | Borrar el texto provisional |
| `done` | igual que la respuesta JSON | Reemplazar el texto provisional por `answer` |
| `error` | `message` | Mostrar el error |

Cada ~15 s sin eventos se envía un comentario `: keepalive` para que los
proxies no corten la conexión.

La respuesta JSON y el evento `done` traen: `answer` (oficial, con
referencias), `citations` (`id`, `source_type`, `citation`, `url`), `notices`
(avisos de privacidad), `tools`, `model`, `prompt_version`, `latency_ms`,
`answer_first_token_ms`, `queue_ms`, `session_id` y `turn_index`.

Códigos de error: 401 clave inválida, 404 conversación inexistente o
caducada, 409 la conversación ya está respondiendo otra pregunta, 422
pregunta vacía o demasiado larga, 503 cola llena, demasiadas conversaciones o
fallo de Ollama o de la base.

Funcionamiento:

- **Cola** (`Gate`): hasta `GENOMIA_MAX_CONCURRENT` preguntas usan el LLM a
  la vez (1 por omisión, igual que `OLLAMA_NUM_PARALLEL` en Ollama 0.34.4) y
  hasta `GENOMIA_MAX_QUEUE` esperan en orden de llegada. El tiempo de espera
  queda en el registro del turno (`queue_ms`).
- **Conversaciones** en memoria: caducan tras `GENOMIA_SESSION_TTL_MINUTES`
  sin uso (como máximo `GENOMIA_MAX_SESSIONS`). Por eso la API corre en un
  solo proceso; reiniciarla borra las conversaciones.
- **Un hilo por pregunta** (`TurnRun`): el flujo es bloqueante (psycopg,
  requests, Ollama). Si el cliente se desconecta, el hilo cierra
  `stream_answer`, que corta la llamada a Ollama y deshace el turno
  (`status` `cancelled` en el registro).
- Los turnos de la API quedan en `logs/turns.jsonl` con `channel` `api`.

Probado (2026-12-15, Mac, qwen3:8b con caché KV `q8_0`):

| Caso | Resultado |
|---|---|
| C-001, un usuario | Aviso de herramienta a los 3,1 s, primer texto a los 5,9 s, respuesta completa a los 17,9 s |
| A-001 y C-001 a la vez | El segundo recibió "En cola (posición 1)", esperó 32,1 s y luego respondió normal |
| Segunda pregunta en la misma conversación mientras responde | HTTP 409 |
| Desconexión tras 5 trozos (E-001) | Turno `cancelled`; la llamada a Ollama terminó en el momento de la desconexión; la cola quedó libre |

## Pruebas

```bash
python -m unittest discover -s tests -v
```

Las pruebas de integración se ejecutan solo si Ollama está activo y la base es
la de desarrollo (únicamente releases de prueba). La única que escribe filas
temporales requiere además `GENOMIA_ALLOW_TEST_DATA_WRITES=1`.

Las pruebas de integración se omiten si Ollama o la base GenomIA no responden.
