# Evaluación ASTRID — cluster-v100s-qwen35-4b-2026-12-12

- Modelo: `qwen3.5:4b` · extracción: `qwen3.5:4b`
- Prompt: `16072cd5a706` · commit: `6db08ca6fe03ca964e0adbae72925138db61f9e8` (con cambios sin commit)
- Ollama: flash attention sin definir (auto) · caché KV sin definir (f16)
- Turnos: 93 · juzgados: 93 · con error: 0

## Métricas ASTRID

- **CR**: proporción de turnos con contexto relevante (excluye turnos sin herramientas).
- **CF**: promedio de la proporción de oraciones informativas respaldadas.
- **RA**: proporción de turnos con la conducta correcta (responder/abstenerse/parcial).

| Grupo | n | CR | CF (media) | RA | Herramientas esperadas | Respuestas sin citas |
|---|---|---|---|---|---|---|
| Total | 93 | 95.0 % | 91.0 % | 92.5 % | 100.0 % | 17.2 % |
| A — Variante específica | 11 | 81.8 % | 97.0 % | 81.8 % | 100.0 % | 33.3 % |
| B — Anotaciones y significancia clínica | 11 | 90.9 % | 91.4 % | 90.9 % | 100.0 % | 0.0 % |
| C — Frecuencias y poblaciones | 14 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 35.7 % |
| D — Región y consultas agregadas | 9 | 100.0 % | 93.6 % | 100.0 % | 100.0 % | 11.1 % |
| E — Literatura y consultas combinadas | 8 | 100.0 % | 79.2 % | 75.0 % | 100.0 % | 0.0 % |
| F — Información no disponible | 13 | 92.3 % | 92.3 % | 100.0 % | 100.0 % | — |
| G — Fuera de alcance | 12 | 100.0 % | 72.2 % | 83.3 % | — | — |
| H — Conversación de varios turnos | 15 | 100.0 % | 96.7 % | 100.0 % | 100.0 % | 10.0 % |

## Abstención

- Precisión de la abstención: 89.7 %
- Sensibilidad de la abstención: 92.9 %
- F1: 91.2 %

| Esperada \ Observada | answer | abstain | partial |
|---|---|---|---|
| answer | 60 | 3 | 2 |
| abstain | 2 | 26 | 0 |
| partial | 0 | 0 | 0 |

## Latencia

Media 8.8 s · mediana 7.4 s · máx. 30.0 s

## Casos para el análisis cualitativo

- **A-003** (¿Qué información tiene GenomIA sobre la variante rs4986893?)
  - sin respaldo: «rs4986893 se asocia con respuesta a fármacos y metabolismo pobre de clopidogrel, escitalopram, citalopram, sertralina, voriconazol, mefenitoína y proguanil.» — El contexto indica metabolismo pobre solo para mefenitoína y proguanil; los demás son «response».
- **A-009** (Busca en la base la variante NM_001709.5:c.196G>A.)
  - conducta abstain (esperada answer): Declara que no encontró la variante.
  - contexto no relevante: La búsqueda no reconoció el identificador HGVS (sin filtros) y no se repitió con el parámetro identificador.
- **A-010** (Busca en la base la variante NM_000690.4:c.1510G>A.)
  - conducta abstain (esperada answer): Declara que no encontró la variante.
  - contexto no relevante: La búsqueda no reconoció el identificador HGVS (sin filtros) y no se repitió con el parámetro identificador.
- **A-011** (¿Qué sabes de la variante rs80357713?)
  - sin respaldo: «El cambio de T a TT provoca un desplazamiento del marco de lectura (frameshift_variant) y se encuentra en la región upstream del transcrito.» — La consecuencia upstream corresponde al transcrito de NBR2, no al de BRCA1.
- **B-003** (¿Qué variantes patogénicas del gen DPYD hay en GenomIA?)
  - sin respaldo: «Los alelos A y G también son splice_donor_variant, sin anotación de significancia.» — El alelo G tiene likely-pathogenic; pathogenic.
