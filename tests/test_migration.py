"""Pruebas de los resguardos para migrar al clúster.

- El prompt del sistema está congelado: cambiarlo invalida la comparación con
  la evaluación de cierre del desarrollo local (v3-2026-12-02).
- Los datos de prueba no se cargan en una base con datos oficiales.
"""

import unittest
from unittest import mock

import rag
from data_guard import TEST_RELEASE_NAMES, classify_releases, is_test_database
from scripts import build_test_data

# Versión evaluada en v3-2026-12-02 (cierre del desarrollo local).
FROZEN_PROMPT_VERSION = "16072cd5a706"


class FakeConnection:
    def __init__(self, names):
        self.names = names

    def execute(self, query, params=None):
        rows = [{"name": name} for name in self.names]
        return mock.Mock(fetchall=mock.Mock(return_value=rows))


class PromptFreezeTests(unittest.TestCase):

    def test_prompt_is_frozen(self):
        self.assertEqual(
            rag.PROMPT_VERSION, FROZEN_PROMPT_VERSION,
            "El prompt del sistema cambió. Si el cambio es intencional, vuelve a "
            "correr la evaluación completa y actualiza FROZEN_PROMPT_VERSION.",
        )


class DataGuardTests(unittest.TestCase):

    def test_classify_releases(self):
        test, official = classify_releases(["genomia-datos-prueba-rag", "genomia-oficial"])
        self.assertEqual(test, ["genomia-datos-prueba-rag"])
        self.assertEqual(official, ["genomia-oficial"])

    def test_test_database_requires_only_test_releases(self):
        self.assertTrue(is_test_database(FakeConnection(list(TEST_RELEASE_NAMES))))
        self.assertFalse(is_test_database(FakeConnection([*TEST_RELEASE_NAMES, "genomia-oficial"])))
        self.assertFalse(is_test_database(FakeConnection(["genomia-oficial"])))
        self.assertFalse(is_test_database(FakeConnection([])))

    def test_tuple_rows_are_supported(self):
        conn = mock.Mock()
        conn.execute.return_value.fetchall.return_value = [("synthetic-test-catalog",)]
        self.assertTrue(is_test_database(conn))

    def test_loader_refuses_official_database(self):
        with self.assertRaises(SystemExit) as raised:
            build_test_data.refuse_official_database(FakeConnection(["genomia-oficial"]))
        self.assertIn("genomia-oficial", str(raised.exception))

    def test_loader_accepts_empty_or_test_database(self):
        build_test_data.refuse_official_database(FakeConnection([]))
        build_test_data.refuse_official_database(FakeConnection(list(TEST_RELEASE_NAMES)))


if __name__ == "__main__":
    unittest.main()
