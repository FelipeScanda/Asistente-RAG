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
| `GENOMIA_MAX_CONCURRENT` | `1` | Preguntas procesadas a la vez (igual a `OLLAMA_NUM_PARALLEL`) |
| `GENOMIA_MAX_QUEUE` | `8` | Preguntas que pueden esperar turno |
| `GENOMIA_SESSION_TTL_MINUTES` | `30` | Caducidad de una conversación sin uso |
| `GENOMIA_MAX_SESSIONS` | `100` | Conversaciones abiertas a la vez |
| `GENOMIA_MAX_QUESTION_CHARS` | `2000` | Largo máximo de una pregunta |

## Rutas

Todas, salvo `/v1/health`, exigen `Authorization: Bearer <clave>`.

| Método | Ruta | Qué hace |
|---|---|---|
| `GET` | `/v1/health` | Estado de Ollama (y del modelo) y de la base; 503 si falta alguno |
| `POST` | `/v1/sessions` | Crea una conversación → `{"session_id", "expires_after_seconds"}` |
| `DELETE` | `/v1/sessions/{id}` | Cierra la conversación (204) |
| `POST` | `/v1/sessions/{id}/messages` | `{"message": "..."}` → respuesta completa en JSON |
| `POST` | `/v1/sessions/{id}/messages/stream` | `{"message": "..."}` → respuesta por SSE |

### Respuesta (JSON y evento `done`)

| Campo | Contenido |
|---|---|
| `answer` | Respuesta oficial, con "Referencias", "Fuentes consultadas" o "Artículos encontrados en PubMed" agregadas por el código |
| `citations` | Evidencias citadas: `id` (el `[n]` del texto), `source_type`, `citation`, `url` (o `null`) |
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

El texto provisional siempre es el comienzo de `answer`. Le falta, como mucho,
la última palabra, que el filtro retiene por si está incompleta, y las
referencias, que llegan con `done`. Por eso, al reemplazarlo no se nota un salto.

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
| 503 | Cola llena, demasiadas conversaciones, o Ollama o la base no responden | Reintentar más tarde (por ejemplo, tras 10, 30 y 60 s) y revisar `/v1/health` |

Si el cliente cierra la conexión a mitad de una respuesta, la API detiene la
generación (libera la GPU) y la pregunta no queda en el historial de la
conversación.

Las respuestas pueden tardar: en la Tesla P40 la mediana medida es 15,3 s
(hasta el primer texto se estiman ~6 s, a partir de los tiempos de la
evaluación; falta medirlo con streaming), y en el Mac una pregunta con PubMed
puede pasar de un minuto. Conviene usar un timeout de lectura de varios minutos.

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

## Pendiente

- Definir cómo llega la plataforma al nodo del clúster (puertos, límite de
  tiempo de los trabajos de Slurm, servidor permanente).
- Medir varias preguntas en paralelo (`OLLAMA_NUM_PARALLEL`) en la P40 y la
  V100S con `scripts/load_test.py` para elegir `GENOMIA_MAX_CONCURRENT`.
- La base de prueba tiene frecuencias chilenas **sintéticas** (`SYN_CHL_*`);
  la base oficial aún no está en producción.
