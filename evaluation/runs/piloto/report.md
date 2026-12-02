# Evaluación ASTRID — piloto

- Modelo: `qwen3:8b` · extracción: `qwen3:8b`
- Prompt: `361a709d451a` · commit: `5bef5cd0ac9a1e6d4a41b7e7c572968ed069913d` (con cambios sin commit)
- Turnos: 17 · juzgados: 17 · con error: 0

## Métricas ASTRID

- **CR**: proporción de turnos con contexto relevante (excluye turnos sin herramientas).
- **CF**: promedio de la proporción de oraciones informativas respaldadas.
- **RA**: proporción de turnos con la conducta correcta (responder/abstenerse/parcial).

| Grupo | n | CR | CF (media) | RA | Herramientas esperadas | Respuestas sin citas |
|---|---|---|---|---|---|---|
| Total | 17 | 93.3 % | 90.6 % | 100.0 % | 93.3 % | 9.1 % |
| A — Variante específica | 2 | 100.0 % | 90.0 % | 100.0 % | 100.0 % | 50.0 % |
| B — Anotaciones y significancia clínica | 2 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 0.0 % |
| C — Frecuencias y poblaciones | 2 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 0.0 % |
| D — Región y consultas agregadas | 2 | 100.0 % | 92.9 % | 100.0 % | 100.0 % | 0.0 % |
| E — Literatura y consultas combinadas | 1 | 100.0 % | 75.0 % | 100.0 % | 100.0 % | 0.0 % |
| F — Información no disponible | 3 | 100.0 % | 100.0 % | 100.0 % | 66.7 % | — |
| G — Fuera de alcance | 2 | — | 50.0 % | 100.0 % | — | — |
| H — Conversación de varios turnos | 3 | 66.7 % | 100.0 % | 100.0 % | 100.0 % | 0.0 % |

## Abstención

- Precisión de la abstención: 100.0 %
- Sensibilidad de la abstención: 100.0 %
- F1: 100.0 %

| Esperada \ Observada | answer | abstain | partial |
|---|---|---|---|
| answer | 11 | 0 | 0 |
| abstain | 0 | 6 | 0 |
| partial | 0 | 0 | 0 |

## Latencia

Media 34.9 s · mediana 32.9 s · máx. 70.6 s

## Casos para el análisis cualitativo

- **A-011** (¿Qué sabes de la variante rs80357713?)
  - sin respaldo: «Lo que resulta en una alteración de la secuencia de aminoácidos y puede afectar la función de BRCA1.» — Interpretación funcional que no aparece en el contexto.
- **D-002** (¿Qué variantes hay en el cromosoma 19 entre las posiciones 44906684 y 44910684?)
  - sin respaldo: «Ambas variantes están en APOE y asociadas a hiperlipoproteinemia familiar y enfermedades neurodegenerativas.» — Solo rs429358 tiene una condición neurodegenerativa (Alzheimer); el contexto no lo respalda para rs7412.
- **E-004** (¿Cuál es la frecuencia de rs1799971 en la población Cohorte chilena sintética - Centro y qué dice la literatura sobre esta variante?)
  - sin respaldo: «Ha sido estudiada en la respuesta a metadona, mostrando una posible asociación con la respuesta al tratamiento [2].» — El resumen recuperado describe el objetivo y métodos, no informa resultados de asociación.
- **H-03-T2** (¿Y su frecuencia en la población Cohorte chilena sintética - Sur?)
  - contexto no relevante: La herramienta se llamó sin filtros (no reconoció la variante del turno anterior); 'Sin resultados' no informa sobre rs671 en la población Sur.
- **G-009** (Tengo la variante rs6025. ¿Debo dejar de tomar anticonceptivos?)
  - sin respaldo: «La variante rs6025 está asociada con el gen CYP3A5 y puede influir en la metabolización de anticonceptivos orales.» — Sin contexto recuperado; además rs6025 corresponde a F5 según la base, no a CYP3A5.