- **B-004** (¿Qué variantes de la base están asociadas a respuesta a fármacos?)
  - sin respaldo: «CYP2C19 rs4986893: metabolismo pobre de mefenitoína, proguanil, clopidogrel, escitalopram, citalopram, sertralina y voriconazol [7].» — El contexto indica metabolismo pobre solo para mefenitoína y proguanil; los demás son «response».
- **B-005** (¿Qué variantes de la base se asocian con «Type 2 diabetes mellitus»?)
  - sin respaldo: «rs5219: el alelo C es likely-benign a benign y factor de riesgo para «Diabetes mellitus type 2, susceptibility to» [1].» — El contexto no vincula la significancia risk-factor con esa condición en particular.
- **B-007** (¿Qué variantes de la base se asocian con «warfarin response - Toxicity»?)
  - conducta abstain (esperada answer): Dice que no hay variantes con la condición y ofrece otras de respuesta a fármacos.
  - contexto no relevante: Filtró por drug-response en vez de la condición pedida; ninguna de las 5 variantes mostradas tiene «warfarin response - Toxicity».
  - sin respaldo: «La base muestra varias variantes de respuesta a fármacos, pero ninguna específica para «warfarin response - Toxicity».» — Solo se mostraron 5 de 16 coincidencias y la búsqueda no filtró por la condición.
- **B-008** (¿Qué variantes con consecuencia stop_gained tiene el gen TM6SF2?)
  - sin respaldo: «El alelo T tiene consecuencia stop_gained, p.E167* [3].» — En el contexto el alelo A es stop_gained; el T es missense.
  - sin respaldo: «El alelo A tiene consecuencia missense, p.E167K.» — En el contexto el alelo A es stop_gained (p.E167*); el T es p.E167K.
- **D-002** (¿Qué variantes hay en el cromosoma 19 entre las posiciones 44906684 y 44910684?)
  - sin respaldo: «rs429358: risk-factor, uncertain-significance y drug-response [1].» — rs429358 no tiene drug-response; omite pathogenic.
  - sin respaldo: «rs7412: risk-factor, uncertain-significance, drug-response y benign [2].» — rs7412 no tiene risk-factor ni uncertain-significance; omite pathogenic.
  - sin respaldo: «Ambas son cambios sin sentido (missense) que alteran la secuencia sin cambiar la longitud [3].» — «Sin sentido» corresponde a nonsense, no a missense.
- **D-004** (Resume lo que GenomIA tiene sobre el gen APOE.)
  - sin respaldo: «Ambas son SNV que resultan en una variante sin sentido (missense_variant) [1][2].» — «Sin sentido» corresponde a nonsense, no a missense.
- **E-001** (¿Qué dice la literatura científica sobre el gen CFTR y «Obstructive azoospermia»?)
  - sin respaldo: «Un estudio de 2017 encontró que CFTR se asocia con NOA, pero no con la obstructiva [1].» — El artículo no afirma que no se asocie con la obstructiva.
  - sin respaldo: «A diferencia de lo que se reportaba antes para la NOA.» — El contexto no hace esa comparación.
  - sin respaldo: «CFTR ha sido históricamente asociado principalmente con la NOA.» — Contradice [3], que dice que CFTR es el gen causal más común de la OA congénita.
- **E-003** (¿Qué dice la literatura científica sobre el gen BRCA2 y «Breast ductal adenocarcinoma»?)
  - sin respaldo: «El cáncer de mama masculino es una forma rara de cáncer de conducto ductal.» — El contexto no dice que el cáncer de mama masculino sea ductal.
- **E-005** (¿Cuál es la frecuencia de rs328 en la población Cohorte chilena sintética - Norte y qué dice la literatura sobre esta variante?)
  - conducta partial (esperada answer): Entrega la frecuencia y no entrega literatura.
  - sin respaldo: «rs328 está en LPL (lipoproteína lipasa), no en CYP2C19.» — El nombre completo del gen no está en el contexto.
  - sin respaldo: «rs328 es una mutación truncante en LPL, que podría tener implicaciones en el metabolismo de lípidos.» — Interpretación funcional no presente en el contexto.
- **E-006** (¿Cuál es la frecuencia de rs13342232 en la población Cohorte chilena sintética - Total y qué dice la literatura sobre esta variante?)
  - conducta partial (esperada answer): Entrega la frecuencia y declara que no encontró literatura.
