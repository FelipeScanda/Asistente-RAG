#!/bin/bash
# Trabajo Slurm del asistente GenomIA: levanta Ollama en el nodo con GPU y
# ejecuta un comando del proyecto (por omisión, el chequeo del clúster).
#
# Uso (desde la raíz del proyecto en el clúster):
#   mkdir -p logs
#   sbatch scripts/genomia.sbatch                                   # chequeo
#   sbatch scripts/genomia.sbatch python -m scripts.check_cluster --pregunta "¿Qué sabes de rs671?"
#   sbatch scripts/genomia.sbatch python -m evaluation.run_queries --run-id cluster-AAAA-MM-DD
#
# Variables opcionales (en .env o con sbatch --export=ALL,VAR=valor):
#   PROJECT_DIR     raíz del proyecto (por omisión, el directorio desde el que se envía)
#   PYTHON_ENV      entorno virtual (por omisión ~/software/rag-env)
#   OLLAMA_BIN      ejecutable de Ollama (por omisión, "ollama" del PATH)
#   OLLAMA_MODELS   carpeta con los modelos ya descargados (los nodos pueden no tener internet)
#   OLLAMA_PORT     puerto de Ollama en el nodo (por omisión 11434)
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

if [[ -f .env ]]; then
    set -a; source .env; set +a
fi
# Nunca se autoriza escribir en la base desde el clúster.
unset GENOMIA_ALLOW_TEST_DATA_WRITES

PYTHON_ENV="${PYTHON_ENV:-$HOME/software/rag-env}"
source "$PYTHON_ENV/bin/activate"

echo "Nodo: $(hostname) · trabajo ${SLURM_JOB_ID:-local} · GPU: ${CUDA_VISIBLE_DEVICES:-ninguna}"
command -v nvidia-smi >/dev/null && nvidia-smi --query-gpu=name,memory.total --format=csv,noheader || true

cleanup() {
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
OLLAMA_PORT="${OLLAMA_PORT:-11434}"
export OLLAMA_HOST="127.0.0.1:$OLLAMA_PORT"
export OLLAMA_BASE_URL="http://$OLLAMA_HOST"
"${OLLAMA_BIN:-ollama}" serve > "logs/ollama-${SLURM_JOB_ID:-local}.log" 2>&1 &
OLLAMA_PID=$!

ollama_ready() {
    python -c "import sys, requests; requests.get(sys.argv[1] + '/api/tags', timeout=3).raise_for_status()" \
        "$OLLAMA_BASE_URL" 2>/dev/null
}
for _ in $(seq 1 60); do
    ollama_ready && break
    sleep 2
done
if ! ollama_ready; then
    echo "Ollama no respondió en $OLLAMA_BASE_URL; revisa logs/ollama-${SLURM_JOB_ID:-local}.log" >&2
    exit 1
fi

# --- Comando --------------------------------------------------------------------------
if [[ $# -eq 0 ]]; then
    set -- python -m scripts.check_cluster
fi
echo "Ejecutando: $*"
"$@"
