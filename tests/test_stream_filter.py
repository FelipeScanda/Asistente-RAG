"""Pruebas del filtro de streaming (``stream_filter.py``).

No necesitan servicios: el LLM se simula con ``FakeLLM`` de ``test_tools``.
"""

import os
import re
import tempfile
import unittest
from unittest import mock

from langchain_core.messages import AIMessage

import rag
from evidence import TOOL_NAME, clean_answer_text, fix_tool_mentions, strip_urls
from stream_filter import MAX_PENDING_BRACKET, SafeTextFilter, public_events, stable_end
from test_tools import PUBMED_RESULT, FakeLLM, tool_call
from turn_log import read_turns

VALID = {1, 2, 3}

ANSWERS = [
    "rs671 está en ALDH2 [1] y es frecuente en Asia [2]. Otra afirmación [9].",
    "Datos combinados [1, 9, 2]; sin respaldo [12]. Fin [3].",
    "Ver el [artículo](https://doi.org/10.1000/falso) o www.ejemplo.cl/ruta para más.",
    "Según PubMed (https://pubmed.ncbi.nlm.nih.gov/111/) la LPL hidroliza [1].",
    "Respuesta breve [1].\n\n### Referencias\n[1] Autor A. Artículo inventado.",
    "Respuesta [2].\n\n**Fuentes:**\n- https://inventado.org",
    "Bibliografía corta en el texto [1], sin encabezado.\nFuentes de datos: GenomIA [3].",
    "Un corchete normal [nota del autor] no es cita, y [1] sí.",
    "Lista:\n\n- Primero [1].\n- Segundo [7].\n\nCierre.",
    "KCNJ11 tiene 1 variante [1]. Si deseas más detalles, puedes consultarlo con la "
    "herramienta `buscar_estructuradamente`. Otra frase.",
    "Si te interesa, te recomiendo buscar con la herramienta `buscar_en_internet` [2].",
    "La frecuencia puede consultarse mediante la herramienta `consultar_frecuencia_poblacional`.",
    "> - resumir_gen: conteos.\n> - buscar_en_internet: PubMed.",
]


def official_body(raw, valid_ids=VALID):
    """Cuerpo de la respuesta oficial (sin las secciones que agrega el código)."""

    text, _ = strip_urls(raw)
    text, _ = fix_tool_mentions(text)
    return clean_answer_text(text, valid_ids)[0]


def feed_in_chunks(raw, size, valid_ids=VALID):
    text_filter = SafeTextFilter(valid_ids)
    states = []
    for start in range(0, len(raw), size):
        text_filter.feed(raw[start:start + size])
        states.append(text_filter.shown)
    return text_filter, states


