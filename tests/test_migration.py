"""Pruebas de los resguardos para migrar al clúster.

- El prompt del sistema está congelado: cambiarlo invalida la comparación con
  la evaluación de cierre del desarrollo local (v3-2026-12-02).
- La base oficial no se modifica nunca: las conexiones del asistente son de
  solo lectura y los comandos que escriben exigen una autorización explícita
  y una base sin releases oficiales (ni siquiera basta con que esté vacía).
"""

import os
import unittest
from unittest import mock

import psycopg

import rag
from data_guard import (
    TEST_RELEASE_NAMES,
    WRITE_PERMISSION_VARIABLE,
    classify_releases,
    is_test_database,
    write_refusal,
)
from scripts import build_test_data
from search_variant import connect


def database_available():
    try:
        connect().close()
        return True
    except psycopg.Error:
        return False


ALLOW = {WRITE_PERMISSION_VARIABLE: "1"}

# Versión evaluada en pv2-guardia-v100s-2026-12-18 (respuestas fijas de la
# guardia de entrada; antes, 08744d25fc29 de pv2-concepto-v100s-2026-12-17,
# 06b64b10cb4e de pv2-check3-v100s-2026-12-17 y 16072cd5a706 de
# v3-2026-12-02).
FROZEN_PROMPT_VERSION = "f9d04312865f"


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

    def test_writes_blocked_without_explicit_permission(self):
        # Ni siquiera una base vacía: podría ser la oficial antes de su carga.
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(WRITE_PERMISSION_VARIABLE, None)
            for names in ([], list(TEST_RELEASE_NAMES), ["genomia-oficial"]):
                self.assertIn("bloqueada", write_refusal(names))
                with self.assertRaises(SystemExit):
                    build_test_data.refuse_official_database(FakeConnection(names))

    def test_permission_only_counts_when_exactly_one(self):
        for value in ("", "0", "true", "yes", " 1"):
            with mock.patch.dict(os.environ, {WRITE_PERMISSION_VARIABLE: value}):
                self.assertIsNotNone(write_refusal([]))

    def test_writes_blocked_on_official_database_even_with_permission(self):
        with mock.patch.dict(os.environ, ALLOW):
            with self.assertRaises(SystemExit) as raised:
                build_test_data.refuse_official_database(FakeConnection(["genomia-oficial"]))
        self.assertIn("genomia-oficial", str(raised.exception))

    def test_writes_allowed_on_local_database_with_permission(self):
        with mock.patch.dict(os.environ, ALLOW):
            build_test_data.refuse_official_database(FakeConnection([]))
            build_test_data.refuse_official_database(FakeConnection(list(TEST_RELEASE_NAMES)))


@unittest.skipUnless(database_available(), "Requiere PostgreSQL")
class ReadOnlyConnectionTests(unittest.TestCase):

    def test_assistant_connection_is_read_only(self):
        with connect() as conn:
            self.assertEqual(conn.execute("SHOW transaction_read_only").fetchone()["transaction_read_only"], "on")
            # Una tabla temporal no toca datos, pero PostgreSQL también la
            # rechaza en una transacción de solo lectura.
            with self.assertRaises(psycopg.errors.ReadOnlySqlTransaction):
                conn.execute("CREATE TEMP TABLE prueba_solo_lectura (i int)")

    def test_loader_read_connection_is_read_only(self):
        with build_test_data.connect() as conn:
            self.assertEqual(conn.execute("SHOW transaction_read_only").fetchone()[0], "on")


if __name__ == "__main__":
    unittest.main()


class ReasoningConfigTests(unittest.TestCase):
    """GENOMIA_LLM_REASONING: false para qwen3 (v3) o un nivel para gpt-oss."""

    def read(self, value):
        from unittest import mock
        import config
        env = {} if value is None else {"GENOMIA_LLM_REASONING": value}
        with mock.patch.dict(os.environ, env, clear=False):
            if value is None:
                os.environ.pop("GENOMIA_LLM_REASONING", None)
            return config._get_reasoning("GENOMIA_LLM_REASONING", "false")

    def test_default_is_disabled_as_in_v3(self):
        self.assertIs(self.read(None), False)

    def test_levels_for_gpt_oss(self):
        self.assertEqual(self.read("low"), "low")
        self.assertEqual(self.read(" HIGH "), "high")

    def test_booleans(self):
        self.assertIs(self.read("false"), False)
        self.assertIs(self.read("true"), True)

    def test_invalid_value_fails_clearly(self):
        with self.assertRaisesRegex(ValueError, "GENOMIA_LLM_REASONING"):
            self.read("rapido")
