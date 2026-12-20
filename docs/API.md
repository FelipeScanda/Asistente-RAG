# API de Genomin — guía de integración

Guía para integrar Genomin, el asistente RAG de GenomIA, en la plataforma.
El contrato exacto (rutas, campos y tipos) está en `/docs` y `/openapi.json`
de la API en ejecución, que FastAPI genera desde el código.

## Qué garantiza la API

- Las respuestas se basan solo en evidencias recuperadas (base GenomIA,
  Sequence Ontology, PubMed) y las citan con `[n]`.
- Las referencias las arma el código desde las evidencias reales: el modelo
  no escribe referencias ni enlaces.
- El texto que llega por streaming ya está filtrado: no muestra citas
  inválidas, enlaces escritos por el modelo ni secciones de referencias
  propias (ver `README.md`, "Filtro de streaming").
- Solo consulta información genética. No recibe ni entrega datos de
  usuarios, participantes ni muestras.

## Arquitectura recomendada

```
Navegador ──► Backend de GenomIA ──► API de Genomin ──► Ollama + PostgreSQL
              (guarda la clave)      (127.0.0.1:8000)
```

- **La clave no va al navegador.** El backend de GenomIA llama a la API con
  `Authorization: Bearer <GENOMIA_API_KEY>`. Si el navegador necesita el
  streaming, el backend reenvía los eventos SSE sin acumularlos en un búfer.
  La API ya envía `X-Accel-Buffering: no` para nginx.
- **Una conversación de Genomin por conversación del usuario.** El backend
  guarda el `session_id` junto a la conversación del usuario.
- La API corre en **un solo proceso**: las conversaciones y la cola viven en
  memoria y se pierden si se reinicia.

## Iniciar la API

```bash
export GENOMIA_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(24))')"
python api.py               # 127.0.0.1:8000; documentación en /docs
```

Sin `GENOMIA_API_KEY` la API no inicia. Necesita Ollama con el modelo
configurado y la base GenomIA (`/v1/health` indica si están disponibles).

| Variable | Por omisión | Qué controla |
|---|---|---|
| `GENOMIA_API_KEY` | — (obligatoria) | Clave que deben enviar los clientes |
| `GENOMIA_API_HOST` / `GENOMIA_API_PORT` | `127.0.0.1` / `8000` | Dónde escucha |
| `GENOMIA_MAX_CONCURRENT` | `1` | Preguntas procesadas a la vez (igual a `OLLAMA_NUM_PARALLEL`; en la V100S, 2 o 4: ver la prueba de carga) |
| `GENOMIA_MAX_QUEUE` | `8` | Preguntas que pueden esperar turno |
| `GENOMIA_SESSION_TTL_MINUTES` | `30` | Caducidad de una conversación sin uso |
| `GENOMIA_MAX_SESSIONS` | `100` | Conversaciones abiertas a la vez |
| `GENOMIA_MAX_QUESTION_CHARS` | `2000` | Largo máximo de una pregunta |
| `GENOMIA_RATE_PER_MINUTE` | `10` | Preguntas por minuto de cada usuario (`X-GenomIA-User`) o, sin esa cabecera, de cada conversación; `0` lo desactiva |

## Rutas

Todas, salvo `/v1/health`, exigen `Authorization: Bearer <clave>`.

| Método | Ruta | Qué hace |
|---|---|---|
| `GET` | `/v1/health` | Estado de Ollama (y del modelo) y de la base; 503 si falta alguno |
| `POST` | `/v1/sessions` | Crea una conversación → `{"session_id", "expires_after_seconds"}` |
| `DELETE` | `/v1/sessions/{id}` | Cierra la conversación (204) |
| `POST` | `/v1/sessions/{id}/messages` | `{"message": "..."}` → respuesta completa en JSON |
| `POST` | `/v1/sessions/{id}/messages/stream` | `{"message": "..."}` → respuesta por SSE |

Las dos rutas de preguntas aceptan la cabecera opcional `X-GenomIA-User`:
un identificador estable del usuario en la plataforma (por ejemplo su id
interno), **sin nombre, correo ni otro dato personal**. Sirve para contar el
límite de preguntas por minuto por persona y no por conversación (abrir
otra conversación no lo reinicia). Sin la cabecera, el límite se cuenta por
conversación.

### Respuesta (JSON y evento `done`)

