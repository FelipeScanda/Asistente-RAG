"""Prueba de carga de la API: varios usuarios preguntando a la vez.

Levanta ``api.py`` en este mismo proceso (uvicorn en 127.0.0.1, puerto
libre, clave aleatoria) y, para cada nivel de usuarios (por omisión 1, 2 y 4),
lanza ese número de preguntas por streaming al mismo tiempo. Mide, por
pregunta:

- lo que ve el cliente: primer aviso, primer texto y respuesta completa;
- lo que registra el servidor: espera en la cola (``queue_ms``), latencia,
  primer texto de la respuesta y tokens/s de escritura (del registro del turno);
- la memoria máxima de la GPU durante el nivel (``nvidia-smi``, si existe).

Con eso se compara la cola de uno en uno (``OLLAMA_NUM_PARALLEL=1``) con
varias preguntas en paralelo, y se elige ``GENOMIA_MAX_CONCURRENT``. También
revisa si una misma pregunta da el mismo texto en todos los niveles: en
paralelo, las diferencias numéricas pueden cambiar la respuesta, y entonces
habría que juzgarla.

Uso (en el clúster, dentro de genomia.sbatch, que levanta Ollama):
    sbatch --export=ALL,OLLAMA_NUM_PARALLEL=4,BASE_PRUEBA_DIR=$HOME/genomia-prueba \\
        scripts/genomia.sbatch python -m scripts.load_test --run-id carga-p40-par4

``--concurrente`` (preguntas que la API deja pasar a la vez) toma por omisión
``OLLAMA_NUM_PARALLEL``: la API y Ollama deben coincidir.

Resultados en ``evaluation/load/<run-id>/``: ``run.json`` (configuración),
``requests.jsonl`` (una fila por pregunta), ``turns.jsonl`` (registro
completo de cada turno) y ``summary.json``. La tabla también se imprime.

No toca la base de datos más que las herramientas de siempre (solo lectura).
"""

import argparse
import json
import os
import secrets
import socket
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

DEFAULT_QUESTIONS = "A-001,B-001,C-001,D-001"
DEFAULT_LEVELS = "1,2,4"
OUTPUT_ROOT = Path("evaluation/load")


# --- Utilidades ---------------------------------------------------------------------

def parse_levels(text):
    levels = [int(part) for part in text.split(",") if part.strip()]
    if not levels or any(level < 1 for level in levels):
        raise argparse.ArgumentTypeError("Los niveles deben ser enteros positivos, p. ej. 1,2,4.")
    return levels


def load_questions(ids, path="evaluation/queries.jsonl"):
    """Preguntas de la evaluación por id (solo de un turno, sin historial)."""

    wanted = [item.strip() for item in ids.split(",") if item.strip()]
    found = {}
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            item = json.loads(line)
            if item["id"] in wanted:
                if item.get("turn", 1) != 1:
                    raise ValueError(f"{item['id']} es de varios turnos; usa preguntas de un turno.")
                found[item["id"]] = item["question"]
    missing = [qid for qid in wanted if qid not in found]
    if missing:
        raise ValueError(f"No existen en {path}: {', '.join(missing)}")
    return [(qid, found[qid]) for qid in wanted]


def median(values):
    values = [value for value in values if value is not None]
    return round(statistics.median(values), 2) if values else None


def maximum(values):
    values = [value for value in values if value is not None]
    return round(max(values), 2) if values else None


class GpuMemorySampler:
    """Memoria usada de la GPU (MiB), muestreada cada segundo con nvidia-smi."""

    def __init__(self):
        self.available = self._read() is not None
        self.peak = None
        self._stop = threading.Event()
        self._thread = None

    @staticmethod
    def _read():
        try:
            output = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5, check=True,
            ).stdout
            return sum(int(line) for line in output.split() if line.strip().isdigit())
        except (OSError, subprocess.SubprocessError, ValueError):
            return None

    def __enter__(self):
        if self.available:
            self.peak = self._read()
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def _run(self):
        while not self._stop.wait(1.0):
            value = self._read()
            if value is not None:
                self.peak = max(self.peak or 0, value)

    def __exit__(self, *exc):
        self._stop.set()
        if self._thread:
            self._thread.join(5)


