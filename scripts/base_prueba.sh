#!/bin/bash
# Base GenomIA de PRUEBA en una carpeta personal (PostgreSQL propio, sin root).
#
# Reproduce la base de desarrollo local: esquema v1.5 de genomia-db-main, sus
# datos sintéticos (seeds/test_genetic_data.sql) y los datos de prueba del
# asistente (scripts/build_test_data.py load, con --chr22 si existe
# data/documents.jsonl). Sirve para probar el asistente en el clúster mientras
# la base oficial no está en producción.
#
# Uso (desde la raíz del proyecto, con el entorno de Python activado):
#   scripts/base_prueba.sh crear      # una vez: initdb + esquema + datos de prueba
#   scripts/base_prueba.sh iniciar    # levanta PostgreSQL en ESTE nodo
#   scripts/base_prueba.sh estado     # ¿está en marcha? conteos de la base
#   scripts/base_prueba.sh url        # cadena de conexión para GENOMIA_DATABASE_URL
#   scripts/base_prueba.sh detener
#   scripts/base_prueba.sh borrar     # elimina la carpeta (pide confirmación)
#
# Para usarla en un trabajo con GPU, scripts/genomia.sbatch la inicia y la
# detiene sola si se define BASE_PRUEBA_DIR:
#   sbatch --export=ALL,BASE_PRUEBA_DIR=$HOME/genomia-prueba scripts/genomia.sbatch \
#       python -m scripts.check_cluster --base-prueba
#
# Variables opcionales:
#   BASE_PRUEBA_DIR     carpeta de la base           (por omisión ~/genomia-prueba)
#   BASE_PRUEBA_PUERTO  puerto                       (por omisión 5434)
#   BASE_PRUEBA_SOCKET  carpeta del socket           (por omisión /tmp/genomia-prueba-$USER)
#   PG_BIN              binarios de PostgreSQL       (por omisión ~/software/pg-env/bin, o el PATH)
#   GENOMIA_DB_DIR      repositorio genomia-db-main  (por omisión ../genomia-db-main)
#   PYTHON              intérprete con psycopg       (por omisión python)
#
# Seguridad:
# - Es una instancia NUEVA y propia: nunca se conecta a la base oficial. La
#   única escritura (build_test_data load) recibe la conexión de esta instancia
#   y la autorización GENOMIA_ALLOW_TEST_DATA_WRITES=1 solo para ese comando.
# - No abre puertos de red (listen_addresses=''): solo acepta conexiones por un
#   socket local en una carpeta con permisos 700, accesible solo para tu usuario.
# - Solo "borrar" elimina archivos, y solo en una carpeta creada por este script.

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE_DIR="${BASE_PRUEBA_DIR:-$HOME/genomia-prueba}"
PORT="${BASE_PRUEBA_PUERTO:-5434}"
SOCKET_DIR="${BASE_PRUEBA_SOCKET:-/tmp/genomia-prueba-${USER:-$(id -un)}}"
DB_DIR="${GENOMIA_DB_DIR:-$PROJECT_DIR/../genomia-db-main}"
SCHEMA_SQL="$DB_DIR/desing/GenomIA v01.5.sql"
SEED_SQL="$DB_DIR/seeds/test_genetic_data.sql"
CHR22_FILE="$PROJECT_DIR/data/documents.jsonl"
PYTHON="${PYTHON:-python}"
DB_NAME="genomia_prueba"

DATA_DIR="$BASE_DIR/data"
LOG_FILE="$BASE_DIR/postgres.log"
MARKER="$BASE_DIR/.creada-por-genomia-rag"
HOST_FILE="$BASE_DIR/servidor.nodo"   # nodo donde está en marcha

if [[ -z "${PG_BIN:-}" && -x "$HOME/software/pg-env/bin/initdb" ]]; then
    PG_BIN="$HOME/software/pg-env/bin"
fi
pg() { "${PG_BIN:+$PG_BIN/}$1" "${@:2}"; }

die() { echo "Error: $*" >&2; exit 1; }

dsn() { echo "dbname=$DB_NAME host=$SOCKET_DIR port=$PORT"; }

running_here() {
    [[ -f "$DATA_DIR/postmaster.pid" ]] && pg pg_ctl -D "$DATA_DIR" status >/dev/null 2>&1
}

start() {
    [[ -f "$MARKER" ]] || die "No existe una base de prueba en $BASE_DIR. Ejecuta primero: $0 crear"
    if [[ -f "$HOST_FILE" ]]; then
        local node; node="$(cat "$HOST_FILE")"
        if [[ "$node" != "$(hostname)" ]]; then
            # La carpeta está en un disco compartido: dos servidores sobre los
            # mismos datos la corromperían.
            die "La base parece estar en marcha en el nodo $node. Deténla allí ($0 detener). \
Si ese trabajo ya terminó de forma abrupta, borra $HOST_FILE y vuelve a intentarlo."
        fi
        if running_here; then
            echo "PostgreSQL ya está en marcha en $(hostname)."
            return
        fi
    fi
    mkdir -p "$SOCKET_DIR"
    chmod 700 "$SOCKET_DIR"
    pg pg_ctl -D "$DATA_DIR" -l "$LOG_FILE" -w -t 60 \
        -o "-c listen_addresses='' -p $PORT -k $SOCKET_DIR" start >/dev/null \
        || die "PostgreSQL no inició; revisa $LOG_FILE"
    hostname > "$HOST_FILE"
    echo "PostgreSQL en marcha en $(hostname). Conexión: $(dsn)"
}