| Campo | Contenido |
|---|---|
| `answer` | Respuesta oficial, con "Referencias", "Fuentes consultadas" o "Artículos encontrados en PubMed" agregadas por el código |
| `citations` | Evidencias citadas: `id` (el `[n]` del texto), `source_type`, `citation`, `url` (o `null`). `source_type`: `genomia_variant`, `genomia_frequency`, `genomia_comparison`, `genomia_population`, `genomia_gene_summary`, `genomia_release`, `pubmed` y, para definiciones, `sequence_ontology` (también adjunta a los resultados de variantes y genes), `nhgri_glossary` o `clinvar_docs` (de `definir_concepto`) |
| `notices` | Avisos de privacidad (frecuencias de genomas enmascarados). **Mostrarlos al usuario** |
| `tools` | Herramientas que se ejecutaron |
| `model`, `prompt_version` | Modelo y versión del prompt que respondieron |
| `latency_ms`, `answer_first_token_ms`, `queue_ms` | Tiempos: total, hasta el primer texto y en la cola |
| `session_id`, `turn_index` | Conversación y número de turno (desde 0) |

### Eventos del streaming

Formato SSE: cada evento son las líneas `event: <tipo>` y `data: <json>`,
seguidas de una línea vacía. Las líneas que empiezan con `:` (`: keepalive`,
cada ~15 s sin eventos) son comentarios y se ignoran.

| Evento | `data` | Qué hace el cliente |
|---|---|---|
| `status` | `stage` (`queue` o `tool`), `message`, `position` o `tool` | Mostrar el aviso ("En cola (posición 1)…", "Buscando artículos en PubMed…") |
| `delta` | `text` | Agregar el texto a lo mostrado (es provisional) |
| `reset` | `{}` | Borrar el texto provisional |
| `done` | La respuesta completa (tabla anterior) | **Reemplazar** el texto provisional por `answer` y mostrar `notices` |
| `error` | `message` | Mostrar el error; la conversación queda como antes de la pregunta |

Un `reset` también llega cuando el asistente escribió una respuesta sin
consultar herramientas y la comprobación interna la descarta: o la escribe
de nuevo con evidencias, o la reemplaza por una respuesta fija (consejo
médico personal, o una pregunta de genómica sin evidencia). En el segundo
caso no llegan más `delta`: la respuesta fija llega en `done`.

Salvo después de un `reset`, el texto provisional es el comienzo de `answer`. Le falta, como mucho,
la última palabra, que el filtro retiene por si está incompleta, y las
referencias, que llegan con `done`. Por eso, al reemplazarlo no se nota un salto.
El filtro también retiene la oración en curso si nombra una herramienta interna o
le indica algo al usuario ("puedes…"): esa oración aparece entera al terminar, ya
reescrita ("pídemelo y lo consulto en GenomIA"), así que el nombre interno de una
herramienta nunca se muestra. Excepción: las correcciones de frases de memoria
(nombre completo de un gen, "un solo nucleótido") solo se aplican en `answer`; en
esas respuestas el texto provisional puede diferir y `done` lo corrige.

Una sesión típica de streaming:

```
event: status
data: {"stage": "tool", "tool": "consultar_frecuencia_poblacional", "message": "Consultando frecuencias poblacionales…"}

event: delta
data: {"text": "La"}

event: delta
data: {"text": " frecuencia"}

...

event: done
data: {"session_id": "...", "turn_index": 0, "answer": "La frecuencia ... [1].\n\nReferencias:\n[1] ...", "citations": [...], ...}
```

## Errores y qué hacer

| Código | Significado | Qué hacer |
|---|---|---|
| 401 | Falta la clave o no es válida | Revisar la configuración del backend |
| 404 | La conversación no existe o caducó | Crear una nueva (el historial anterior se perdió) |
| 409 | La conversación ya está respondiendo otra pregunta | Esperar la respuesta anterior; una pregunta a la vez por conversación |
| 422 | Pregunta vacía o demasiado larga | Validar antes de enviar |
| 429 | Demasiadas preguntas por minuto de ese usuario o conversación | Esperar los segundos de `Retry-After` y avisar al usuario |
| 503 | Cola llena, demasiadas conversaciones, o Ollama o la base no responden | Reintentar más tarde (por ejemplo, tras 10, 30 y 60 s) y revisar `/v1/health` |

Si el cliente cierra la conexión a mitad de una respuesta, la API detiene la
generación (libera la GPU) y la pregunta no queda en el historial de la
conversación.

Las respuestas pueden tardar: en la V100S, con un usuario, el primer texto
llega a los ~4 s y la respuesta completa a los ~12 s (medido con streaming);
en la Tesla P40, que hoy corre con Vulkan y no con CUDA, la mediana es 15,3 s;
en el Mac una pregunta con PubMed puede pasar de un minuto. Conviene usar un timeout de lectura de varios minutos.

## Ejemplos

- **curl:**

  ```bash
  SID=$(curl -s -X POST localhost:8000/v1/sessions -H "Authorization: Bearer $GENOMIA_API_KEY" | python -c 'import json,sys; print(json.load(sys.stdin)["session_id"])')
  curl -N -X POST localhost:8000/v1/sessions/$SID/messages/stream \
    -H "Authorization: Bearer $GENOMIA_API_KEY" -H "Content-Type: application/json" \
    -d '{"message": "¿Cuál es la frecuencia de rs1042522 en la población Cohorte chilena sintética - Total?"}'
  ```