# --- Servidor en este proceso -----------------------------------------------------

def start_api(concurrent, max_queue):
    """Levanta la API con uvicorn en un hilo; devuelve (url, clave, app, server)."""

    import uvicorn

    import api

    key = secrets.token_urlsafe(24)
    settings = api.ApiSettings(
        api_key=key, max_concurrent=concurrent, max_queue=max_queue, max_sessions=1000,
    )
    app = api.create_app(settings)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("La API no arrancó.")
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    return f"http://127.0.0.1:{port}", key, app, server


# --- Un usuario -------------------------------------------------------------------------

def ask(url, key, qid, question, start_barrier=None):
    """Hace una pregunta por streaming y mide lo que ve el cliente."""

    from scripts.api_client import iter_sse

    headers = {"Authorization": f"Bearer {key}"}
    row = {"question_id": qid, "status": "error"}
    try:
        try:
            session_id = requests.post(f"{url}/v1/sessions", headers=headers,
                                       timeout=30).json()["session_id"]
        except BaseException:
            if start_barrier is not None:
                start_barrier.abort()    # que los demás usuarios no esperen para siempre
            raise
        row["session_id"] = session_id
        if start_barrier is not None:
            start_barrier.wait()         # todos preguntan a la vez
        started = time.perf_counter()
        with requests.post(f"{url}/v1/sessions/{session_id}/messages/stream", headers=headers,
                           json={"message": question}, stream=True, timeout=(10, 1800)) as response:
            if response.status_code != 200:
                row["error"] = f"HTTP {response.status_code}"
                return row
            for event, data in iter_sse(response.iter_lines(decode_unicode=True)):
                now = round(time.perf_counter() - started, 2)
                if event == "status":
                    row.setdefault("client_first_status_s", now)
                    if data.get("stage") == "queue":
                        row["queued_position"] = max(row.get("queued_position", 0), data["position"])
                elif event == "delta":
                    row.setdefault("client_first_text_s", now)
                elif event == "done":
                    row.update({
                        "status": "ok",
                        "client_total_s": now,
                        "queue_s": (data.get("queue_ms") or 0) / 1000,
                        "server_latency_s": data["latency_ms"] / 1000,
                        "answer": data["answer"],
                    })
                elif event == "error":
                    row["error"] = data.get("message")
    except (requests.RequestException, ValueError, KeyError, threading.BrokenBarrierError) as error:
        row["error"] = type(error).__name__
    return row


def add_server_metrics(row, turns_by_session):
    """Tokens/s de escritura y tiempos del LLM, desde el registro del turno."""

    turn = turns_by_session.get(row.get("session_id"))
    if not turn:
        return row
    calls = turn.get("llm_calls") or []
    tokens = sum(call.get("output_tokens") or 0 for call in calls)
    output_ms = sum(call.get("output_ms") or 0 for call in calls)
    row.update({
        "output_tokens": tokens,
        "output_tokens_per_s": round(tokens / (output_ms / 1000), 1) if output_ms else None,
        "prompt_tokens": sum(call.get("prompt_tokens") or 0 for call in calls),
        "llm_calls": len(calls),
    })
    return row


def read_turns(path):
    turns = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            turns[record["session_id"]] = record
    return turns


# --- Niveles ---------------------------------------------------------------------------

def run_level(url, key, users, round_index, questions):
    """Lanza ``users`` preguntas a la vez; devuelve sus filas y el tiempo de pared."""

    picked = [questions[(round_index * users + user) % len(questions)] for user in range(users)]
    barrier = threading.Barrier(users)
    rows = [None] * users

    def worker(index, qid, question):
        rows[index] = ask(url, key, qid, question, barrier)
        rows[index].update({"users": users, "round": round_index, "user": index})

    threads = [threading.Thread(target=worker, args=(i, qid, q)) for i, (qid, q) in enumerate(picked)]
    started = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return rows, time.perf_counter() - started


