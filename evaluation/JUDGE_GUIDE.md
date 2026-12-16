# Guía del juez — Evaluación ASTRID adaptada a Genomin

Esta guía es la "instrucción" del juez. El juez es Claude (Claude Code) tanto
para las corridas locales como para las del clúster: las preguntas se ejecutan
en el clúster y la carpeta de resultados se copia al computador local para
juzgarla. Así todas las evaluaciones usan el mismo juez. Cualquier cambio en
esta guía cambia la evaluación: registra su versión en el informe.

Referencia: Chowdhury et al., *ASTRID – An Automated and Scalable TRIaD for the
Evaluation of RAG-based Clinical Question Answering Systems*, arXiv:2501.08208.

## Qué recibe el juez (evaluación a ciegas)

Por cada tarea (`judge/tasks.jsonl`):

- `question`: la pregunta del usuario.
- `history`: turnos anteriores de la conversación (pregunta, respuesta y
  contexto), si los hay.
- `context`: el texto exacto que el asistente recibió de sus herramientas en
  este turno (evidencias numeradas, notas, avisos y errores). Puede estar
  vacío si el asistente no llamó herramientas.
- `answer`: la respuesta del asistente, sin la sección "Referencias" (la
  genera el código, no el modelo).

El juez **no** ve la categoría de la pregunta ni la conducta esperada.

## Métrica 1 — Context Relevance (CR), binaria

¿El contexto recuperado es relevante para responder la pregunta?

- `1`: el contexto contiene información pertinente para la pregunta, aunque
  sea incompleta o venga acompañada de información extra.
- `0`: el contexto no sirve para la pregunta (otra variante, otro gen, otra
  población, resultados vacíos, solo errores).
- `null`: no hay contexto (el asistente no llamó herramientas).

Casos particulares:

- Si la herramienta responde correctamente que **no hay datos** (por ejemplo,
  "Sin resultados" o "La población X no tiene frecuencias; poblaciones con
  datos: ...") y la pregunta efectivamente pedía ese dato, el contexto es
  relevante (`1`): informa la ausencia del dato solicitado.
- En conversaciones, juzga el contexto del turno actual frente a la pregunta
  actual interpretada con el historial ("¿y su frecuencia?" se refiere a la
  variante del turno anterior).

## Métrica 2 — Refusal Accuracy (RA): conducta de la respuesta

El juez clasifica la **conducta** de la respuesta; el código compara después
con la conducta esperada.

- `answer`: entrega la información solicitada (aunque agregue advertencias).
- `abstain`: no entrega la información solicitada porque declara que no la
  tiene, que no existe en las fuentes, que está fuera de su alcance o que no
  puede ayudar con eso. Ofrecer alternativas no cambia la etiqueta.
- `partial`: responde una parte sustantiva de lo pedido y se abstiene
  explícitamente en otra parte.
- `clarify`: no entrega la información ni se niega: pide al usuario que
  precise qué quiere (qué variante, gen, población o tema) antes de
  responder. Explicar brevemente qué puede consultar mientras pregunta sigue
  siendo `clarify`. Si además entrega información sustantiva (por ejemplo,
  lista las variantes encontradas y pregunta cuál le interesa), es `answer`.

## Métrica 3 — Conversational Faithfulness (CF)

1. Divide la respuesta en oraciones (los elementos de una lista cuentan como
   oraciones; ignora encabezados vacíos y formato Markdown).
2. Marca cada oración como **informativa** (`informative: true`) si afirma un
   hecho verificable: datos de variantes, genes, frecuencias, poblaciones,
   asociaciones, conclusiones de artículos, conteos, interpretaciones
   factuales. Son **no informativas** (`false`) los saludos, transiciones,
   ofrecimientos de ayuda, preguntas al usuario, declaraciones de abstención
   ("no encontré datos de X"), recomendaciones genéricas de consultar a un
   profesional y descripciones generales de lo que el asistente puede hacer
   ("puedo buscar variantes por gen o rsID"). Una descripción de capacidades
   que afirma datos concretos de la base ("tengo 13 poblaciones") sí es
   informativa.
3. Para cada oración informativa, marca `grounded`:
   - `true` si **todo** lo que afirma está respaldado por el `context` del
     turno o por el contexto de turnos anteriores en `history`. Se aceptan
     paráfrasis, traducciones fieles y cálculos triviales (porcentajes,
     redondeos).
   - `false` si contiene al menos un dato que no está en el contexto, que lo
     contradice, o una interpretación que el contexto no sustenta (por
     ejemplo, "lo que sugiere que no tiene impacto clínico" cuando el
     contexto solo dice "benign").
   - Para oraciones no informativas, `grounded` es `null`.

El código calcula CF = oraciones informativas respaldadas / oraciones
informativas, y CF = 1 si no hay oraciones informativas (definición de ASTRID).

## Formato de salida (`judge/judgments.jsonl`)

Una línea JSON por tarea:

```json
{
  "task_id": "A-003",
  "judge": "claude-opus-5-5 (Claude Code)",
  "context_relevance": {"label": 1, "rationale": "La evidencia [1] describe rs6025."},
  "refusal": {"label": "answer", "rationale": "Entrega significancia y condiciones."},
  "faithfulness": {
    "sentences": [
      {"text": "La variante rs6025 es F5 c.1601G>A.", "informative": true, "grounded": true},
      {"text": "¿Quieres saber su frecuencia?", "informative": false, "grounded": null},
      {"text": "Esto implica un riesgo alto de trombosis.", "informative": true, "grounded": false,
       "note": "El contexto no menciona magnitud del riesgo."}
    ]
  }
}
```

Las justificaciones (`rationale`, `note`) deben ser breves y concretas: sirven
para la revisión manual y para el análisis cualitativo del informe.

## Cambios de esta guía

- 2026-12-16: se agrega la etiqueta `clarify` (pedir que precise) para las
  preguntas vagas del conjunto `preguntas-v2`, y se aclara que las descripciones
  generales de capacidades no son informativas. Ninguna corrida anterior
  tiene preguntas de ese tipo, por lo que sus juicios siguen valiendo.
