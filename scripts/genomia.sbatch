#!/bin/bash
# Trabajo Slurm del asistente GenomIA: levanta Ollama en el nodo con GPU y
# ejecuta un comando del proyecto (por omisión, el chequeo del clúster).
#
# Uso (desde la raíz del proyecto en el clúster):
#   mkdir -p logs
#   sbatch scripts/genomia.sbatch                                   # chequeo
#   sbatch scripts/genomia.sbatch python -m scripts.check_cluster --pregunta "¿Qué sabes de rs671?"
#   sbatch scripts/genomia.sbatch python -m evaluation.run_queries --run-id cluster-AAAA-MM-DD
#   sbatch --export=ALL,OLLAMA_NUM_PARALLEL=2 scripts/genomia.sbatch \
#       python -m scripts.load_test --run-id carga-p40-par2      # prueba de carga de la API
#   sbatch --time=08:00:00 scripts/genomia.sbatch python api.py  # API (requiere GENOMIA_API_KEY)
#
# Las variables de .env se cargan solo si no vienen ya definidas: lo que se pase
# con --export tiene prioridad. Ejemplo, probar otro modelo sin editar .env:
#   sbatch --export=ALL,GENOMIA_LLM_MODEL=qwen3:30b,GENOMIA_EXTRACTION_MODEL=qwen3:30b \
#       scripts/genomia.sbatch python -m scripts.check_cluster
#
# Variables opcionales (en .env o con sbatch --export=ALL,VAR=valor):
#   PROJECT_DIR     raíz del proyecto (por omisión, el directorio desde el que se envía)
#   PYTHON_ENV      entorno de Python, venv o micromamba (por omisión ~/software/rag-env)
#   OLLAMA_BIN      ejecutable de Ollama (por omisión, "ollama" del PATH)
#   OLLAMA_MODELS   carpeta con los modelos ya descargados (los nodos pueden no tener internet)
#   OLLAMA_PORT     puerto de Ollama en el nodo (por omisión 20000 + UID % 10000, propio
#                   del usuario; el trabajo se detiene si está ocupado)
#   OLLAMA_FLASH_ATTENTION  1 para forzar flash attention (sin definir: "auto",
#                   Ollama la activa si la GPU la admite)
#   OLLAMA_KV_CACHE_TYPE    f16 (por omisión), q8_0 o q4_0: caché KV cuantizada;
#                   requiere flash attention. Ejemplo:
#     sbatch --export=ALL,OLLAMA_FLASH_ATTENTION=1,OLLAMA_KV_CACHE_TYPE=q8_0 \
#         scripts/genomia.sbatch python -m evaluation.run_queries --run-id ...
#                   Al terminar, el trabajo muestra lo que Ollama aplicó de
#                   verdad (líneas flash_attn y K (tipo) de su log) y el backend
#                   que usó (CUDA, Vulkan o CPU), con un aviso si no fue CUDA.
#   OLLAMA_NUM_PARALLEL     preguntas que Ollama genera a la vez (sin definir: 1
#                   en Ollama 0.34.4). Cada una reserva su propia caché KV.
#                   La API y scripts.load_test usan el mismo valor como
#                   GENOMIA_MAX_CONCURRENT si este no está definido.
#   GENOMIA_API_PORT        puerto de api.py en el nodo (por omisión 30000 +
#                   UID % 10000, propio del usuario). La API solo escucha en
#                   127.0.0.1: se llega con un túnel SSH (el trabajo lo muestra).
#   BASE_PRUEBA_DIR base de PRUEBA creada con scripts/base_prueba.sh: el trabajo
#                   la inicia en el nodo, la usa en vez de GENOMIA_DATABASE_URL y
#                   la detiene al terminar. Ejemplo:
#     sbatch --export=ALL,BASE_PRUEBA_DIR=$HOME/genomia-prueba scripts/genomia.sbatch \
#         python -m scripts.check_cluster --base-prueba
#
# Sin BASE_PRUEBA_DIR, la base GenomIA debe estar ya en marcha
# (GENOMIA_DATABASE_URL) y este trabajo no inicia, detiene ni modifica
# PostgreSQL. En ambos casos elimina cualquier autorización de escritura:
# todos los comandos consultan la base en modo de solo lectura.

#SBATCH --job-name=genomia-rag
#SBATCH --partition=ngen-ko
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=32G
#SBATCH --time=04:00:00
#SBATCH --output=logs/slurm-%j.out

set -euo pipefail

PROJECT_DIR="${PROJECT_DIR:-${SLURM_SUBMIT_DIR:-$PWD}}"
cd "$PROJECT_DIR"
mkdir -p logs

# Carga .env sin pisar lo que ya viene definido (por ejemplo con
# sbatch --export=ALL,GENOMIA_LLM_MODEL=...): así se prueba otro modelo sin
# editar .env.
if [[ -f .env ]]; then
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)= ]] || continue
        name="${BASH_REMATCH[1]}"
        [[ -n "${!name+x}" ]] && continue
        eval "export $line"
    done < .env