- **JavaScript** (Node 18+, para el backend):
  [`docs/examples/genomin_client.mjs`](examples/genomin_client.mjs). La
  función `ask()` lee el streaming con `fetch` y entrega en cada momento el
  texto que se debe mostrar. `EventSource` del navegador no sirve aquí: solo
  hace `GET` y no permite enviar la clave.

  ```bash
  GENOMIA_API_KEY=... node docs/examples/genomin_client.mjs "¿Qué es rs671?"
  ```

- **Python:** [`scripts/api_client.py`](../scripts/api_client.py), un chat de
  terminal que usa solo `requests`.

  ```bash
  GENOMIA_API_KEY=... python scripts/api_client.py
  ```

Los dos ejemplos se prueban automáticamente contra la API servida por uvicorn
(`tests/test_api_client.py`).

## Cómo funciona por dentro

- **Cola** (`Gate`): hasta `GENOMIA_MAX_CONCURRENT` preguntas usan el LLM a
  la vez y hasta `GENOMIA_MAX_QUEUE` esperan en orden de llegada. El tiempo
  de espera queda en el registro del turno (`queue_ms`).
- **Conversaciones** en memoria, con caducidad por inactividad.
- **Un hilo por pregunta** (`TurnRun`): el flujo es bloqueante (psycopg,
  requests, Ollama). Si el cliente se desconecta, el hilo cierra
  `stream_answer`, que corta la llamada a Ollama y deshace el turno
  (`status` `cancelled` en el registro).
- Los turnos de la API quedan en `logs/turns.jsonl` con `channel` `api`.

## Pruebas con el modelo real

2026-12-15, Mac M4, qwen3:8b con caché KV `q8_0`:

| Caso | Resultado medido |
|---|---|
| C-001, un usuario | Aviso de herramienta a los 3,1 s, primer texto a los 5,9 s, respuesta completa a los 17,9 s |
| A-001 y C-001 a la vez | El segundo recibió "En cola (posición 1)", esperó 32,1 s y luego respondió normalmente |
| Segunda pregunta en la misma conversación mientras responde | HTTP 409 |
| Desconexión tras 5 trozos (E-001) | Turno `cancelled`; la llamada a Ollama terminó en el momento de la desconexión; la cola quedó libre |

## En el clúster

`scripts/genomia.sbatch python api.py` levanta Ollama y la API en un nodo con
GPU (ver `README.md`, "API en el clúster"). La API escucha solo en
`127.0.0.1` del nodo, en un puerto propio del usuario; por ahora se llega a
ella con un túnel SSH, que el trabajo muestra en su log.

**Número de preguntas a la vez:** en la V100S, `OLLAMA_NUM_PARALLEL=2` si
se esperan pocos usuarios simultáneos y 4 si suelen ser 4 o más (ver la
prueba de carga). `genomia.sbatch` usa el mismo valor como
`GENOMIA_MAX_CONCURRENT`. Para la P40 no hay recomendación: Ollama la usa con
Vulkan (ver abajo).

### Prueba de carga en la V100S (2026-12-16)

`scripts/load_test.py` en el nodo `v100` (Tesla V100S, **CUDA** según el log
de Ollama), qwen3:8b, valores por omisión de Ollama salvo
`OLLAMA_NUM_PARALLEL`, preguntas A-001, B-001, C-001 y D-001, 2 rondas por
nivel. Pruebas `carga-v100s-par{1,2,4}-2026-12-16`. Todo medido:

| En paralelo | Usuarios | Primer texto mediana / máx. | Total mediana / máx. | Cola máx. | tok/s por usuario | tok/s total | Memoria GPU |
|---|---|---|---|---|---|---|---|
| 1 | 1 | 4,2 / 4,4 s | 12,2 / 13,0 s | 0 s | 37,0 | 27,9 | 7,7 GB |
| 1 | 2 | 7,1 / 16,1 s | 14,5 / 23,6 s | 11,9 s | 37,2 | 31,3 | |
| 1 | 4 | 17,5 / 31,7 s | 23,3 / 38,8 s | 29,7 s | 39,6 | 32,5 | |
| 2 | 1 | 3,3 / 4,0 s | 10,8 / 12,3 s | 0 s | 38,9 | 31,4 | 10,0 GB |
| 2 | 2 | 4,6 / 6,0 s | 12,7 / 14,2 s | 0 s | 32,6 | 48,0 | |
| 2 | 4 | 10,7 / 17,4 s | 16,8 / 25,0 s | 13,3 s | 34,9 | 49,0 | |
| 4 | 1 | 4,1 / 4,5 s | 12,2 / 12,3 s | 0 s | 35,9 | 28,2 | 14,9 GB |
| 4 | 2 | 5,9 / 6,9 s | 18,9 / 22,1 s | 0 s | 19,2 | 31,7 | |
| 4 | 4 | 7,9 / 10,2 s | 19,6 / 21,2 s | 0 s | 21,8 | 59,2 | |

