"""API HTTP de Genomin para la plataforma GenomIA.

Ejecutar (una sola instancia: las conversaciones viven en memoria):
    python api.py

Rutas (todas menos /v1/health exigen ``Authorization: Bearer <GENOMIA_API_KEY>``):

- ``GET  /v1/health``: estado de Ollama y de la base.
- ``POST /v1/sessions``: crea una conversación.
- ``DELETE /v1/sessions/{id}``: la cierra.
- ``POST /v1/sessions/{id}/messages``: pregunta; respuesta completa en JSON.
- ``POST /v1/sessions/{id}/messages/stream``: pregunta; respuesta por SSE.

Las dos rutas de preguntas aceptan la cabecera opcional ``X-GenomIA-User``
(identificador del usuario en la plataforma, sin datos personales): el
límite de preguntas por minuto (``GENOMIA_RATE_PER_MINUTE``) se cuenta por
usuario si llega y, si no, por conversación. Al superarlo se responde 429
con ``Retry-After``.

Cómo se procesa una pregunta:

1. ``Gate`` limita cuántas preguntas usan el LLM a la vez
   (``GENOMIA_MAX_CONCURRENT``) y cuántas pueden esperar
   (``GENOMIA_MAX_QUEUE``). Mientras espera, el streaming informa la posición.
2. ``TurnRun`` ejecuta ``public_events(stream_answer(...))`` en un hilo propio
   (el flujo usa psycopg, requests y Ollama, que son bloqueantes) y pasa los
   eventos al servidor por una cola de asyncio. Si el cliente se desconecta,
   el servidor marca ``cancel`` y el mismo hilo cierra el generador: así se
   corta la llamada a Ollama y el turno se deshace (``status`` "cancelled").
3. Al terminar el hilo se libera el turno de la cola y la conversación.
"""

import asyncio
import hmac
import json
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field

import requests
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

import config
import rag
from search_variant import connect
from stream_filter import public_events

logger = logging.getLogger("genomia.api")

# Cada cuánto se revisa si el cliente sigue conectado mientras no hay eventos,
# y cada cuánto se envía un comentario SSE para que los proxies no corten.
POLL_SECONDS = 1.0
KEEPALIVE_SECONDS = 15.0


@dataclass
class ApiSettings:
    api_key: str = config.API_KEY
    max_concurrent: int = config.API_MAX_CONCURRENT
    max_queue: int = config.API_MAX_QUEUE
    session_ttl_seconds: float = config.API_SESSION_TTL_MINUTES * 60
    max_sessions: int = config.API_MAX_SESSIONS
    max_question_chars: int = config.API_MAX_QUESTION_CHARS
    rate_per_minute: int = config.API_RATE_PER_MINUTE


# --- Cola de turnos -----------------------------------------------------------

class QueueFull(Exception):
    pass


class Gate:
    """Limita las preguntas simultáneas y ordena las que esperan (FIFO).

    Solo se usa desde el hilo del servidor (asyncio), así que no necesita
    candados. Cada turno recibe un ``Future``: resuelto = puede empezar.
    """

    def __init__(self, limit, max_queue):
        self.limit = limit
        self.max_queue = max_queue
        self.active = 0
        self.waiting = deque()

    def is_full(self):
        return self.active >= self.limit and len(self.waiting) >= self.max_queue

    def enter(self):
        loop = asyncio.get_running_loop()
        ticket = loop.create_future()
        if self.active < self.limit and not self.waiting:
            self.active += 1
            ticket.set_result(True)
        elif len(self.waiting) >= self.max_queue:
            raise QueueFull()
        else:
            self.waiting.append(ticket)
        return ticket

    def position(self, ticket):
        """1 = el próximo en entrar; 0 = ya no está esperando."""

        try:
            return self.waiting.index(ticket) + 1
        except ValueError:
            return 0

    def release(self):
        """Un turno terminó: su lugar pasa al primero que espera."""

        while self.waiting:
            ticket = self.waiting.popleft()
            if not ticket.done():
                ticket.set_result(True)
                return
        self.active -= 1

    def abandon(self, ticket):
        """El cliente se fue antes de usar su lugar."""

        if ticket in self.waiting:
            self.waiting.remove(ticket)
        elif ticket.done() and not ticket.cancelled():
            self.release()


