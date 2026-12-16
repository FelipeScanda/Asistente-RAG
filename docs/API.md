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
| `GENOMIA_MAX_CONCURRENT` | `1` | Preguntas procesadas a la vez (igual a `OLLAMA_NUM_PARALLEL`; en la P40 se recomienda 2) |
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

**Recomendado en la P40: 2 preguntas a la vez**
(`--export=ALL,OLLAMA_NUM_PARALLEL=2`; `genomia.sbatch` usa el mismo valor
como `GENOMIA_MAX_CONCURRENT`). Ver la prueba de carga más abajo.

### Prueba de carga en la P40 (2026-12-16)

`scripts/load_test.py` en `wuruwe` (Tesla P40), qwen3:8b, valores por
omisión de Ollama salvo `OLLAMA_NUM_PARALLEL`, preguntas A-001, B-001, C-001 y
D-001, 2 rondas por nivel. Pruebas `carga-p40-par{1,2,4}-2026-12-16`. Todo
medido:

| En paralelo | Usuarios | Primer texto mediana / máx. | Total mediana / máx. | Cola máx. | tok/s por usuario | tok/s total | Memoria GPU |
|---|---|---|---|---|---|---|---|
| 1 | 1 | 11,0 / 11,9 s | 26,1 / 27,1 s | 0 s | 18,0 | 12,8 | 7,2 GB |
| 1 | 2 | 14,7 / 34,7 s | 30,8 / 49,4 s | 25,5 s | 17,6 | 13,9 | |
| 1 | 4 | 43,7 / 70,1 s | 55,7 / 85,7 s | 63,1 s | 17,5 | 14,1 | |
| 2 | 1 | 9,3 / 9,8 s | 24,4 / 25,1 s | 0 s | 18,0 | 13,7 | 9,6 GB |
| 2 | 2 | 13,6 / 16,5 s | 32,6 / 34,3 s | 0 s | 13,9 | 17,8 | |
| 2 | 4 | 22,2 / 44,1 s | 41,9 / 61,7 s | 32,4 s | 13,1 | 19,7 | |
| 4 | 1 | 9,4 / 10,1 s | 25,6 / 26,2 s | 0 s | 17,1 | 13,1 | 14,4 GB |
| 4 | 2 | 14,4 / 18,0 s | 43,8 / 50,3 s | 0 s | 8,3 | 13,6 | |
| 4 | 4 | 20,8 / 29,7 s | 57,4 / 65,4 s | 0 s | 7,7 | 19,7 | |

"tok/s total" es lo que escriben todos los usuarios juntos dividido por el
tiempo de pared del nivel (incluye herramientas y lectura del contexto).

- **De uno en uno no escala:** con 4 usuarios, el último espera hasta 63 s en
  la cola y recibe la respuesta completa a los 86 s.
- **2 en paralelo** producen un 40 % más de texto en total (19,7 frente a
  14,1 tok/s); cada respuesta se escribe más lento (13 frente a 18 tok/s).
  Con 4 usuarios, la respuesta completa baja a 42 s de mediana (56 s de uno
  en uno) y a 62 s de máximo (86 s).
- **4 en paralelo** no producen más que 2 (19,7 tok/s): reparten la misma
  capacidad entre más preguntas (~8 tok/s cada una). Nadie espera en la cola
  y el primer texto llega antes (máximo de 30 s frente a 44 s), pero la
  respuesta completa tarda más (57 s de mediana). Con 2 usuarios es peor que
  2 en paralelo (8,3 frente a 13,9 tok/s por usuario); la causa no se
  investigó.
- **Texto:** con 1 y 2 en paralelo, toda respuesta con el mismo contexto que
  `cluster-p40-2026-12-10` fue idéntica a ella. Con 4 en paralelo, 5 de las
  8 respuestas del nivel de 4 usuarios cambiaron con el mismo contexto
  (generar varias a la vez cambia levemente los cálculos). Una revisión
  rápida de las dos que más cambiaron (B-001, A-001) no encontró nada sin
  respaldo; no se juzgaron con ASTRID.
- **Decisión:** 2 en paralelo en la P40: la misma capacidad que 4, respuestas
  completas más rápidas y el mismo texto que la referencia. 4 en paralelo
  solo convendría si se esperan muchos usuarios a la vez y pesa más que el
  texto empiece antes.

Precauciones: la muestra es chica (4 preguntas, 42 respuestas) y diferencias
de pocos segundos pueden ser ruido. Con un usuario, la escritura fue de
17–18 tok/s, frente a 21 tok/s en la evaluación en la misma P40 (no se
verificó si había otro trabajo en el nodo). En los tres trabajos, la primera
A-001 medida, justo después del calentamiento con la misma pregunta, eligió
otros argumentos (`limite`); se supone, sin verificar, que Ollama reutiliza el
cálculo guardado de un prompt idéntico y eso altera levemente el resultado.

## Pendiente

- Definir cómo llega la plataforma al nodo del clúster (puertos, límite de
  tiempo de los trabajos de Slurm, servidor permanente).
- Repetir la prueba de carga en la V100S, que escribe casi el doble de
  rápido: el número de preguntas a la vez podría ser otro.
- La base de prueba tiene frecuencias chilenas **sintéticas** (`SYN_CHL_*`);
  la base oficial aún no está en producción.
