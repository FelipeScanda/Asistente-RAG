"""Pruebas de la API (``api.py``) con el LLM simulado.

No necesitan Ollama ni la base: el LLM es ``FakeLLM`` y PubMed se simula.
"""

import asyncio
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

import api
import rag
from test_tools import PUBMED_RESULT, FakeLLM, tool_call
from turn_log import read_turns

KEY = "clave-de-prueba"
AUTH = {"Authorization": f"Bearer {KEY}"}

FIRST = AIMessage(content="", tool_calls=[tool_call("buscar_en_internet", {"consulta": "LPL"})])
FINAL = AIMessage(content="LPL hidroliza triglicéridos [1] y algo más [5].")


def parse_sse(text):
    """Convierte el cuerpo SSE en una lista de (evento, datos)."""

    events = []
    for block in text.strip().split("\n\n"):
        lines = [line for line in block.splitlines() if not line.startswith(":")]
        if not lines:
            continue
        name = lines[0].removeprefix("event: ")
        data = json.loads(lines[1].removeprefix("data: "))
        events.append((name, data))
    return events


class ApiTestCase(unittest.TestCase):

    def setUp(self):
        self.log_dir = tempfile.TemporaryDirectory()
        self.log_path = os.path.join(self.log_dir.name, "turns.jsonl")
        self.addCleanup(self.log_dir.cleanup)
        for patcher in (
            mock.patch.object(rag, "TURN_LOG_PATH", self.log_path),
            mock.patch("rag.search_pubmed", return_value=PUBMED_RESULT),
            mock.patch.object(rag, "logger"),
            mock.patch.object(api, "logger"),   # errores provocados a propósito
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.settings = api.ApiSettings(api_key=KEY, max_concurrent=1, max_queue=2)
        self.app = api.create_app(self.settings)
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def use_llm(self, *responses):
        fake = FakeLLM(*responses, chunk_size=4)
        patcher = mock.patch.object(rag, "LLM_WITH_TOOLS", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        # La clasificación de check_missing_tools usa el LLM sin herramientas.
        plain = mock.patch.object(rag, "LLM", fake)
        plain.start()
        self.addCleanup(plain.stop)
        return fake

    def new_session(self):
        response = self.client.post("/v1/sessions", headers=AUTH)
        self.assertEqual(response.status_code, 201)
        return response.json()["session_id"]

    def wait_until_idle(self, session_id):
        entry = self.app.state.store.entries[session_id]
        deadline = time.monotonic() + 5
        while entry.busy and time.monotonic() < deadline:
            time.sleep(0.01)
        return entry


class AuthAndValidationTests(ApiTestCase):

    def test_api_refuses_to_start_without_key(self):
        with self.assertRaises(RuntimeError):
            api.create_app(api.ApiSettings(api_key=""))

    def test_key_is_required(self):
        for headers in ({}, {"Authorization": "Bearer otra"}, {"Authorization": KEY}):
            response = self.client.post("/v1/sessions", headers=headers)
            self.assertEqual(response.status_code, 401, headers)

    def test_unknown_session_and_invalid_question(self):
        response = self.client.post("/v1/sessions/nada/messages", headers=AUTH,
                                    json={"message": "hola"})
        self.assertEqual(response.status_code, 404)

        session_id = self.new_session()
        for body in ({"message": "   "}, {}, {"message": "x" * 3000}):
            response = self.client.post(f"/v1/sessions/{session_id}/messages",
                                        headers=AUTH, json=body)
            self.assertEqual(response.status_code, 422, body)

    def test_busy_session_returns_409(self):
        session_id = self.new_session()
        self.app.state.store.entries[session_id].busy = True
        for path in ("messages", "messages/stream"):
            response = self.client.post(f"/v1/sessions/{session_id}/{path}",
                                        headers=AUTH, json={"message": "hola"})
            self.assertEqual(response.status_code, 409, path)

    def test_delete_and_expiry(self):
        session_id = self.new_session()
        self.assertEqual(self.client.delete(f"/v1/sessions/{session_id}", headers=AUTH).status_code, 204)
        self.assertEqual(self.client.delete(f"/v1/sessions/{session_id}", headers=AUTH).status_code, 404)

        session_id = self.new_session()
        self.app.state.store.entries[session_id].last_used -= self.settings.session_ttl_seconds + 1
        response = self.client.post(f"/v1/sessions/{session_id}/messages", headers=AUTH,
                                    json={"message": "hola"})
        self.assertEqual(response.status_code, 404)


class AskTests(ApiTestCase):

    def test_json_answer(self):
        self.use_llm(FIRST, FINAL)
        session_id = self.new_session()
        response = self.client.post(f"/v1/sessions/{session_id}/messages", headers=AUTH,
                                    json={"message": " ¿Qué hace LPL? "})

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertNotIn("[5]", body["answer"])
        self.assertIn("Referencias:", body["answer"])
        self.assertEqual([c["id"] for c in body["citations"]], [1])
        self.assertEqual(body["citations"][0]["source_type"], "pubmed")
        self.assertEqual(body["tools"], ["buscar_en_internet"])
        self.assertEqual(body["prompt_version"], rag.PROMPT_VERSION)

        logged = read_turns(self.log_path)[0]
        self.assertEqual((logged["channel"], logged["query"]), ("api", "¿Qué hace LPL?"))
        self.assertIn("queue_ms", logged)
        self.assertFalse(self.wait_until_idle(session_id).busy)

    def test_conversation_keeps_history(self):
        self.use_llm(FIRST, AIMessage(content="Dato [1]."), AIMessage(content="Repito: dato [1]."))
        session_id = self.new_session()
        for question in ("¿Qué hace LPL?", "¿Y de nuevo?"):
            response = self.client.post(f"/v1/sessions/{session_id}/messages", headers=AUTH,
                                        json={"message": question})
            self.assertEqual(response.status_code, 200)
        # El segundo turno no consultó herramientas: puede citar la evidencia 1.
        self.assertEqual(response.json()["turn_index"], 1)
        self.assertEqual([c["id"] for c in response.json()["citations"]], [1])

    def test_llm_failure_returns_503_and_frees_session(self):
        self.use_llm(ConnectionError("Ollama apagado"))
        session_id = self.new_session()
        response = self.client.post(f"/v1/sessions/{session_id}/messages", headers=AUTH,
                                    json={"message": "hola"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("ConnectionError", response.json()["detail"])
        entry = self.wait_until_idle(session_id)
        self.assertFalse(entry.busy)
        self.assertEqual(len(entry.session.messages), 1)
        self.assertEqual(self.app.state.gate.active, 0)


class StreamTests(ApiTestCase):

    def stream(self, session_id, message="¿Qué hace LPL?"):
        response = self.client.post(f"/v1/sessions/{session_id}/messages/stream",
                                    headers=AUTH, json={"message": message})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
        return parse_sse(response.text)

    def test_stream_events(self):
        self.use_llm(FIRST, FINAL)
        session_id = self.new_session()
        events = self.stream(session_id)

        names = [name for name, _ in events]
        self.assertEqual(names[0], "status")
        self.assertEqual(events[0][1]["stage"], "tool")
        self.assertEqual(names[-1], "done")
        shown = "".join(data["text"] for name, data in events if name == "delta")
        answer = events[-1][1]["answer"]
        self.assertTrue(answer.startswith(shown))
        self.assertNotIn("[5]", shown)
        self.assertEqual(self.wait_until_idle(session_id).session.turn_index, 1)

    def test_stream_error_event(self):
        self.use_llm(TimeoutError("lento"))
        session_id = self.new_session()
        events = self.stream(session_id)
        self.assertEqual(events[-1][0], "error")
        self.assertIn("TimeoutError", events[-1][1]["message"])
        self.assertEqual(len(self.wait_until_idle(session_id).session.messages), 1)

    def test_full_queue_returns_503(self):
        gate = self.app.state.gate
        gate.active = gate.limit
        gate.waiting.extend(object() for _ in range(gate.max_queue))
        session_id = self.new_session()
        for path in ("messages", "messages/stream"):
            response = self.client.post(f"/v1/sessions/{session_id}/{path}",
                                        headers=AUTH, json={"message": "hola"})
            self.assertEqual(response.status_code, 503, path)
        self.assertFalse(self.app.state.store.entries[session_id].busy)

    def test_rate_limit_per_user_and_per_session(self):
        # Cola llena: las preguntas que pasan el límite reciben 503 sin usar
        # el LLM; las que lo superan, 429 antes de llegar a la cola.
        gate = self.app.state.gate
        gate.active = gate.limit
        gate.waiting.extend(object() for _ in range(gate.max_queue))
        self.app.state.limiter.limit = 2

        def ask(session_id, path="messages", user=None):
            headers = {**AUTH, **({"X-GenomIA-User": user} if user else {})}
            return self.client.post(f"/v1/sessions/{session_id}/{path}",
                                    headers=headers, json={"message": "hola"})

        first, second = self.new_session(), self.new_session()
        self.assertEqual(ask(first, user="u1").status_code, 503)
        self.assertEqual(ask(second, "messages/stream", user="u1").status_code, 503)
        limited = ask(second, user="u1")  # otra conversación, mismo usuario
        self.assertEqual(limited.status_code, 429)
        self.assertGreaterEqual(int(limited.headers["Retry-After"]), 1)
        self.assertEqual(ask(first, user="u2").status_code, 503)  # otro usuario
        # Sin cabecera se cuenta por conversación.
        self.assertEqual(ask(first).status_code, 503)
        self.assertEqual(ask(first).status_code, 503)
        self.assertEqual(ask(first, "messages/stream").status_code, 429)
        self.assertEqual(ask(second).status_code, 503)


class RateLimiterTests(unittest.TestCase):

    def test_sliding_window(self):
        now = [0.0]
        limiter = api.RateLimiter(2, window=60, clock=lambda: now[0])
        self.assertEqual(limiter.check("a"), 0)
        now[0] = 10
        self.assertEqual(limiter.check("a"), 0)
        now[0] = 20
        self.assertEqual(limiter.check("a"), 41)  # la primera vence en t=60
        self.assertEqual(limiter.check("b"), 0)
        now[0] = 60
        self.assertEqual(limiter.check("a"), 0)
        now[0] = 200
        limiter.check("c")
        self.assertEqual(set(limiter.calls), {"c"})  # olvida las claves viejas

    def test_zero_disables(self):
        limiter = api.RateLimiter(0)
        self.assertTrue(all(limiter.check("a") == 0 for _ in range(100)))


class GateTests(unittest.TestCase):

    def test_fifo_positions_and_limits(self):
        async def scenario():
            gate = api.Gate(limit=1, max_queue=2)
            first = gate.enter()
            second = gate.enter()
            third = gate.enter()
            self.assertTrue(first.done())
            self.assertEqual((gate.position(second), gate.position(third)), (1, 2))
            with self.assertRaises(api.QueueFull):
                gate.enter()
            self.assertTrue(gate.is_full())

            gate.abandon(second)                 # se fue esperando
            self.assertEqual(gate.position(third), 1)
            gate.release()                       # termina el primero
            self.assertTrue(third.done())
            self.assertEqual(gate.active, 1)
            gate.release()
            self.assertEqual(gate.active, 0)

            granted = gate.enter()
            gate.abandon(granted)                # tenía lugar y no lo usó
            self.assertEqual(gate.active, 0)

        asyncio.run(scenario())


class TurnRunCancelTests(ApiTestCase):

    def test_cancel_closes_the_turn_in_its_thread(self):
        """Si el cliente se va, el hilo cierra stream_answer y deshace el turno."""

        fake = self.use_llm(FIRST, FINAL)
        entry = self.app.state.store.create()
        finished = threading.Event()

        async def scenario():
            run = api.TurnRun(entry, "¿Qué hace LPL?", {"channel": "api"}, finished.set)
            run.cancel.set()                     # el cliente ya se fue
            run.start()
            while await run.queue.get() is not api._END:
                pass

        asyncio.run(scenario())
        self.assertTrue(finished.wait(5))
        self.assertEqual(len(entry.session.messages), 1)
        self.assertEqual(read_turns(self.log_path)[0]["status"], "cancelled")
        # Se cortó antes de la segunda llamada al LLM: FINAL nunca se pidió.
        self.assertEqual(fake.responses, [FINAL])


if __name__ == "__main__":
    unittest.main()