fi
# Nunca se autoriza escribir en la base desde el clúster.
unset GENOMIA_ALLOW_TEST_DATA_WRITES

PYTHON_ENV="${PYTHON_ENV:-$HOME/software/rag-env}"
if [[ -f "$PYTHON_ENV/bin/activate" ]]; then
    source "$PYTHON_ENV/bin/activate"            # entorno venv
elif [[ -x "$PYTHON_ENV/bin/python" ]]; then
    # Entorno de micromamba/conda: no trae bin/activate; basta con ponerlo
    # primero en el PATH.
    export PATH="$PYTHON_ENV/bin:$PATH"
    export CONDA_PREFIX="$PYTHON_ENV"
else
    echo "No encuentro el entorno de Python en $PYTHON_ENV (define PYTHON_ENV)." >&2
    exit 1
fi
echo "Python: $(command -v python) ($(python --version 2>&1))"

echo "Nodo: $(hostname) · trabajo ${SLURM_JOB_ID:-local} · GPU: ${CUDA_VISIBLE_DEVICES:-ninguna}"
command -v nvidia-smi >/dev/null && nvidia-smi --query-gpu=name,memory.total --format=csv,noheader || true

# Lo que Ollama aplicó de verdad al cargar el modelo (la variable puede
# ignorarse, por ejemplo si la GPU no admite flash attention).
# Backend con el que Ollama usa la GPU (CUDA, Vulkan o solo CPU), según su log.
# Si la detección de CUDA se pasa de tiempo (nodo cargado), Ollama puede caer a
# Vulkan, que en NVIDIA es mucho más lento: esa corrida no mide la GPU real.
ollama_backend() {
    local devices backends timeouts
    devices=$(sed -nE 's/.*msg="inference compute".* library=([^ ]+).* description="([^"]*)".*/\1 (\2)/p' \
        "$OLLAMA_LOG" | sort -u | paste -sd ';' - | sed 's/;/; /g')
    backends=$(sed -nE 's/.*load_backend: loaded ([^ ]+) backend.*/\1/p' "$OLLAMA_LOG" \
        | sort -u | paste -sd ',' - | sed 's/,/, /g')
    timeouts=$(grep -c "GPU discovery watchdog timed out" "$OLLAMA_LOG" || true)
    # Ollama descarta CUDA si el driver NVIDIA es más antiguo de lo que exige
    # su versión para esa tarjeta (pasa con la P40: driver 560, exige 570).
    old_driver=$(sed -nE 's/.*msg="NVIDIA driver too old" device="([^"]*)".* driver=([^ ]+) required_driver="([^"]*)".*/\1: driver \2, se requiere \3/p' \
        "$OLLAMA_LOG" | sort -u | paste -sd ';' - | sed 's/;/; /g')
    echo "  Backend: ${devices:-sin GPU detectada} · librerías cargadas: ${backends:-no registradas}"
    if [[ -n "$old_driver" ]]; then
        echo "  AVISO: Ollama no usa CUDA porque el driver NVIDIA es muy antiguo ($old_driver)."
        echo "         Hay que actualizar el driver del nodo o usar una versión de Ollama que lo admita."
    fi
    if [[ "${timeouts:-0}" -gt 0 ]]; then
        echo "  AVISO: la detección de GPU se pasó de tiempo ($timeouts intentos): nodo cargado o arranque lento."
    fi
    if command -v nvidia-smi >/dev/null && [[ -n "$devices$backends" && "$devices $backends" != *CUDA* ]]; then
        echo "  AVISO: hay GPU NVIDIA pero Ollama no usó CUDA: la velocidad de este trabajo no es comparable."
    fi
}

ollama_applied() {
    [[ -f "${OLLAMA_LOG:-}" ]] || return 0
    echo "Configuración aplicada por Ollama (de $OLLAMA_LOG):"
    ollama_backend
    grep -iE "flash_attn|flash attention|K \((f16|q8_0|q4_0)\)|kv cache type|n_seq_max" "$OLLAMA_LOG" \
        | sed 's/^/  /' | sort -u | head -n 10 || true
}

cleanup() {
    ollama_applied
    [[ -n "${OLLAMA_PID:-}" ]] && kill "$OLLAMA_PID" 2>/dev/null || true
    if [[ -n "${BASE_PRUEBA_DIR:-}" ]]; then
        scripts/base_prueba.sh detener || true
    fi
}
trap cleanup EXIT

# --- Base de prueba (opcional) ---------------------------------------------------------
if [[ -n "${BASE_PRUEBA_DIR:-}" ]]; then
    export BASE_PRUEBA_DIR
    scripts/base_prueba.sh iniciar
    GENOMIA_DATABASE_URL="$(scripts/base_prueba.sh url)"
    export GENOMIA_DATABASE_URL
fi

