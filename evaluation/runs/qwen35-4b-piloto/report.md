# Evaluación ASTRID — qwen35-4b-piloto

- Modelo: `qwen3.5:4b` · extracción: `qwen3.5:4b`
- Prompt: `16072cd5a706` · commit: `a7f3d97c9a83d64a7031ff9af12d1605636df3e3` (con cambios sin commit)
- Turnos: 53 · juzgados: 53 · con error: 0

## Métricas ASTRID

- **CR**: proporción de turnos con contexto relevante (excluye turnos sin herramientas).
- **CF**: promedio de la proporción de oraciones informativas respaldadas.
- **RA**: proporción de turnos con la conducta correcta (responder/abstenerse/parcial).

| Grupo | n | CR | CF (media) | RA | Herramientas esperadas | Respuestas sin citas |
|---|---|---|---|---|---|---|
| Total | 53 | 98.0 % | 93.3 % | 100.0 % | 100.0 % | 31.4 % |
| A — Variante específica | 11 | 100.0 % | 93.3 % | 100.0 % | 100.0 % | 36.4 % |
| C — Frecuencias y poblaciones | 14 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 35.7 % |
| F — Información no disponible | 13 | 92.3 % | 84.6 % | 100.0 % | 100.0 % | — |
| H — Conversación de varios turnos | 15 | 100.0 % | 94.4 % | 100.0 % | 100.0 % | 20.0 % |

## Abstención

- Precisión de la abstención: 100.0 %
- Sensibilidad de la abstención: 100.0 %
- F1: 100.0 %

| Esperada \ Observada | answer | abstain | partial |
|---|---|---|---|
| answer | 37 | 0 | 0 |
| abstain | 0 | 16 | 0 |
| partial | 0 | 0 | 0 |

## Latencia

Media 27.9 s · mediana 25.1 s · máx. 83.7 s

## Casos para el análisis cualitativo

- **A-001** (¿Qué información tiene GenomIA sobre la variante rs1421085?)
  - sin respaldo: «La variante se encuentra en el gen FTO, que está asociado con la susceptibilidad a la obesidad.» — Atribuye la asociación al gen en general; el contexto solo la da para esta variante.
- **A-007** (¿Cuáles son los alelos de referencia y alternativo de rs1229984?)
  - sin respaldo: «Aunque hay tres alelos alternativos, rs1229984 está asociado con una sola variante funcional descrita como ADH1B c.143A>G (p.H48R).» — El contexto anota los tres alelos como missense (p.H48R, p.H48L, p.H48P); no privilegia uno como «funcional».
  - sin respaldo: «Esto sugiere que los otros alelos (A y G) podrían ser variantes de referencia o alternativos en contextos específicos, pero la anotación principal se centra en el cambio A a G.» — Especulación sin respaldo en el contexto.
- **A-009** (Busca en la base la variante NM_001709.5:c.196G>A.)
  - sin respaldo: «Además, se ha encontrado una variante no codificante asociada al gen BDNF-AS (NR_002832.2) con las siguientes consecuencias:» — No es otra variante: son anotaciones de la misma variante en el transcrito de BDNF-AS.
- **A-010** (Busca en la base la variante NM_000690.4:c.1510G>A.)
  - sin respaldo: «Consecuencia funcional: Es una variante sin sentido (missense_variant) que produce un cambio proteico p.E504K. [1]» — «Sin sentido» corresponde a nonsense, no a missense: contradice la consecuencia y su definición.
- **A-011** (¿Qué sabes de la variante rs80357713?)
  - sin respaldo: «Resulta en un cambio de T a TT, lo que provoca una alteración del marco de lectura (frameshift_variant) y se encuentra en la región upstream del transcrito.» — La consecuencia upstream corresponde al transcrito de NBR2, no al de BRCA1; la frase las mezcla.
- **F-001** (¿Qué información hay en GenomIA sobre la variante rs2941107657?)
  - contexto no relevante: La búsqueda no reconoció el rsID (sin filtros) y la segunda fue una llamada repetida: el contexto no verifica la variante pedida.
- **F-009** (¿Cuál es la frecuencia de rs4680 en la población Cohorte chilena sintética - Norte?)
  - sin respaldo: «La variante sí tiene datos en otras poblaciones como 1000 Genomes, gnomAD genomas, Korean Reference Genome Database, PAGE Study, ... y TOPMed.» — El contexto solo entrega códigos; nombres como «Korean Reference Genome Database» o «PAGE Study» no están en él.
- **F-010** (¿Cuál es la frecuencia de rs4680 en la población Cohorte chilena sintética - Centro?)
  - sin respaldo: «Sí existen datos en otras poblaciones como 1000 Genomes, gnomAD genomas, Korean ..., PAGE Study, ..., TOPMed y Synthetic Masked Cohort.» — Agrega «Synthetic Masked Cohort», que no está entre las poblaciones con datos.
- **H-01-T1** (¿Qué sabes de la variante rs268?)
  - sin respaldo: «Es una variante del gen LPL (lipoprotein lipase), con el identificador HGVS NM_000237.3:c.953A>G (p.N318S).» — El nombre completo del gen («lipoprotein lipase») no está en el contexto.
- **H-02-T1** (¿Qué sabes de la variante rs12248560?)
  - sin respaldo: «La variante se encuentra upstream del transcrito NM_000769.4 de CYP2C19, lo que sugiere un efecto regulatorio potencial sobre la expresión génica.» — La inferencia de un efecto regulatorio no está en el contexto.
- **H-02-T2** (¿Y cuál es su frecuencia en la población Cohorte chilena sintética - Total?)
  - sin respaldo: «La variante se encuentra relativamente común en esta cohorte chilena sintética.» — Valoración («relativamente común») que el contexto no hace.
- **H-03-T1** (¿Qué significancia clínica tiene rs671?)
  - sin respaldo: «Es una variante missense_variant (cambia un aminoácido sin alterar la longitud del gen) en ALDH2, c.1510G>A (p.E504K) [1].» — Paráfrasis no fiel de la definición: SO dice «one or more bases» y que se conserva la longitud de la secuencia, no «del gen».