def summarize(rows, walls, gpu_peaks):
    """Resumen por nivel de usuarios."""

    summary = []
    for users in sorted({row["users"] for row in rows}):
        level = [row for row in rows if row["users"] == users]
        ok = [row for row in level if row["status"] == "ok"]
        wall = sum(walls[users])
        tokens = sum(row.get("output_tokens") or 0 for row in ok)
        summary.append({
            "users": users,
            "requests": len(level),
            "ok": len(ok),
            "first_text_s_median": median(row.get("client_first_text_s") for row in ok),
            "first_text_s_max": maximum(row.get("client_first_text_s") for row in ok),
            "total_s_median": median(row.get("client_total_s") for row in ok),
            "total_s_max": maximum(row.get("client_total_s") for row in ok),
            "queue_s_median": median(row.get("queue_s") for row in ok),
            "queue_s_max": maximum(row.get("queue_s") for row in ok),
            "tokens_per_s_per_user_median": median(row.get("output_tokens_per_s") for row in ok),
            # Tokens escritos por todos los usuarios / tiempo de pared del nivel.
            "tokens_per_s_total": round(tokens / wall, 1) if wall else None,
            "gpu_memory_mib_peak": gpu_peaks.get(users),
        })
    return summary


def answer_stability(rows):
    """Para cada pregunta: cuántos textos distintos dio en todos los niveles."""

    answers = {}
    for row in rows:
        if row["status"] == "ok":
            answers.setdefault(row["question_id"], set()).add(row["answer"])
    return {qid: len(texts) for qid, texts in sorted(answers.items())}


def print_table(summary, stability, out=sys.stdout):
    header = (f"{'Usuarios':>8} {'OK':>5} {'1er texto med/máx (s)':>22} {'Total med/máx (s)':>18} "
              f"{'Cola med/máx (s)':>17} {'tok/s usuario':>13} {'tok/s total':>11} {'GPU MiB':>8}")
    print(header, file=out)
    for level in summary:
        def pair(a, b):
            return f"{level[a] if level[a] is not None else '-'} / {level[b] if level[b] is not None else '-'}"
        print(f"{level['users']:>8} {str(level['ok']) + '/' + str(level['requests']):>5} "
              f"{pair('first_text_s_median', 'first_text_s_max'):>22} "
              f"{pair('total_s_median', 'total_s_max'):>18} "
              f"{pair('queue_s_median', 'queue_s_max'):>17} "
              f"{str(level['tokens_per_s_per_user_median'] or '-'):>13} "
              f"{str(level['tokens_per_s_total'] or '-'):>11} "
              f"{str(level['gpu_memory_mib_peak'] or '-'):>8}", file=out)
    changed = {qid: count for qid, count in stability.items() if count > 1}
    if changed:
        print("Respuestas que cambiaron entre niveles (juzgarlas): "
              + ", ".join(f"{qid} ({count} textos)" for qid, count in changed.items()), file=out)
    else:
        print("Cada pregunta dio el mismo texto en todos los niveles.", file=out)


