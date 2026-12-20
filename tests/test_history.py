"""Pruebas del recorte del historial (history.py) y del tiempo máximo de SQL."""

import os
import tempfile
import unittest
from unittest import mock

import psycopg
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

import history
import rag
import search_variant
from test_tools import SERVICES_READY, FakeLLM, make_evidence, tool_call


def tool_turn(question, answer, call_id, evidence_ids, result="resultado " * 50):
    call = tool_call("buscar_en_internet", {"consulta": question}, call_id)
    return [
        HumanMessage(content=question),
        AIMessage(content="", tool_calls=[call]),
        ToolMessage(content=result, tool_call_id=call_id, name="buscar_en_internet",
                    artifact={"evidence_ids": evidence_ids}),
        AIMessage(content=answer),
    ]


def valid_sequence(messages):
    """Cada ToolMessage sigue a un AIMessage que pidió esa llamada."""

    pending = set()
    for message in messages:
        if isinstance(message, AIMessage):
            pending = {call["id"] for call in message.tool_calls}
        elif isinstance(message, ToolMessage):
            if message.tool_call_id not in pending:
                return False
        else:
            pending = set()
    return True


class TrimHistoryTests(unittest.TestCase):

    def setUp(self):
        self.system = SystemMessage(content="prompt")
        self.turn1 = tool_turn("primera pregunta", "respuesta uno [1]", "c1", [1])
        self.turn2 = tool_turn("segunda pregunta", "respuesta dos [2]", "c2", [2])
        self.messages = [self.system, *self.turn1, *self.turn2]

    def tokens(self, messages):
        return history.count_tokens(messages, 2.6)

    def test_no_trim_under_budget(self):
        kept, report = history.trim_history(self.messages, 10_000, 2.6)
        self.assertIs(kept, self.messages)
        self.assertIsNone(report)

    def test_strips_tools_of_oldest_turn_first(self):
        stripped = history.strip_tools(self.turn1)
        budget = self.tokens(stripped + self.turn2)
        kept, report = history.trim_history(self.messages, budget, 2.6)

        self.assertEqual(kept, [self.system, *stripped, *self.turn2])
        self.assertEqual([m.content for m in stripped], ["primera pregunta", "respuesta uno [1]"])
        self.assertEqual(report["stripped_turns"], 1)
        self.assertEqual(report["dropped_turns"], 0)
        self.assertLessEqual(report["tokens_after"], budget)
        self.assertTrue(valid_sequence(kept))

    def test_drops_whole_turns_when_stripping_is_not_enough(self):
        budget = self.tokens(history.strip_tools(self.turn2))
        kept, report = history.trim_history(self.messages, budget, 2.6)

        self.assertEqual(kept, [self.system, *history.strip_tools(self.turn2)])
        self.assertEqual(report["dropped_turns"], 1)
        self.assertEqual(report["dropped_user_texts"], ["primera pregunta"])
        self.assertTrue(valid_sequence(kept))

    def test_negative_budget_keeps_only_system(self):
        kept, report = history.trim_history(self.messages, -5, 2.6)
        self.assertEqual(kept, [self.system])
        self.assertEqual(report["dropped_turns"], 2)

    def test_visible_evidence_ids(self):
        self.assertEqual(history.visible_evidence_ids(self.messages), {1, 2})
        kept, _ = history.trim_history(
            self.messages, self.tokens(history.strip_tools(self.turn1) + self.turn2), 2.6,
        )
        self.assertEqual(history.visible_evidence_ids(kept), {2})
        # La respuesta conservada del turno 1 cita [1]: sigue citable.
        answer = AIMessage(content="respuesta uno [1]", response_metadata={"cited_ids": [1]})
        self.assertEqual(history.visible_evidence_ids([self.system, answer]), {1})

    def test_budget_reserves_a_full_turn(self):
        budget = history.history_budget(16384, 6000, 2048, 8000, "", 2.6)
        # 16384 - 6000 - 2048 - ceil(10000 / 2,6) - ceil(60 / 2,6)
        self.assertEqual(budget, 16384 - 6000 - 2048 - 3847 - 24)

    def test_message_chars_counts_tool_calls(self):
        plain = AIMessage(content="")
        with_call = self.turn1[1]
        self.assertGreater(history.message_chars(with_call), history.message_chars(plain))