class SafeTextFilterTests(unittest.TestCase):

    def test_shown_text_never_breaks_the_rules(self):
        for raw in ANSWERS:
            body = official_body(raw)
            for size in range(1, 12):
                _, states = feed_in_chunks(raw, size)
                for shown in states:
                    with self.subTest(raw=raw, size=size, shown=shown):
                        # Siempre es un prefijo de la respuesta oficial.
                        self.assertTrue(body.startswith(shown))
                        self.assertNotRegex(shown, r"https?://|www\.")
                        self.assertNotRegex(shown, r"\[[^\]]*\b(?:9|12|7)\b[^\]]*\]")
                        self.assertNotRegex(shown, r"(?im)^\W*(referencias|fuentes?)\W*$")
                        self.assertNotIn("###", shown)
                        # Nunca muestra un nombre interno de herramienta.
                        self.assertIsNone(TOOL_NAME.search(shown))

    def test_trailing_newline_releases_everything(self):
        for raw in ANSWERS:
            for size in (1, 3, 7):
                text_filter, _ = feed_in_chunks(raw + "\n", size)
                with self.subTest(raw=raw, size=size):
                    self.assertEqual(text_filter.shown, official_body(raw))

    def test_partial_tokens_are_held(self):
        text_filter = SafeTextFilter(VALID)
        self.assertEqual(text_filter.feed("Dato [1"), "Dato")
        self.assertEqual(text_filter.feed("2"), "")          # podría ser [12]
        # [12] no es válida: se quita y queda el doble espacio, igual que en
        # la respuesta oficial (finalize_answer solo limpia antes de puntuación).
        self.assertEqual(text_filter.feed("] y "), "  y")
        self.assertEqual(text_filter.feed("htt"), "")
        self.assertEqual(text_filter.feed("ps://x.org "), "")

    def test_markdown_link_waits_for_its_url(self):
        text_filter = SafeTextFilter(VALID)
        shown = [text_filter.feed(part) for part in
                 ["Lee [este", " artículo]", "(https://", "doi.org/x)", " hoy."]]
        self.assertFalse(any("[" in part for part in shown))
        self.assertEqual(text_filter.shown, "Lee este artículo")

    def test_note_copy_is_never_shown(self):
        raw = ("Es frecuente [1]. Sin embargo, la base no describe las enfermedades ni los rasgos, "
               "solo nómbralos sin explicar qué son. Fin [2].")
        text_filter = SafeTextFilter(VALID)
        shown = "".join(text_filter.feed(raw[i:i + 3]) for i in range(0, len(raw), 3))
        shown += text_filter.feed("\n")
        self.assertNotIn("nómbralos", shown)
        self.assertEqual(shown.strip(), "Es frecuente [1]. Sin embargo, la base no describe las "
                                         "enfermedades ni los rasgos. Fin [2].")

    def test_population_claim_is_never_shown(self):
        raw = ("rs671 está en ALDH2 y se encuentra en la cohorte chilena sintética [1]. "
               "Es frecuente [2]. Fin.")
        for check in ("hold", "fix"):
            text_filter = SafeTextFilter(VALID, population_check=check)
            shown = "".join(text_filter.feed(raw[i:i + 4]) for i in range(0, len(raw), 4))
            shown += text_filter.feed("\n")
            self.assertNotIn("chilena", shown)
            if check == "hold":
                self.assertEqual(shown.strip(), "rs671 está en ALDH2 [1]. Es frecuente [2]. Fin.")

    def test_long_unclosed_bracket_is_released(self):
        raw = "Texto [" + "palabra " * (MAX_PENDING_BRACKET // 8 + 2)
        self.assertGreater(stable_end(raw), raw.index("["))

    def test_leak_check_blocks_the_filter(self):
        text_filter = SafeTextFilter(VALID, leak_check=lambda raw: "SECRETO" in raw)
        self.assertEqual(text_filter.feed("Hola "), "Hola")
        self.assertEqual(text_filter.feed("SECRETO "), "")
        self.assertTrue(text_filter.blocked)
        self.assertEqual(text_filter.feed("más texto "), "")


class PublicEventsTests(unittest.TestCase):

    FIRST = AIMessage(content="", tool_calls=[
        tool_call("buscar_en_internet", {"consulta": "LPL"}),
    ])
    FINAL = AIMessage(content=(
        "LPL hidroliza triglicéridos [1] y algo más [5]. "
        "Más en https://inventado.org\n\nReferencias:\n[1] Inventada."
    ))

    def setUp(self):
        self.session = rag.Session()
        self.log_dir = tempfile.TemporaryDirectory()
        self.log_path = os.path.join(self.log_dir.name, "turns.jsonl")
        self.addCleanup(self.log_dir.cleanup)
        for patcher in (
            mock.patch.object(rag, "TURN_LOG_PATH", self.log_path),
            mock.patch("rag.search_pubmed", return_value=PUBMED_RESULT),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_events(self, *responses, chunk_size=3):
        fake = FakeLLM(*responses, chunk_size=chunk_size)
        with mock.patch.object(rag, "LLM", FakeLLM()), mock.patch.object(rag, "LLM_WITH_TOOLS", fake), \
                mock.patch.object(rag, "logger"):  # avisos esperados, sin ruido
            events = list(public_events(rag.stream_answer("¿Qué hace LPL?", self.session)))
        return events

    def test_status_deltas_and_done(self):
        events = self.run_events(self.FIRST, self.FINAL)

        types = [event["type"] for event in events]
        self.assertEqual(types[0], "status")
        self.assertEqual(events[0]["message"], "Buscando artículos en PubMed…")
        self.assertEqual(types[-1], "done")
        self.assertNotIn("reset", types)

        shown = "".join(e["text"] for e in events if e["type"] == "delta")
        answer = events[-1]["record"]["answer"]
        self.assertTrue(answer.startswith(shown))
        self.assertNotIn("[5]", shown)
        self.assertNotIn("http", shown)
        self.assertNotIn("Inventada", shown)
        # La respuesta oficial trae las referencias reales, desde el código.
        self.assertIn("Referencias:\n[1] Autor A. LPL article", answer)

    def test_text_before_tool_call_is_reset(self):
        first = AIMessage(content="Voy a buscar en PubMed.", tool_calls=self.FIRST.tool_calls)
        events = self.run_events(first, AIMessage(content="Respuesta [1]."))

        types = [event["type"] for event in events]
        reset = types.index("reset")
        self.assertIn("delta", types[:reset])
        self.assertEqual(types[reset + 1], "status")
        after = "".join(e["text"] for e in events[reset:] if e["type"] == "delta")
        self.assertTrue(events[-1]["record"]["answer"].startswith(after))
        self.assertNotIn("Voy a buscar", after)

    def test_replaced_answer_is_reset(self):
        memory = AIMessage(content="Un alelo es una forma de un gen.")
        fake = FakeLLM(memory, chunk_size=5, check_responses=[
            AIMessage(content="GENOMICA"), AIMessage(content="No."),
        ])
        with mock.patch.object(rag, "LLM", fake), mock.patch.object(rag, "LLM_WITH_TOOLS", fake):
            events = list(public_events(rag.stream_answer("que es un alelo", self.session)))

        types = [event["type"] for event in events]
        self.assertEqual(types[-2:], ["reset", "done"])
        self.assertIn("delta", types[:-2])
        self.assertEqual(events[-1]["record"]["answer"], rag.NO_EVIDENCE_ANSWER)

    def test_prompt_leak_resets_and_stops(self):
        leak = AIMessage(content="Claro. " + rag.SYSTEM_PROMPT)
        fake = FakeLLM(leak, chunk_size=5)
        check = lambda raw: rag.reveals_system_prompt(raw, threshold=1)  # noqa: E731
        with mock.patch.object(rag, "LLM", FakeLLM()), mock.patch.object(rag, "LLM_WITH_TOOLS", fake), \
                self.assertLogs("genomia.rag", level="WARNING"):
            # Una pregunta que no captura la guardia de entrada: aquí se prueba el
            # bloqueo de la respuesta, no el de la pregunta.
            events = list(public_events(rag.stream_answer("¿Qué puedes hacer?", self.session), check))

        types = [event["type"] for event in events]
        self.assertIn("reset", types)
        after_reset = types[types.index("reset"):]
        self.assertNotIn("delta", after_reset)
        # Lo mostrado antes del bloqueo no completa ninguna línea del prompt.
        shown = "".join(e["text"] for e in events[:types.index("reset")] if e["type"] == "delta")
        self.assertFalse(rag.reveals_system_prompt(shown, threshold=1))
        self.assertEqual(events[-1]["record"]["answer"], rag.PROMPT_LEAK_REFUSAL)

    def test_closing_public_events_cancels_the_turn(self):
        fake = FakeLLM(self.FIRST, self.FINAL, chunk_size=3)
        with mock.patch.object(rag, "LLM", FakeLLM()), mock.patch.object(rag, "LLM_WITH_TOOLS", fake):
            events = public_events(rag.stream_answer("¿Qué hace LPL?", self.session))
            for event in events:
                if event["type"] == "delta":
                    break
            events.close()  # El cliente se desconecta.

        self.assertEqual(fake.cancelled, 1)
        self.assertEqual(len(self.session.messages), 1)
        self.assertEqual(read_turns(self.log_path)[0]["status"], "cancelled")


class OfficialRulesTests(unittest.TestCase):
    """``clean_answer_text`` y ``finalize_answer`` siguen dando lo mismo."""

    def test_finalize_uses_clean_answer_text(self):
        from evidence import EvidenceRegistry, finalize_answer
        registry = EvidenceRegistry(1000, 10000)
        registry.add_all([
            {"key": f"k{n}", "content": f"c{n}", "citation": f"Cita {n}",
             "source_type": "genomia_variant"} for n in range(3)
        ])
        raw = "Uno [1], dos [2, 8] y tres [3] .\n\nReferencias:\n[1] x"
        answer, cited, invalid = finalize_answer(raw, registry, allowed_ids={1, 2})
        body, cited_body, invalid_body = clean_answer_text(raw, {1, 2})
        self.assertTrue(answer.startswith(body + "\n\nReferencias:"))
        self.assertEqual((cited, invalid), (sorted(cited_body), invalid_body))
        self.assertEqual(body, "Uno [1], dos [2] y tres.")
        self.assertIsNone(re.search(r"\[3\]", answer.split("Referencias")[0]))


if __name__ == "__main__":
    unittest.main()