"tok/s total" es lo que escriben todos los usuarios juntos dividido por el
tiempo de pared del nivel (incluye herramientas y lectura del contexto).

- **De uno en uno**, con 4 usuarios el último espera hasta 30 s en la cola y
  recibe la respuesta completa a los 39 s.
- **2 en paralelo** es lo mejor con 1 o 2 usuarios (respuesta completa en
  13 / 14 s con 2 usuarios) y sigue bien con 4 (17 / 25 s, 49 tok/s en total).
- **4 en paralelo** es lo mejor con 4 usuarios: nadie espera, el primer texto
  llega antes de 11 s y la respuesta completa antes de 22 s (59 tok/s en
  total). Con 2 usuarios, en cambio, es peor que 2 en paralelo (19 frente a
  33 tok/s por usuario). Lo mismo se vio en la P40, así que no depende de
  Vulkan; la causa no se investigó.
- **Recomendación:** 2 en paralelo si se esperan pocos usuarios a la vez; 4
  si suelen ser 4 o más. Depende de cuántos usuarios simultáneos tendrá
  GenomIA, que está por acordar.
- **Texto:** con CUDA, la misma pregunta con el mismo contexto puede dar otro
  texto **incluso de uno en uno**: en 1 en paralelo, D-001 cambió respecto a
  `cluster-v100s-2026-12-12` en sus 3 repeticiones; en total cambiaron 3, 5 y
  4 respuestas con el mismo contexto (1, 2 y 4 en paralelo). Se supone, sin
  verificar, que el resultado depende de lo que Ollama tiene guardado de la
  pregunta anterior. Es coherente con lo medido el 2026-12-19: repitiendo
  las 177 preguntas de `preguntas-v2` en el **mismo orden**, de una en una,
  las respuestas con el mismo contexto fueron idénticas (temperatura 0);
  en la prueba de carga las preguntas anteriores eran otras. Comparar
  textos no sirve, entonces, para elegir el
  nivel: si se adopta 2 o 4 en paralelo, hay que correr la evaluación de 93
  preguntas con esa configuración y juzgar las respuestas que cambien.

La muestra es chica (4 preguntas, 42 respuestas por prueba): diferencias de
pocos segundos pueden ser ruido.

### La P40 corre con Vulkan, no con CUDA

El log de Ollama de todos los trabajos en la P40 dice `NVIDIA driver too old
... driver=560 required_driver="570 or newer"`: Ollama 0.40.11 exige un
driver NVIDIA 570 o más nuevo para la P40 (compute 6.1), y el nodo `wuruwe`
tiene el 560. Ollama cae entonces a Vulkan, más lento en NVIDIA. Pasó en
**todos** los trabajos en la P40 (desde el 2026-12-09), incluida la corrida de
referencia `cluster-p40-2026-12-10`; `genomia.sbatch` lo avisa desde el
2026-12-13 y, desde el 2026-12-16, muestra esta causa.

La prueba de carga en la P40 (2026-12-16, `carga-p40-par{1,2,4}-2026-12-16`)
mide entonces Vulkan, no la tarjeta con CUDA, y **no sirve para elegir el
número de preguntas a la vez en la P40**. Medido con Vulkan y 4 usuarios: de
uno en uno, respuesta completa en 56 s de mediana y 86 s de máximo; 2 en
paralelo, 42 / 62 s y 19,7 tok/s en total (14,1 de uno en uno); 4 en
paralelo, 57 / 65 s, el mismo total que 2. Con 1 y 2 en paralelo, igual
contexto dio el mismo texto que la referencia; con 4, cambiaron 5 de 8.

Para usar CUDA en la P40 hay que actualizar el driver del nodo (gestión con
los administradores del clúster) o encontrar una versión de Ollama que admita
el driver 560 con la P40 (sin verificar).

## Pendiente

- Definir cómo llega la plataforma al nodo del clúster (puertos, límite de
  tiempo de los trabajos de Slurm, servidor permanente).
- Elegir 2 o 4 preguntas a la vez según los usuarios simultáneos esperados y
  evaluar las 93 preguntas con esa configuración.
- La P40 usa Vulkan (driver antiguo): sin CUDA, sus medidas de velocidad no
  representan la tarjeta.
- La base de prueba tiene frecuencias chilenas **sintéticas** (`SYN_CHL_*`);
  la base oficial aún no está en producción.
