"""Pruebas del cliente de ejemplo y de la API servida por uvicorn de verdad.

Las de integración levantan ``api.py`` con uvicorn en un puerto libre de esta
máquina (LLM simulado, sin Ollama ni base) y le hablan por HTTP real, como lo
haría la plataforma GenomIA.
"""

import io
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import requests
import uvicorn
from langchain_core.messages import AIMessage

import api
import rag
from scripts.api_client import Client, StreamPrinter, iter_sse
from test_tools import PUBMED_RESULT, FakeLLM, tool_call
from turn_log import read_turns

KEY = "clave-de-prueba"
FIRST = AIMessage(content="", tool_calls=[tool_call("buscar_en_internet", {"consulta": "LPL"})])
FINAL = AIMessage(content="LPL hidroliza triglicéridos [1] y algo más [5].")


class IterSseTests(unittest.TestCase):

    def test_events_comments_and_multiline_data(self):
        lines = [
            ": keepalive", "",
            "event: status", 'data: {"message": "Buscando…"}', "",
            "event: delta", 'data: {"text": "Hola"}', "",
            "event: reset", "data: {}", "",
            "event: done", 'data: {"answer":', 'data: "fin"}',
        ]
        self.assertEqual(list(iter_sse(lines)), [
            ("status", {"message": "Buscando…"}),
            ("delta", {"text": "Hola"}),
            ("reset", {}),
            ("done", {"answer": "fin"}),
        ])


class StreamPrinterTests(unittest.TestCase):

    DONE = {"answer": "Dato [1].\n\nReferencias:\n[1] Fuente.", "latency_ms": 2000,
            "answer_first_token_ms": 500, "queue_ms": 0}

    def run_printer(self, events):
        out = io.StringIO()
        printer = StreamPrinter(out)
        for event, data in events:
            printer.handle(event, data)
        return out.getvalue()

    def test_done_completes_the_provisional_text(self):
        output = self.run_printer([
            ("status", {"message": "Buscando…"}),
            ("delta", {"text": "Dato"}),
            ("delta", {"text": " [1]"}),
            ("done", self.DONE),
        ])
        # En pantalla queda exactamente la respuesta oficial.
        self.assertEqual(
            output,
            "[Buscando…]\n" + self.DONE["answer"] + "\n(primer texto 0.5 s, total 2.0 s)\n",
        )

    def test_reset_prints_the_official_answer(self):
        output = self.run_printer([
            ("delta", {"text": "Voy a buscar"}), ("reset", {}), ("done", self.DONE),
        ])
        self.assertIn("[Se descarta el texto anterior]", output)
        self.assertTrue(output.split("[Respuesta definitiva]\n")[1].startswith(self.DONE["answer"]))


class SlowFakeLLM(FakeLLM):
    """Como FakeLLM, pero cada trozo tarda: da tiempo a desconectarse."""

    def _chunks(self, response):
        for chunk in super()._chunks(response):
            time.sleep(0.05)
            yield chunk


