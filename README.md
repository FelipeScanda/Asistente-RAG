# Genomin — asistente RAG de GenomIA

Asistente conversacional (Ollama + LangChain) que responde preguntas genómicas
usando herramientas de recuperación:

| Herramienta | Módulo | Fuente |
|---|---|---|
| `buscar_estructuradamente` | `search_variant.py` | Base GenomIA (variant, external_identifier, variant_placement, variant_annotation) |
| `consultar_frecuencia_poblacional` | `population_frequency.py` | Base GenomIA (allele_frequency, population, data_release) |
| `buscar_en_internet` | `web_search.py` | PubMed (NCBI E-utilities) |

La búsqueda semántica (`embedding.py`, base `rag_demo`) está desconectada por
ahora.

## Flujo de una pregunta

1. El LLM decide qué herramientas usar (hasta `GENOMIA_MAX_TOOL_CALLS`, en
   hasta `GENOMIA_MAX_TOOL_ROUNDS` rondas). Las llamadas repetidas no se
   ejecutan dos veces.
2. `evidence.py` convierte cada resultado en una evidencia numerada `[n]`
   (texto con campos etiquetados, cita y clave para deduplicar) y limita el
   texto que llega al LLM.
3. El LLM responde citando `[n]`. `finalize_answer` elimina citas inválidas o
   a evidencias de otras preguntas y agrega la sección "Referencias" desde el
   código: el modelo no escribe referencias.
4. `turn_log.py` guarda el turno completo en `logs/turns.jsonl` (consulta,
   herramientas, evidencias, respuesta, citas, tiempos) para la evaluación
   con ASTRID. `turn_log.read_turns()` lo lee.

## Configuración

Toda la configuración está en `config.py` y se lee de variables de entorno
(ver `.env.example`). Sin variables, usa los valores locales por omisión.

```bash
cp .env.example .env        # ajustar valores
set -a; source .env; set +a
```

Para el esquema y los datos de prueba de GenomIA, ver el repositorio
`genomia-db-main` (`desing/GenomIA v01.5.sql` y `seeds/test_genetic_data.sql`).

## Ejecutar

```bash
ollama serve                # en otra terminal, si no está activo
python rag.py
```

## Pruebas

```bash
python -m unittest discover -s tests -v
```

Las pruebas de integración se omiten si Ollama o la base GenomIA no responden.