# --- Límite de preguntas por minuto -------------------------------------------

class RateLimiter:
    """Ventana deslizante: a lo más ``limit`` preguntas por ``window`` segundos.

    *Learning LangChain*, cap. 9: ``Gate`` limita cuántas preguntas corren a
    la vez, pero no cuántas hace cada usuario; un script o un bucle del
    cliente podía ocupar la cola entera. Solo se usa desde el hilo del
    servidor (asyncio), como ``Gate``. ``limit`` 0 lo desactiva.
    """

    def __init__(self, limit, window=60.0, clock=time.monotonic):
        self.limit = limit
        self.window = window
        self.clock = clock
        self.calls = {}

    def check(self, key):
        """Registra una pregunta de ``key``; devuelve 0 o los segundos a esperar."""

        if self.limit <= 0:
            return 0
        now = self.clock()
        calls = self.calls.setdefault(key, deque())
        while calls and now - calls[0] >= self.window:
            calls.popleft()
        if len(calls) >= self.limit:
            return max(1, int(self.window - (now - calls[0])) + 1)
        calls.append(now)
        # Sin ventanas vacías acumuladas: las claves sin preguntas recientes
        # se olvidan.
        for stale in [k for k, v in self.calls.items() if not v or now - v[-1] >= self.window]:
            del self.calls[stale]
        return 0


# --- Conversaciones -------------------------------------------------------------

class TooManySessions(Exception):
    pass


@dataclass
class SessionEntry:
    session: rag.Session = field(default_factory=rag.Session)
    last_used: float = field(default_factory=time.monotonic)
    busy: bool = False


class SessionStore:
    """Conversaciones en memoria, con caducidad por inactividad."""

    def __init__(self, ttl_seconds, max_sessions):
        self.ttl_seconds = ttl_seconds
        self.max_sessions = max_sessions
        self.entries = {}

    def purge(self):
        now = time.monotonic()
        expired = [
            key for key, entry in self.entries.items()
            if not entry.busy and now - entry.last_used > self.ttl_seconds
        ]
        for key in expired:
            del self.entries[key]

    def create(self):
        self.purge()
        if len(self.entries) >= self.max_sessions:
            raise TooManySessions()
        entry = SessionEntry()
        self.entries[entry.session.session_id] = entry
        return entry

    def get(self, session_id):
        self.purge()
        return self.entries.get(session_id)


# --- Ejecución de un turno en un hilo ----------------------------------------------

_END = object()


class TurnRun:
    """Ejecuta un turno en un hilo y entrega sus eventos públicos por una cola."""

    def __init__(self, entry, question, extra, on_finish):
        self.loop = asyncio.get_running_loop()
        self.queue = asyncio.Queue()
        self.cancel = threading.Event()
        self.entry = entry
        self.question = question
        self.extra = extra
        self.on_finish = on_finish
        self.thread = threading.Thread(target=self._work, daemon=True)

    def start(self):
        self.thread.start()

    def _put(self, item):
        self.loop.call_soon_threadsafe(self.queue.put_nowait, item)

    def _work(self):
        events = public_events(
            rag.stream_answer(self.question, self.entry.session, self.extra),
            leak_check=lambda raw: rag.reveals_system_prompt(raw, threshold=1),
        )
        try:
            for event in events:
                if self.cancel.is_set():
                    break
                self._put(event)
        except Exception as error:
            logger.exception("Falló el turno")
            self._put({"type": "error", "error": type(error).__name__})
        finally:
            # Si se salió antes de "done", cierra stream_answer en este mismo
            # hilo: corta Ollama y deshace el turno.
            events.close()
            self._put(_END)
            self.loop.call_soon_threadsafe(self.on_finish)


# --- Formato de las respuestas ------------------------------------------------------

def public_turn(record, entry):
    """Lo que la API entrega de un turno (sin el registro interno completo)."""

    citations = []
    for number in record["cited_ids"]:
        item = entry.session.evidence.get(number)
        if item is not None:
            citations.append({
                "id": number,
                "source_type": item.get("source_type"),
                "citation": item.get("citation"),
                "url": item.get("url"),
            })
    return {
        "session_id": record["session_id"],
        "turn_index": record["turn_index"],
        "answer": record["answer"],
        "citations": citations,
        "notices": list(dict.fromkeys(record["notices"])),
        "tools": [c["name"] for c in record["tool_calls"] if c["status"] in ("ok", "error")],
        "model": record["llm_model"],
        "prompt_version": record["prompt_version"],
        "latency_ms": record["latency_ms"],
        "answer_first_token_ms": record.get("answer_first_token_ms"),
        "queue_ms": record.get("queue_ms"),
    }


