"""Distingue la base de desarrollo (datos de prueba) de la base oficial.

La base local (y la base de prueba del clúster que crea
``scripts/base_prueba.sh``) contiene dos releases de prueba:

- ``genomia-datos-prueba-rag``: la carga ``scripts/build_test_data.py``.
- ``synthetic-test-catalog``: la carga ``seeds/test_genetic_data.sql`` del
  repositorio genomia-db-main (variantes TESTVAR_*, poblaciones TST_*).

En la base oficial solo debe haber datos oficiales. Este módulo permite:

- bloquear toda escritura salvo autorización explícita
  (GENOMIA_ALLOW_TEST_DATA_WRITES=1) en una base sin releases oficiales;
- omitir las pruebas de integración que dependen de los datos de prueba (y
  las que escriben filas temporales) cuando la base es la oficial;
- avisar en el chequeo del clúster si quedaron releases de prueba.

Además, el asistente, la evaluación y el chequeo abren conexiones de solo
lectura (search_variant.connect). La base oficial no se modifica nunca.
"""

import os

TEST_RELEASE_NAMES = ("genomia-datos-prueba-rag", "synthetic-test-catalog")

# Única forma de permitir escrituras (solo en la base local de desarrollo).
# No está en .env.example y scripts/genomia.sbatch la elimina.
WRITE_PERMISSION_VARIABLE = "GENOMIA_ALLOW_TEST_DATA_WRITES"


def release_names(conn):
    """Nombres de todos los releases de la base (cualquier estado)."""

    rows = conn.execute("SELECT DISTINCT name FROM data_release ORDER BY name").fetchall()
    return [row["name"] if isinstance(row, dict) else row[0] for row in rows]


def classify_releases(names):
    """Separa los nombres en (releases de prueba, releases oficiales)."""

    test = [name for name in names if name in TEST_RELEASE_NAMES]
    official = [name for name in names if name not in TEST_RELEASE_NAMES]
    return test, official


def is_test_database(conn):
    """True si la base tiene datos de prueba y ningún release oficial."""

    test, official = classify_releases(release_names(conn))
    return bool(test) and not official


def writes_allowed():
    """True solo si se autorizó explícitamente escribir en la base local."""

    return os.getenv(WRITE_PERMISSION_VARIABLE) == "1"


def write_refusal(names):
    """Motivo para no escribir en la base, o None si se puede escribir.

    Se escribe solo si (1) se autorizó explícitamente con
    GENOMIA_ALLOW_TEST_DATA_WRITES=1 y (2) la base no tiene ningún release
    oficial. Una base vacía NO basta: sin la autorización explícita tampoco se
    escribe, porque podría ser la base oficial antes de su carga.
    """

    if not writes_allowed():
        return (
            "Escritura bloqueada: este comando modifica la base y solo se permite en la "
            f"base local de desarrollo, definiendo {WRITE_PERMISSION_VARIABLE}=1 en el comando."
        )
    _, official = classify_releases(names)
    if official:
        return (
            "Escritura bloqueada: la base tiene releases que no son de prueba ("
            + ", ".join(official) + ")."
        )
    return None
