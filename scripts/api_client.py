"""Cliente de terminal de la API de Genomin (ejemplo de integración).

Muestra cómo consumir el streaming: imprime los avisos de estado, el texto
provisional a medida que llega y, al final, completa con la respuesta
oficial (referencias incluidas). Solo usa ``requests``.

Uso:
    export GENOMIA_API_KEY=...            # la misma clave que usa api.py
    python scripts/api_client.py                          # conversación
    python scripts/api_client.py --pregunta "¿Qué es rs671?"   # una pregunta
    python scripts/api_client.py --sin-streaming          # respuesta completa

Variables: ``GENOMIA_API_URL`` (por omisión http://127.0.0.1:8000) y
``GENOMIA_API_KEY``.
"""

import argparse
import json
import os
import sys

import requests

DEFAULT_URL = "http://127.0.0.1:8000"
TIMEOUT = (10, 600)  # conexión, lectura (una respuesta puede tardar minutos)


def iter_sse(lines):
    """Convierte líneas SSE en pares (evento, datos).

    Un evento termina con una línea vacía. Las líneas que empiezan con ":"
    son comentarios (keepalive) y se ignoran.
    """

    event, data = None, []
    for line in lines:
        if line == "":
            if event is not None:
                yield event, json.loads("\n".join(data) or "{}")
            event, data = None, []
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            event = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data.append(line[len("data:"):].strip())
    if event is not None:
        yield event, json.loads("\n".join(data) or "{}")


class StreamPrinter:
    """Decide qué imprimir para cada evento.

    El texto provisional siempre es el comienzo de la respuesta oficial, así
    que al llegar ``done`` basta con imprimir lo que falta (el final de la
    última palabra y las referencias). Si hubo un ``reset``, o la respuesta
    oficial no coincide con lo mostrado, se imprime la oficial completa.
    """

    def __init__(self, out=sys.stdout):
        self.out = out
        self.shown = ""
        self.discarded = False

    def write(self, text):
        self.out.write(text)
        self.out.flush()

    def handle(self, event, data):
        if event == "status":
            self.write(f"[{data.get('message', '…')}]\n")
        elif event == "delta":
            self.shown += data["text"]
            self.write(data["text"])
        elif event == "reset":
            if self.shown:
                self.write("\n[Se descarta el texto anterior]\n")
            self.shown = ""
            self.discarded = True
        elif event == "done":
            answer = data["answer"]
            if self.shown and answer.startswith(self.shown):
                self.write(answer[len(self.shown):] + "\n")
            else:
                if self.shown or self.discarded:
                    self.write("\n[Respuesta definitiva]\n")
                self.write(answer + "\n")
            self.write(self.timing(data))
        elif event == "error":
            self.write(f"\n[Error] {data.get('message')}\n")

    @staticmethod
    def timing(data):
        first = data.get("answer_first_token_ms")
        parts = [f"total {data['latency_ms'] / 1000:.1f} s"]
        if first is not None:
            parts.insert(0, f"primer texto {first / 1000:.1f} s")
        if data.get("queue_ms"):
            parts.append(f"en cola {data['queue_ms'] / 1000:.1f} s")
        return f"({', '.join(parts)})\n"


class Client:
    def __init__(self, url, key):
        self.url = url.rstrip("/")
        self.http = requests.Session()
        self.http.headers["Authorization"] = f"Bearer {key}"

    def check(self, response):
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = response.text
            raise RuntimeError(f"HTTP {response.status_code}: {detail}")
        return response

    def new_session(self):
        response = self.check(self.http.post(f"{self.url}/v1/sessions", timeout=TIMEOUT))
        return response.json()["session_id"]

    def ask(self, session_id, question, printer):
        response = self.check(self.http.post(
            f"{self.url}/v1/sessions/{session_id}/messages",
            json={"message": question}, timeout=TIMEOUT,
        ))
        printer.handle("done", response.json())

    def ask_stream(self, session_id, question, printer):
        with self.http.post(
            f"{self.url}/v1/sessions/{session_id}/messages/stream",
            json={"message": question}, stream=True, timeout=TIMEOUT,
        ) as response:
            self.check(response)
            lines = response.iter_lines(decode_unicode=True)
            for event, data in iter_sse(lines):
                printer.handle(event, data)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Cliente de terminal de la API de Genomin.")
    parser.add_argument("--url", default=os.getenv("GENOMIA_API_URL", DEFAULT_URL))
    parser.add_argument("--pregunta", help="Hace una sola pregunta y termina.")
    parser.add_argument("--sin-streaming", action="store_true",
                        help="Usa /messages (respuesta completa) en vez del streaming.")
    args = parser.parse_args(argv)

    key = os.getenv("GENOMIA_API_KEY")
    if not key:
        parser.error("Define GENOMIA_API_KEY (la misma clave que usa api.py).")

    client = Client(args.url, key)
    try:
        session_id = client.new_session()
    except (requests.RequestException, RuntimeError) as error:
        print(f"No se pudo conectar con la API en {args.url}: {error}", file=sys.stderr)
        return 1

    send = client.ask if args.sin_streaming else client.ask_stream
    questions = [args.pregunta] if args.pregunta else None

    while True:
        if questions is not None:
            if not questions:
                return 0
            question = questions.pop()
            print(f"Tú: {question}")
        else:
            try:
                question = input("\nTú: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if question.lower() in {"salir", "exit", "quit"}:
                return 0
            if not question:
                continue

        print("Genomin:")
        try:
            send(session_id, question, StreamPrinter())
        except (requests.RequestException, RuntimeError) as error:
            print(f"\n[Error] {error}", file=sys.stderr)
            if "HTTP 404" in str(error):          # caducó: se abre otra
                session_id = client.new_session()
                print("[Se abrió una conversación nueva]", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