class SessionTrimTests(unittest.TestCase):
    """El recorte dentro de rag.stream_answer, con el LLM y las herramientas falsos."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = mock.patch.object(rag, "TURN_LOG_PATH", os.path.join(directory.name, "t.jsonl"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.session = rag.Session()

    def ask(self, question, *responses, payload=None, max_tokens=None, trim=True):
        fake = FakeLLM(*responses)
        with mock.patch.object(rag, "LLM", fake), \
                mock.patch.object(rag, "LLM_WITH_TOOLS", fake), \
                mock.patch.object(rag, "HISTORY_MAX_TOKENS", max_tokens), \
                mock.patch.object(rag, "HISTORY_TRIM", trim), \
                mock.patch.object(rag, "run_tool", return_value=payload or {}):
            return rag.answer_question(question, self.session)

    def tool_question(self, question, key, answer):
        call = tool_call("buscar_en_internet", {"consulta": question}, f"call_{key}")
        return self.ask(
            question,
            AIMessage(content="", tool_calls=[call]),
            AIMessage(content=answer),
            payload={"evidence": [make_evidence(key, "dato " * 300)]},
        )

    def test_tool_messages_record_their_evidence(self):
        self.tool_question("pregunta uno", "pubmed:1", "Dato uno [1].")
        tool_messages = [m for m in self.session.messages if isinstance(m, ToolMessage)]
        self.assertEqual(tool_messages[0].artifact, {"evidence_ids": [1]})

    def test_no_trim_by_default_in_short_conversations(self):
        self.tool_question("pregunta uno", "pubmed:1", "Dato uno [1].")
        record = self.tool_question("pregunta dos", "pubmed:2", "Dato dos [2].")
        self.assertNotIn("history_trim", record)
        self.assertFalse(self.session.history_trimmed)

    def strip_first_turn_budget(self):
        _, turns = history.split_turns(self.session.messages)
        return history.count_tokens(
            history.strip_tools(turns[0]) + turns[1], rag.CHARS_PER_TOKEN,
        )

    def test_final_answer_keeps_its_valid_citations(self):
        self.tool_question("pregunta uno", "pubmed:1", "Dato uno [1] y [7].")
        answer = self.session.messages[-1]
        self.assertEqual(answer.response_metadata["cited_ids"], [1])

    def test_trimmed_evidence_cannot_be_cited(self):
        # La respuesta del turno 1 no citó [1]: tras quitarle las
        # herramientas, [1] ya no está a la vista del modelo.
        self.tool_question("pregunta uno", "pubmed:1", "Dato uno.")
        self.tool_question("pregunta dos", "pubmed:2", "Dato dos [2].")

        record = self.ask(
            "y cuál es la diferencia?",
            AIMessage(content="Según [1] y [2], son distintos."),
            max_tokens=self.strip_first_turn_budget(),
        )

        self.assertEqual(record["history_trim"]["stripped_turns"], 1)
        self.assertEqual(record["history_trim"]["dropped_turns"], 0)
        self.assertTrue(self.session.history_trimmed)
        self.assertEqual(record["cited_ids"], [2])
        self.assertEqual(record["invalid_citations"], [1])
        self.assertTrue(valid_sequence(self.session.messages))

    def test_citations_of_kept_answers_stay_valid(self):
        # DEV-M-06-T8 (pdev-recorte-mac-2026-12-19): "rs6025 corresponde al
        # gen F5 [1]" repite una cita de una respuesta que sigue a la vista.
        self.tool_question("pregunta uno", "pubmed:1", "Dato uno [1].")
        self.tool_question("pregunta dos", "pubmed:2", "Dato dos [2].")

        record = self.ask(
            "cuál era la primera?",
            AIMessage(content="La primera era el dato uno [1]."),
            max_tokens=self.strip_first_turn_budget(),
        )

        self.assertEqual(record["history_trim"]["stripped_turns"], 1)
        self.assertEqual(record["cited_ids"], [1])
        self.assertEqual(record["invalid_citations"], [])
        self.assertNotIn("discarded_answer", record)

    def test_dropped_questions_still_count_as_user_texts(self):
        self.tool_question("frecuencia en SYN_CHL_SUR", "pubmed:1", "Dato uno [1].")
        record = self.ask("y eso?", AIMessage(content="No tengo más datos."), max_tokens=1)

        self.assertEqual(record["history_trim"]["dropped_turns"], 1)
        self.assertEqual(self.session.dropped_user_texts, ["frecuencia en SYN_CHL_SUR"])
        self.assertEqual(rag.user_messages(self.session), ["frecuencia en SYN_CHL_SUR", "y eso?"])

    def test_trim_can_be_disabled(self):
        self.tool_question("pregunta uno", "pubmed:1", "Dato uno [1].")
        record = self.ask("y eso?", AIMessage(content="Dato uno [1]."), max_tokens=1, trim=False)
        self.assertNotIn("history_trim", record)
        self.assertEqual(record["cited_ids"], [1])


class StatementTimeoutTests(unittest.TestCase):

    def test_options_keep_existing_ones(self):
        self.assertEqual(
            search_variant.connection_options("dbname=genomia host=/tmp", 30000),
            "-c statement_timeout=30000",
        )
        self.assertEqual(
            search_variant.connection_options(
                "dbname=genomia options='-c search_path=public'", 500,
            ),
            "-c search_path=public -c statement_timeout=500",
        )

    @unittest.skipUnless(SERVICES_READY, "requiere PostgreSQL y Ollama")
    def test_connection_has_timeout_and_cancels_slow_queries(self):
        with search_variant.connect() as conn:
            self.assertEqual(conn.execute("SHOW statement_timeout").fetchone()["statement_timeout"],
                             f"{search_variant.DB_STATEMENT_TIMEOUT_MS // 1000}s")
        with mock.patch.object(search_variant, "DB_STATEMENT_TIMEOUT_MS", 100):
            with self.assertRaises(psycopg.errors.QueryCanceled):
                with search_variant.connect() as conn:
                    conn.execute("SELECT pg_sleep(1)")


if __name__ == "__main__":
    unittest.main()