def error_message(error_name):
    return (
        f"No se pudo procesar la pregunta ({error_name}). "
        "Revisa que Ollama y la base de datos estén disponibles."
    )


def sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class Question(BaseModel):
    message: str = Field(
        min_length=1,
        description="Pregunta del usuario (texto libre).",
        examples=["¿Cuál es la frecuencia de rs1042522 en la población chilena?"],
    )

    @field_validator("message")
    @classmethod
    def strip_message(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("La pregunta no puede estar vacía.")
        return value


# Esquemas de las respuestas: FastAPI los muestra en /docs y /openapi.json,
# que sirven de contrato para la plataforma GenomIA.

class Citation(BaseModel):
    id: int = Field(description="Número [n] citado en la respuesta.")
    source_type: str | None = Field(
        description=("genomia_variant, genomia_frequency, genomia_comparison, genomia_population, "
                     "genomia_gene_summary, genomia_release, pubmed, sequence_ontology, "
                     "nhgri_glossary o clinvar_docs."),
    )
    citation: str | None = Field(description="Referencia que se muestra al usuario.")
    url: str | None = Field(description="Enlace verificado por el código (PubMed, SO, NHGRI, ClinVar) o null.")


class TurnResponse(BaseModel):
    session_id: str
    turn_index: int = Field(description="Número del turno en la conversación (desde 0).")
    answer: str = Field(
        description=(
            "Respuesta oficial. Las referencias (\"Referencias\", \"Fuentes "
            "consultadas\", \"Artículos encontrados en PubMed\") las agrega el código."
        ),
    )
    citations: list[Citation]
    notices: list[str] = Field(description="Avisos de privacidad (frecuencias enmascaradas).")
    tools: list[str] = Field(description="Herramientas ejecutadas en el turno.")
    model: str
    prompt_version: str
    latency_ms: int
    answer_first_token_ms: int | None = Field(
        description="Desde la pregunta hasta el primer texto de la respuesta final.",
    )
    queue_ms: int | None = Field(description="Tiempo de espera en la cola.")


class SessionCreated(BaseModel):
    session_id: str
    expires_after_seconds: float = Field(description="Caduca tras este tiempo sin uso.")


class Health(BaseModel):
    status: str = Field(description="ok o degraded.")
    ollama: bool = Field(description="Ollama responde y tiene el modelo configurado.")
    database: bool
    model: str
    prompt_version: str
    active: int = Field(description="Preguntas en proceso.")
    queued: int = Field(description="Preguntas esperando turno.")


class ErrorDetail(BaseModel):
    detail: str


def _errors(*codes):
    descriptions = {
        401: "Falta la clave de la API o no es válida.",
        404: "La conversación no existe o caducó: crea una nueva.",
        409: "La conversación ya está respondiendo otra pregunta.",
        422: "Pregunta vacía o demasiado larga.",
        429: "Demasiadas preguntas por minuto de este usuario o conversación.",
        503: "Cola llena, demasiadas conversaciones o fallo de Ollama o de la base.",
    }
    return {code: {"model": ErrorDetail, "description": descriptions[code]} for code in codes}


SSE_DESCRIPTION = """Respuesta por Server-Sent Events (`text/event-stream`).

Cada evento tiene la forma `event: <tipo>` + `data: <json>`:

- `status`: `{"stage": "queue", "position": 1, "message": "En cola (posición 1)…"}`
  o `{"stage": "tool", "tool": "...", "message": "Buscando artículos en PubMed…"}`.
- `delta`: `{"text": "..."}` texto provisional ya filtrado; agregarlo a lo mostrado.
- `reset`: `{}` borrar el texto provisional mostrado.
- `done`: igual que la respuesta JSON de `/messages`; su `answer` **reemplaza**
  al texto provisional.
- `error`: `{"message": "..."}`.

Las líneas que empiezan con `:` (`: keepalive`) son comentarios: ignorarlas.
"""


# --- Aplicación ------------------------------------------------------------------

def create_app(settings=None):
    settings = settings or ApiSettings()
    if not settings.api_key:
        raise RuntimeError("Define GENOMIA_API_KEY: la API no inicia sin clave.")

    app = FastAPI(
        title="Genomin API",
        version="1.0",
        description="Asistente RAG de GenomIA: respuestas con evidencias citadas.",
    )
    gate = Gate(settings.max_concurrent, settings.max_queue)
    store = SessionStore(settings.session_ttl_seconds, settings.max_sessions)
    limiter = RateLimiter(settings.rate_per_minute)
    app.state.gate = gate
    app.state.store = store
    app.state.limiter = limiter
    app.state.settings = settings

    def require_key(authorization: str | None = Header(default=None)):
        expected = f"Bearer {settings.api_key}".encode()
        if authorization is None or not hmac.compare_digest(authorization.encode(), expected):
            raise HTTPException(
                status_code=401,
                detail="Falta la clave de la API o no es válida.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    def open_entry(session_id):
        """Busca la conversación y comprueba que no esté respondiendo otra pregunta."""

        entry = store.get(session_id)
        if entry is None:
            raise HTTPException(404, "La conversación no existe o caducó.")
        if entry.busy:
            raise HTTPException(409, "La conversación ya está respondiendo otra pregunta.")
        return entry

    def check_question(question):
        if len(question.message) > settings.max_question_chars:
            raise HTTPException(
                422, f"La pregunta supera {settings.max_question_chars} caracteres.",
            )

    def check_rate(session_id, user):
        """429 si el usuario (o la conversación, sin usuario) superó su límite."""

        key = f"usuario:{user.strip()}" if user and user.strip() else f"sesion:{session_id}"
        wait = limiter.check(key)
        if wait:
            raise HTTPException(
                429,
                "Demasiadas preguntas seguidas; espera un momento antes de volver a preguntar.",
                headers={"Retry-After": str(wait)},
            )

    def finisher(entry):
        def finish():
            gate.release()
            entry.busy = False
            entry.last_used = time.monotonic()
        return finish

    def abandon(entry, ticket):
        gate.abandon(ticket)
        entry.busy = False
        entry.last_used = time.monotonic()

    @app.get("/v1/health", response_model=Health, responses={503: {"model": Health}})
    async def health(response: Response):
        """Estado de Ollama y de la base (sin clave). 503 si falta alguno."""
        def check():
            ollama = database = False
            try:
                tags = requests.get(f"{config.OLLAMA_BASE_URL}/api/tags", timeout=3)
                names = {model.get("name") for model in tags.json().get("models", [])}
                ollama = tags.ok and config.LLM_MODEL in names
            except (requests.RequestException, ValueError):
                pass
            try:
                with connect() as conn:
                    conn.execute("SELECT 1")
                database = True
            except Exception:
                pass
            return ollama, database

        ollama, database = await asyncio.to_thread(check)
        ok = ollama and database
        response.status_code = 200 if ok else 503
        return {
            "status": "ok" if ok else "degraded",
            "ollama": ollama,
            "database": database,
            "model": config.LLM_MODEL,
            "prompt_version": rag.PROMPT_VERSION,
            "active": gate.active,
            "queued": len(gate.waiting),
        }

    @app.post("/v1/sessions", status_code=201, response_model=SessionCreated,
              responses=_errors(401, 503), dependencies=[Depends(require_key)])
    async def create_session():
        """Crea una conversación. Las preguntas siguientes la usan como historial."""
        try:
            entry = store.create()
        except TooManySessions:
            raise HTTPException(503, "Hay demasiadas conversaciones abiertas; intenta más tarde.")
        return {
            "session_id": entry.session.session_id,
            "expires_after_seconds": settings.session_ttl_seconds,
        }

    @app.delete("/v1/sessions/{session_id}", status_code=204,
                responses=_errors(401, 404, 409), dependencies=[Depends(require_key)])
    async def delete_session(session_id: str):
        """Cierra una conversación y borra su historial."""
        open_entry(session_id)
        del store.entries[session_id]

    @app.post("/v1/sessions/{session_id}/messages", response_model=TurnResponse,
              responses=_errors(401, 404, 409, 422, 429, 503), dependencies=[Depends(require_key)])
    async def ask(session_id: str, question: Question,
                  x_genomia_user: str | None = Header(default=None)):
        """Pregunta y espera la respuesta completa."""
        entry = open_entry(session_id)
        check_question(question)
        check_rate(session_id, x_genomia_user)
        try:
            ticket = gate.enter()
        except QueueFull:
            raise HTTPException(503, "Genomin está ocupado; intenta en unos minutos.")

        entry.busy = True
        queued = time.perf_counter()
        try:
            await asyncio.shield(ticket)
        except BaseException:
            abandon(entry, ticket)
            raise

        extra = {"channel": "api", "queue_ms": round((time.perf_counter() - queued) * 1000)}
        run = TurnRun(entry, question.message, extra, finisher(entry))
        run.start()
        try:
            while True:
                item = await run.queue.get()
                if item is _END:
                    raise HTTPException(503, error_message("sin respuesta"))
                if item["type"] == "done":
                    return public_turn(item["record"], entry)
                if item["type"] == "error":
                    raise HTTPException(503, error_message(item["error"]))
        finally:
            run.cancel.set()

    @app.post(
        "/v1/sessions/{session_id}/messages/stream",
        response_class=StreamingResponse,
        responses={
            200: {"content": {"text/event-stream": {}}, "description": SSE_DESCRIPTION},
            **_errors(401, 404, 409, 422, 429, 503),
        },
        dependencies=[Depends(require_key)],
    )
    async def ask_stream(session_id: str, question: Question, request: Request,
                         x_genomia_user: str | None = Header(default=None)):
        """Pregunta y recibe la respuesta por streaming (SSE)."""
        # Estas comprobaciones van antes de empezar a responder, para usar
        # códigos HTTP (404, 409, 422, 429, 503) en lugar de un evento de error.
        entry = open_entry(session_id)
        check_question(question)
        check_rate(session_id, x_genomia_user)
        if gate.is_full():
            raise HTTPException(503, "Genomin está ocupado; intenta en unos minutos.")

        async def events():
            # El lugar en la cola se pide aquí (y no antes) para que, si el
            # cliente se desconecta antes de empezar, nada quede reservado.
            if entry.busy:
                yield sse("error", {"message": "La conversación ya está respondiendo otra pregunta."})
                return
            try:
                ticket = gate.enter()
            except QueueFull:
                yield sse("error", {"message": "Genomin está ocupado; intenta en unos minutos."})
                return

            entry.busy = True
            queued = time.perf_counter()
            run = None
            try:
                last_position = None
                while not ticket.done():
                    position = gate.position(ticket)
                    if position != last_position:
                        last_position = position
                        yield sse("status", {
                            "stage": "queue",
                            "position": position,
                            "message": f"En cola (posición {position})…",
                        })
                    await asyncio.wait({ticket}, timeout=POLL_SECONDS)
                    if not ticket.done() and await request.is_disconnected():
                        return

                extra = {"channel": "api", "queue_ms": round((time.perf_counter() - queued) * 1000)}
                run = TurnRun(entry, question.message, extra, finisher(entry))
                run.start()

                last_sent = time.monotonic()
                while True:
                    try:
                        item = await asyncio.wait_for(run.queue.get(), timeout=POLL_SECONDS)
                    except TimeoutError:
                        if await request.is_disconnected():
                            return
                        if time.monotonic() - last_sent > KEEPALIVE_SECONDS:
                            last_sent = time.monotonic()
                            yield ": keepalive\n\n"
                        continue

                    if item is _END:
                        return
                    kind = item["type"]
                    if kind == "status":
                        data = {"stage": "tool", "tool": item["tool"], "message": item["message"]}
                    elif kind == "delta":
                        data = {"text": item["text"]}
                    elif kind == "reset":
                        data = {}
                    elif kind == "done":
                        data = public_turn(item["record"], entry)
                    else:  # error
                        data = {"message": error_message(item["error"])}
                    last_sent = time.monotonic()
                    yield sse(kind, data)
            finally:
                if run is None:
                    abandon(entry, ticket)   # se fue esperando en la cola
                else:
                    run.cancel.set()         # el hilo cierra el turno y libera

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


def main():
    import uvicorn

    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Un solo proceso: las conversaciones y la cola viven en su memoria.
    uvicorn.run(create_app(), host=config.API_HOST, port=config.API_PORT, workers=1)


if __name__ == "__main__":
    main()
