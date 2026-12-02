"""Distingue la base de desarrollo (datos de prueba) de la base oficial.

La base local contiene dos releases de prueba:

- ``genomia-datos-prueba-rag``: la carga ``scripts/build_test_data.py``.
- ``synthetic-test-catalog``: la carga ``seeds/test_genetic_data.sql`` del
  repositorio genomia-db-main (variantes TESTVAR_*, poblaciones TST_*).

En el clúster solo debe haber datos oficiales. Este módulo permite:

- impedir que los datos de prueba se carguen en una base con datos oficiales;
- omitir las pruebas de integración que dependen de los datos de prueba (y
  las que escriben filas temporales) cuando la base es la oficial;
- avisar en el chequeo del clúster si quedaron releases de prueba.
"""

TEST_RELEASE_NAMES = ("genomia-datos-prueba-rag", "synthetic-test-catalog")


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