def git_commit():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, timeout=5).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def run_load_test(run_id, questions, levels, rounds, concurrent, warmup=True, out=sys.stdout):
    """Ejecuta la prueba completa y guarda los resultados. Devuelve el resumen."""

    import config
    import rag

    out_dir = OUTPUT_ROOT / run_id
    if out_dir.exists() and any(out_dir.iterdir()):
        raise FileExistsError(f"{out_dir} ya existe: usa otro --run-id.")
    out_dir.mkdir(parents=True, exist_ok=True)
    turns_path = out_dir / "turns.jsonl"
    rag.TURN_LOG_PATH = str(turns_path)   # el registro completo queda junto a los resultados

    max_queue = max(levels) * 2
    url, key, _app, server = start_api(concurrent, max_queue)
    gpu_name = None
    try:
        gpu_name = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                                  capture_output=True, text=True, timeout=5).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass

    run_info = {
        "run_id": run_id,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": git_commit(),
        "host": socket.gethostname(),
        "gpu": gpu_name,
        "llm_model": config.LLM_MODEL,
        "prompt_version": rag.PROMPT_VERSION,
        "ollama_num_ctx": config.OLLAMA_NUM_CTX,
        "ollama_server": {
            name: os.getenv(name) for name in
            ("OLLAMA_NUM_PARALLEL", "OLLAMA_FLASH_ATTENTION", "OLLAMA_KV_CACHE_TYPE")
        },
        "api_max_concurrent": concurrent,
        "api_max_queue": max_queue,
        "levels": levels,
        "rounds": rounds,
        "questions": [qid for qid, _ in questions],
    }
    (out_dir / "run.json").write_text(json.dumps(run_info, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Prueba de carga {run_id}: niveles {levels}, {rounds} rondas, "
          f"API con {concurrent} a la vez, OLLAMA_NUM_PARALLEL={run_info['ollama_server']['OLLAMA_NUM_PARALLEL'] or 'sin definir'}",
          file=out)

    try:
        if warmup:
            print("Calentamiento (carga el modelo; no se mide)…", file=out)
            ask(url, key, *questions[0])

        rows, walls, gpu_peaks = [], {}, {}
        for users in levels:
            walls[users] = []
            with GpuMemorySampler() as sampler:
                for round_index in range(rounds):
                    level_rows, wall = run_level(url, key, users, round_index, questions)
                    rows.extend(level_rows)
                    walls[users].append(wall)
                    print(f"  {users} usuario(s), ronda {round_index + 1}: {wall:.1f} s", file=out)
            gpu_peaks[users] = sampler.peak
    finally:
        server.should_exit = True

    turns = read_turns(turns_path)
    for row in rows:
        add_server_metrics(row, turns)
    with open(out_dir / "requests.jsonl", "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary = summarize(rows, walls, gpu_peaks)
    stability = answer_stability(rows)
    (out_dir / "summary.json").write_text(json.dumps(
        {"run": run_info, "levels": summary, "distinct_answers": stability},
        ensure_ascii=False, indent=2,
    ), encoding="utf-8")
    print(file=out)
    print_table(summary, stability, out)
    print(f"\nResultados en {out_dir}/", file=out)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="Prueba de carga de la API de Genomin.")
    parser.add_argument("--run-id", required=True, help="Nombre de la prueba (carpeta en evaluation/load).")
    parser.add_argument("--usuarios", type=parse_levels, default=parse_levels(DEFAULT_LEVELS),
                        help=f"Niveles de usuarios simultáneos (por omisión {DEFAULT_LEVELS}).")
    parser.add_argument("--rondas", type=int, default=2, help="Rondas por nivel (por omisión 2).")
    parser.add_argument("--preguntas", default=DEFAULT_QUESTIONS,
                        help=f"Ids de evaluation/queries.jsonl (por omisión {DEFAULT_QUESTIONS}).")
    parser.add_argument("--concurrente", type=int,
                        default=int(os.getenv("OLLAMA_NUM_PARALLEL") or os.getenv("GENOMIA_MAX_CONCURRENT") or 1),
                        help="Preguntas que la API deja pasar a la vez (por omisión OLLAMA_NUM_PARALLEL).")
    parser.add_argument("--sin-calentamiento", action="store_true")
    args = parser.parse_args(argv)

    if args.rondas < 1 or args.concurrente < 1:
        parser.error("--rondas y --concurrente deben ser al menos 1.")
    try:
        questions = load_questions(args.preguntas)
        run_load_test(args.run_id, questions, args.usuarios, args.rondas, args.concurrente,
                      warmup=not args.sin_calentamiento)
    except (ValueError, FileExistsError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