class LiveServerTestCase(unittest.TestCase):
    """Levanta la API con uvicorn en un puerto libre (solo 127.0.0.1)."""

    def setUp(self):
        self.log_dir = tempfile.TemporaryDirectory()
        self.log_path = os.path.join(self.log_dir.name, "turns.jsonl")
        self.addCleanup(self.log_dir.cleanup)
        for patcher in (
            mock.patch.object(rag, "TURN_LOG_PATH", self.log_path),
            mock.patch("rag.search_pubmed", return_value=PUBMED_RESULT),
            mock.patch.object(rag, "logger"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.app = api.create_app(api.ApiSettings(api_key=KEY))
        config = uvicorn.Config(self.app, host="127.0.0.1", port=0, log_level="error")
        self.server = uvicorn.Server(config)
        thread = threading.Thread(target=self.server.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.server.started, "uvicorn no arrancó")
        port = self.server.servers[0].sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"

        def stop():
            self.server.should_exit = True
            thread.join(5)
        self.addCleanup(stop)

    def use_llm(self, fake):
        patcher = mock.patch.object(rag, "LLM_WITH_TOOLS", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        # La clasificación de check_missing_tools usa el LLM sin herramientas.
        plain = mock.patch.object(rag, "LLM", fake)
        plain.start()
        self.addCleanup(plain.stop)
        return fake

    def wait_for(self, condition, seconds=5):
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.02)
        return condition()


class LiveServerTests(LiveServerTestCase):

    def test_client_streams_the_official_answer(self):
        self.use_llm(FakeLLM(FIRST, FINAL, chunk_size=4))
        client = Client(self.url, KEY)
        session_id = client.new_session()
        out = io.StringIO()
        client.ask_stream(session_id, "¿Qué hace LPL?", StreamPrinter(out))

        output = out.getvalue()
        official = self.app.state.store.entries[session_id].session.messages
        self.assertTrue(output.startswith("[Buscando artículos en PubMed…]\n"))
        self.assertIn("Referencias:\n[1] Autor A. LPL article", output)
        self.assertNotIn("[5]", output)
        self.assertNotIn("[Respuesta definitiva]", output)   # no hubo que corregir
        self.assertEqual(len(official), 5)

    def test_client_without_streaming(self):
        self.use_llm(FakeLLM(AIMessage(content="Hola, pregúntame sobre variantes.")))
        client = Client(self.url, KEY)
        out = io.StringIO()
        client.ask(client.new_session(), "hola", StreamPrinter(out))
        self.assertTrue(out.getvalue().startswith("Hola, pregúntame sobre variantes.\n"))

    def test_wrong_key_is_reported(self):
        with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
            Client(self.url, "otra").new_session()

    def test_disconnect_cancels_the_turn(self):
        """El cliente cierra la conexión a mitad de la respuesta (HTTP real)."""

        long_answer = AIMessage(content="Texto largo de prueba. " * 40)
        fake = self.use_llm(SlowFakeLLM(long_answer, chunk_size=4))
        headers = {"Authorization": f"Bearer {KEY}"}
        session_id = requests.post(f"{self.url}/v1/sessions", headers=headers).json()["session_id"]

        with requests.post(f"{self.url}/v1/sessions/{session_id}/messages/stream",
                           headers=headers, json={"message": "hola"}, stream=True) as response:
            deltas = 0
            for line in response.iter_lines(decode_unicode=True):
                if line.startswith("event: delta"):
                    deltas += 1
                    if deltas == 3:
                        break        # al salir del with se cierra la conexión

        gate = self.app.state.gate
        entry = self.app.state.store.entries[session_id]
        self.assertTrue(self.wait_for(lambda: not entry.busy and gate.active == 0))
        self.assertEqual(fake.cancelled, 1)
        self.assertEqual(len(entry.session.messages), 1)
        self.assertEqual(read_turns(self.log_path)[0]["status"], "cancelled")


@unittest.skipIf(shutil.which("node") is None, "Node no está instalado")
class JavaScriptExampleTests(LiveServerTestCase):
    """docs/examples/genomin_client.mjs funciona contra la API real."""

    def test_node_example(self):
        self.use_llm(FakeLLM(FIRST, FINAL, chunk_size=4))
        result = subprocess.run(
            ["node", "docs/examples/genomin_client.mjs", "¿Qué hace LPL?"],
            env={**os.environ, "GENOMIA_API_URL": self.url, "GENOMIA_API_KEY": KEY},
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("[Buscando artículos en PubMed…]\n"))
        self.assertIn("Referencias:\n[1] Autor A. LPL article", result.stdout)
        self.assertNotIn("[5]", result.stdout)
        self.assertNotIn("[Respuesta definitiva]", result.stdout)
        self.assertIn("(citas: 1;", result.stdout)

class OpenApiTests(unittest.TestCase):

    def test_contract_lists_routes_and_schemas(self):
        spec = api.create_app(api.ApiSettings(api_key=KEY)).openapi()
        self.assertEqual(set(spec["paths"]), {
            "/v1/health", "/v1/sessions", "/v1/sessions/{session_id}",
            "/v1/sessions/{session_id}/messages", "/v1/sessions/{session_id}/messages/stream",
        })
        turn = spec["components"]["schemas"]["TurnResponse"]["properties"]
        self.assertTrue({"answer", "citations", "notices", "latency_ms"} <= set(turn))
        stream = spec["paths"]["/v1/sessions/{session_id}/messages/stream"]["post"]
        self.assertIn("text/event-stream", stream["responses"]["200"]["content"])


if __name__ == "__main__":
    unittest.main()