stop() {
    if running_here; then
        pg pg_ctl -D "$DATA_DIR" -m fast -w stop >/dev/null
        echo "PostgreSQL detenido."
    else
        echo "PostgreSQL no estaba en marcha en este nodo."
    fi
    if [[ -f "$HOST_FILE" && "$(cat "$HOST_FILE")" == "$(hostname)" ]]; then
        rm -f "$HOST_FILE"
    fi
}

create() {
    [[ -e "$BASE_DIR" ]] && die "$BASE_DIR ya existe. Para recrearla: $0 borrar y luego $0 crear."
    [[ -f "$SCHEMA_SQL" ]] || die "No encuentro el esquema: $SCHEMA_SQL (define GENOMIA_DB_DIR)."
    [[ -f "$SEED_SQL" ]] || die "No encuentro los datos sintéticos: $SEED_SQL (define GENOMIA_DB_DIR)."
    [[ -f "$PROJECT_DIR/seeds/curated_variants.json" ]] || die "Falta seeds/curated_variants.json del proyecto."
    command -v "${PG_BIN:+$PG_BIN/}initdb" >/dev/null || die "No encuentro initdb (define PG_BIN)."
    "$PYTHON" -c "import psycopg" 2>/dev/null || die "$PYTHON no tiene psycopg: activa el entorno del proyecto."

    local chr22=""
    if [[ -f "$CHR22_FILE" ]]; then
        chr22="--chr22"
    else
        echo "Aviso: no existe data/documents.jsonl; se cargan los datos de prueba sin las 10.000 variantes de chr22."
    fi

    mkdir -p "$BASE_DIR"
    chmod 700 "$BASE_DIR"
    touch "$MARKER"
    echo "1/5 Inicializando PostgreSQL en $DATA_DIR"
    # Sin acceso por red (reject); por socket local, solo tu usuario puede
    # llegar a él porque su carpeta tiene permisos 700.
    pg initdb -D "$DATA_DIR" -U "${USER:-$(id -un)}" --encoding=UTF8 --locale=C \
        --auth-local=trust --auth-host=reject >"$BASE_DIR/initdb.log" 2>&1 \
        || die "initdb falló; revisa $BASE_DIR/initdb.log"

    start
    trap stop EXIT

    echo "2/5 Creando la base $DB_NAME"
    pg createdb -h "$SOCKET_DIR" -p "$PORT" "$DB_NAME"

    echo "3/5 Aplicando el esquema v1.5"
    pg psql -q -X -v ON_ERROR_STOP=1 -h "$SOCKET_DIR" -p "$PORT" -d "$DB_NAME" -f "$SCHEMA_SQL" >/dev/null

    echo "4/5 Cargando los datos sintéticos de genomia-db-main (test_genetic_data.sql)"
    pg psql -q -X -v ON_ERROR_STOP=1 -h "$SOCKET_DIR" -p "$PORT" -d "$DB_NAME" -f "$SEED_SQL" >/dev/null

    echo "5/5 Cargando los datos de prueba del asistente (build_test_data load $chr22)"
    # Única autorización de escritura del proyecto, limitada a este comando y a
    # la base recién creada (GENOMIA_DATABASE_URL apunta a esta instancia).
    (cd "$PROJECT_DIR" && GENOMIA_DATABASE_URL="$(dsn)" GENOMIA_ALLOW_TEST_DATA_WRITES=1 \
        "$PYTHON" -m scripts.build_test_data load $chr22)

    echo "Base de prueba lista en $BASE_DIR (queda detenida)."
    echo "Para usarla: $0 iniciar   y   export GENOMIA_DATABASE_URL=\"\$($0 url)\""
}

status() {
    if ! running_here; then
        echo "PostgreSQL no está en marcha en $(hostname)."
        if [[ -f "$HOST_FILE" ]]; then
            echo "Registrada en marcha en el nodo: $(cat "$HOST_FILE")"
        fi
        return 0
    fi
    echo "PostgreSQL en marcha en $(hostname). Conexión: $(dsn)"
    pg psql -X -h "$SOCKET_DIR" -p "$PORT" -d "$DB_NAME" -c "
        SELECT (SELECT count(*) FROM variant) AS variantes,
               (SELECT count(*) FROM population) AS poblaciones,
               (SELECT count(*) FROM allele_frequency) AS frecuencias,
               (SELECT string_agg(name || ' ' || version, ', ') FROM data_release) AS releases;"
}

remove() {
    [[ -f "$MARKER" ]] || die "$BASE_DIR no fue creada por este script; no la borro."
    if running_here; then
        stop
    fi
    if [[ "${1:-}" != "--si" ]]; then
        read -r -p "Se eliminará $BASE_DIR. Escribe 'borrar' para confirmar: " answer
        [[ "$answer" == "borrar" ]] || die "Cancelado."
    fi
    rm -rf -- "$BASE_DIR"
    echo "Eliminada $BASE_DIR."
}

case "${1:-}" in
    crear) create ;;
    iniciar) start ;;
    detener) stop ;;
    estado) status ;;
    url) dsn ;;
    borrar) remove "${2:-}" ;;
    *) sed -n '2,22p' "$0"; exit 2 ;;
esac