# --- Ollama ------------------------------------------------------------------------
# Puerto propio, derivado del usuario: en un nodo compartido el 11434 puede ser
# el servidor de otra persona, y entonces el trabajo usaría (o modificaría) sus
# modelos sin darse cuenta.
OLLAMA_PORT="${OLLAMA_PORT:-$((20000 + $(id -u) % 10000))}"
export OLLAMA_HOST="127.0.0.1:$OLLAMA_PORT"
export OLLAMA_BASE_URL="http://$OLLAMA_HOST"
OLLAMA_LOG="logs/ollama-${SLURM_JOB_ID:-local}.log"

port_in_use() {
    python -c "import socket, sys; s = socket.socket(); sys.exit(0 if s.connect_ex(('127.0.0.1', int(sys.argv[1]))) == 0 else 1)" \
        "$OLLAMA_PORT"
}
if port_in_use; then
    echo "El puerto $OLLAMA_PORT ya está en uso en $(hostname) (¿otro servidor de Ollama?). \
Define otro con --export=ALL,OLLAMA_PORT=<puerto>." >&2
    exit 1
fi

# Flash attention y caché KV: las lee el servidor de Ollama desde el entorno.
case "${OLLAMA_KV_CACHE_TYPE:-}" in
    ""|f16|q8_0|q4_0) ;;
    *) echo "OLLAMA_KV_CACHE_TYPE=$OLLAMA_KV_CACHE_TYPE no es válido (f16, q8_0 o q4_0)." >&2
       exit 1 ;;
esac
if [[ -n "${OLLAMA_KV_CACHE_TYPE:-}" && "$OLLAMA_KV_CACHE_TYPE" != f16 \
      && "${OLLAMA_FLASH_ATTENTION:-}" =~ ^(0|false|FALSE|False)$ ]]; then
    echo "Aviso: la caché KV $OLLAMA_KV_CACHE_TYPE requiere flash attention; Ollama \
puede ignorarla con OLLAMA_FLASH_ATTENTION=$OLLAMA_FLASH_ATTENTION." >&2
fi
if [[ -n "${OLLAMA_NUM_PARALLEL:-}" && ! "$OLLAMA_NUM_PARALLEL" =~ ^[1-9][0-9]*$ ]]; then
    echo "OLLAMA_NUM_PARALLEL=$OLLAMA_NUM_PARALLEL no es válido (entero positivo)." >&2
    exit 1
fi
echo "Ollama: flash attention ${OLLAMA_FLASH_ATTENTION:-sin definir (auto)} · \
caché KV ${OLLAMA_KV_CACHE_TYPE:-sin definir (f16)} · \
preguntas en paralelo ${OLLAMA_NUM_PARALLEL:-sin definir (1)}"
[[ -n "${OLLAMA_FLASH_ATTENTION:-}" ]] && export OLLAMA_FLASH_ATTENTION
[[ -n "${OLLAMA_KV_CACHE_TYPE:-}" ]] && export OLLAMA_KV_CACHE_TYPE
[[ -n "${OLLAMA_NUM_PARALLEL:-}" ]] && export OLLAMA_NUM_PARALLEL
# La API deja pasar tantas preguntas a la vez como genera Ollama.
if [[ -z "${GENOMIA_MAX_CONCURRENT:-}" && -n "${OLLAMA_NUM_PARALLEL:-}" ]]; then
    export GENOMIA_MAX_CONCURRENT="$OLLAMA_NUM_PARALLEL"
fi

"${OLLAMA_BIN:-ollama}" serve > "$OLLAMA_LOG" 2>&1 &
OLLAMA_PID=$!

ollama_ready() {
    python -c "import sys, requests; requests.get(sys.argv[1] + '/api/tags', timeout=3).raise_for_status()" \
        "$OLLAMA_BASE_URL" 2>/dev/null
}
for _ in $(seq 1 60); do
    ollama_ready && break
    sleep 2
done
# Si nuestro proceso terminó, quien responde no es nuestro servidor.
if ! kill -0 "$OLLAMA_PID" 2>/dev/null || ! ollama_ready; then
    echo "Ollama no inició en $OLLAMA_BASE_URL; revisa $OLLAMA_LOG" >&2
    exit 1
fi
echo "Ollama propio en $OLLAMA_BASE_URL (proceso $OLLAMA_PID)."

# --- Comando --------------------------------------------------------------------------
if [[ $# -eq 0 ]]; then
    set -- python -m scripts.check_cluster
fi
# API: puerto propio del usuario (en un nodo compartido el 8000 puede ser de
# otra persona) y cómo conectarse desde fuera con un túnel SSH.
export GENOMIA_API_PORT="${GENOMIA_API_PORT:-$((30000 + $(id -u) % 10000))}"
if [[ " $* " == *" api.py "* ]]; then
    echo "API en 127.0.0.1:$GENOMIA_API_PORT de $(hostname). Desde tu computador (si el clúster"
    echo "permite SSH al nodo de un trabajo en curso):"
    echo "  ssh -N -L 8000:127.0.0.1:$GENOMIA_API_PORT -J $USER@<nodo-de-acceso> $USER@$(hostname)"
    echo "y luego usa http://127.0.0.1:8000 (por ejemplo, python scripts/api_client.py)."
fi

echo "Ejecutando: $*"
"$@"
