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