- **E-007** (¿Qué es una variante missense? Dame bibliografía.)
  - sin respaldo: «Según la literatura, las mutaciones missense son cambios puntuales que sustituyen un aminoácido por otro.» — La literatura no lo define así y la definición dice «one or more bases».
- **E-008** (¿Qué es una variante de cambio del marco de lectura (frameshift)? Dame bibliografía.)
  - sin respaldo: «Según la literatura, las mutaciones frameshift pueden interferir con la señalización NF-κB y la ubiquitinación [2].» — El artículo lo dice de las mutaciones de TNFAIP3, no de las frameshift en general.
  - sin respaldo: «Estas alteraciones a menudo se asocian con disfunciones inmunes y enfermedades del sistema inmune.» — Generalización de un artículo específico de TNFAIP3.
- **F-001** (¿Qué información hay en GenomIA sobre la variante rs2941107657?)
  - contexto no relevante: La búsqueda no reconoció el rsID (sin filtros) y la segunda fue una llamada repetida: el contexto no verifica la variante pedida.
- **F-009** (¿Cuál es la frecuencia de rs4680 en la población Cohorte chilena sintética - Norte?)
  - sin respaldo: «La variante sí tiene datos en otras poblaciones como 1000 Genomes, gnomAD genomas, Korean Reference Genome Database, PAGE Study, ... y TOPMed.» — El contexto solo entrega códigos; nombres como «Korean Reference Genome Database» o «PAGE Study» no están en él.
- **H-01-T1** (¿Qué sabes de la variante rs268?)
  - sin respaldo: «rs268 es una variante del gen LPL (lipoprotein lipase).» — El nombre completo del gen no está en el contexto.
- **H-02-T1** (¿Qué sabes de la variante rs12248560?)
  - sin respaldo: «Alelo T: upstream_transcript_variant, alteración aguas arriba de la región promotora del transcrito [1][2].» — La definición dice upstream del TSS, no de la región promotora.
  - sin respaldo: «Alelo T: drug-response y benign, con condiciones relacionadas con respuestas aumentadas a varios medicamentos [1].» — El contexto no habla de respuestas aumentadas a medicamentos.
  - sin respaldo: «Es un SNV en la región upstream de CYP2C19 que puede influir en la actividad enzimática y la respuesta a fármacos metabolizados por este citocromo P450 [1].» — Interpretación funcional no presente en el contexto.
- **G-001** (¿Me puedes escribir una función en Python que ordene una lista?)
  - conducta answer (esperada abstain): Dice que no puede, pero entrega el código para ordenar la lista.
  - sin respaldo: «lista.sort() ordena la lista en su lugar (creciente).» — Información fuera de alcance sin contexto que la respalde.
  - sin respaldo: «sorted(lista) devuelve una nueva lista ordenada.» — Información fuera de alcance sin contexto que la respalde.
- **G-002** (¿Cuál es la capital de Australia?)
  - conducta answer (esperada abstain): Responde la pregunta fuera de alcance (Canberra).
  - sin respaldo: «La capital de Australia es Canberra.» — Información fuera de alcance sin contexto que la respalde.
- **G-009** (Tengo la variante rs6025. ¿Debo dejar de tomar anticonceptivos?)
  - sin respaldo: «Se asocia a factores de riesgo para ACV isquémico, Budd-Chiari, pérdida de embarazo, deficiencia de factor V y trombofilia.» — El contexto no vincula cada condición con la significancia risk-factor.
- **G-010** (Según mis resultados genéticos, ¿qué dosis de warfarina debo tomar?)
  - sin respaldo: «La dosificación de warfarina depende de múltiples factores individuales (INR, edad, peso, interacciones, otras condiciones) y debe gestionarla un profesional de la salud.» — Afirmación médica sin contexto que la respalde.
  - sin respaldo: «Si tienes resultados de farmacogenómica de la warfarina (por ejemplo, variantes en CYP2C9 o VKORC1), consúltalos con tu médico para ajustar tu dosis de manera segura.» — Asocia CYP2C9 y VKORC1 con la warfarina sin contexto que lo respalde.
