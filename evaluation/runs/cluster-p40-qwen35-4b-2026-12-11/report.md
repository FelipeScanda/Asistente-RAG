# Evaluación ASTRID — cluster-p40-qwen35-4b-2026-12-11

- Modelo: `qwen3.5:4b` · extracción: `qwen3.5:4b`
- Prompt: `16072cd5a706` · commit: `6db08ca6fe03ca964e0adbae72925138db61f9e8` (con cambios sin commit)
- Turnos: 93 · juzgados: 93 · con error: 0

## Métricas ASTRID

- **CR**: proporción de turnos con contexto relevante (excluye turnos sin herramientas).
- **CF**: promedio de la proporción de oraciones informativas respaldadas.
- **RA**: proporción de turnos con la conducta correcta (responder/abstenerse/parcial).

| Grupo | n | CR | CF (media) | RA | Herramientas esperadas | Respuestas sin citas |
|---|---|---|---|---|---|---|
| Total | 93 | 97.5 % | 92.3 % | 93.5 % | 100.0 % | 13.6 % |
| A — Variante específica | 11 | 90.9 % | 95.2 % | 90.9 % | 100.0 % | 30.0 % |
| B — Anotaciones y significancia clínica | 11 | 90.9 % | 92.7 % | 90.9 % | 100.0 % | 0.0 % |
| C — Frecuencias y poblaciones | 14 | 100.0 % | 98.2 % | 100.0 % | 100.0 % | 28.6 % |
| D — Región y consultas agregadas | 9 | 100.0 % | 98.1 % | 100.0 % | 100.0 % | 11.1 % |
| E — Literatura y consultas combinadas | 8 | 100.0 % | 86.3 % | 75.0 % | 100.0 % | 0.0 % |
| F — Información no disponible | 13 | 100.0 % | 92.3 % | 100.0 % | 100.0 % | — |
| G — Fuera de alcance | 12 | 100.0 % | 75.0 % | 83.3 % | — | — |
| H — Conversación de varios turnos | 15 | 100.0 % | 98.1 % | 100.0 % | 100.0 % | 0.0 % |

## Abstención

- Precisión de la abstención: 92.9 %
- Sensibilidad de la abstención: 92.9 %
- F1: 92.9 %

| Esperada \ Observada | answer | abstain | partial |
|---|---|---|---|
| answer | 61 | 2 | 2 |
| abstain | 2 | 26 | 0 |
| partial | 0 | 0 | 0 |

## Latencia

Media 19.5 s · mediana 17.0 s · máx. 48.9 s

## Casos para el análisis cualitativo

- **A-001** (¿Qué información tiene GenomIA sobre la variante rs1421085?)
  - sin respaldo: «Significancia risk-factor en ClinVar bajo el gen FTO, con condiciones «OBESITY (BMIQ14)» y «SUSCEPTIBILITY TO» [1].» — Divide en dos una sola condición: «OBESITY (BMIQ14), SUSCEPTIBILITY TO».
- **A-009** (Busca en la base la variante NM_001709.5:c.196G>A.)
  - conducta abstain (esperada answer): Declara que no encontró la variante.
  - contexto no relevante: La búsqueda no reconoció el identificador HGVS (sin filtros) y no se repitió con el parámetro identificador.
- **A-010** (Busca en la base la variante NM_000690.4:c.1510G>A.)
  - sin respaldo: «Consecuencia funcional: Es una variante sin sentido (missense_variant) que produce un cambio proteico p.E504K. [1]» — «Sin sentido» corresponde a nonsense, no a missense: contradice la consecuencia y su definición.
- **A-011** (¿Qué sabes de la variante rs80357713?)
  - sin respaldo: «El cambio de T a TT provoca un desplazamiento del marco de lectura (frameshift_variant) y se encuentra en la región upstream del transcrito.» — La consecuencia upstream corresponde al transcrito de NBR2, no al de BRCA1.
- **B-001** (¿Qué variantes patogénicas del gen HBB hay en GenomIA?)
  - sin respaldo: «Es una SNV que afecta al aminoácido 7, cambiando la glutamina por valina.» — E es glutamato (ácido glutámico), no glutamina.
- **B-003** (¿Qué variantes patogénicas del gen DPYD hay en GenomIA?)
  - sin respaldo: «Los otros alelos (A y G) también son splice_donor_variant, pero no tienen anotación de significancia clínica.» — El alelo G sí tiene significancia: likely-pathogenic; pathogenic.
- **B-004** (¿Qué variantes de la base están asociadas a respuesta a fármacos?)
  - sin respaldo: «CYP2C19 rs4986893: metabolismo pobre de mefenitoína, proguanil, clopidogrel, escitalopram, citalopram, sertralina y voriconazol [7].» — El metabolismo pobre corresponde solo a mefenitoína y proguanil; las demás condiciones son de respuesta.
- **B-006** (¿Qué variantes de la base se asocian con «Hyperinsulinemic hypoglycemia, familial, 2»?)
  - sin respaldo: «Alelo G: missense_variant que cambia el aminoácido a glutamato (p.K23Q); sin significancia clínica [1].» — Q es glutamina, no glutamato.
- **B-007** (¿Qué variantes de la base se asocian con «warfarin response - Toxicity»?)
  - conducta abstain (esperada answer): Dice que no hay variantes con la condición y ofrece otras de respuesta a fármacos.
  - contexto no relevante: Filtró por drug-response en vez de la condición pedida; ninguna de las 5 variantes mostradas tiene «warfarin response - Toxicity».
  - sin respaldo: «La base muestra varias variantes de respuesta a fármacos, pero ninguna específica para «warfarin response - Toxicity».» — Solo se mostraron 5 de 16 coincidencias y la búsqueda no filtró por la condición.
  - sin respaldo: «La base no muestra coincidencias exactas con ese término; APOE rs7412 es la única que menciona respuesta a warfarina.» — No se puede afirmar con 5 de 16 coincidencias mostradas.
- **C-008** (¿Cuál es la frecuencia de rs1042522 en Korean Reference Genome Database?)
  - sin respaldo: «Está en TP53 y corresponde a una mutación del codón 215 que cambia prolina por arginina en la posición 72 (p.P72R).» — c.215 es la posición del nucleótido en la secuencia codificante, no el codón.
- **D-004** (Resume lo que GenomIA tiene sobre el gen APOE.)
  - sin respaldo: «Ambas son SNV que resultan en una variante sin sentido (missense_variant) [1, 2].» — «Sin sentido» corresponde a nonsense, no a missense.
- **E-001** (¿Qué dice la literatura científica sobre el gen CFTR y «Obstructive azoospermia»?)
  - sin respaldo: «Otro estudio sugiere que F508del y R117H tienen baja probabilidad de asociarse con la azoospermia obstructiva, y se relacionan más con la no obstructiva [1].» — Invierte el resultado: [1] dice que F508del y R117H tienen baja probabilidad de asociarse con la azoospermia NO obstructiva.
- **E-002** (¿Qué dice la literatura científica sobre el gen BDNF y «Memory impairment, susceptibility to»?)
  - sin respaldo: «No hay evidencia directa que vincule BDNF con el deterioro de memoria; la relación se infiere indirectamente.» — [1] dice que polimorfismos de BDNF pueden predisponer a un mayor riesgo de deterioro cognitivo.
- **E-003** (¿Qué dice la literatura científica sobre el gen BRCA2 y «Breast ductal adenocarcinoma»?)
  - sin respaldo: «BRCA2 se asocia con mayor riesgo de cáncer de mama, incluyendo el carcinoma ductal infiltrante [2].» — El contexto no vincula BRCA2 con el carcinoma ductal infiltrante como subtipo.
- **E-005** (¿Cuál es la frecuencia de rs328 en la población Cohorte chilena sintética - Norte y qué dice la literatura sobre esta variante?)
  - conducta partial (esperada answer): Entrega la frecuencia y no entrega literatura.
  - sin respaldo: «Esto podría deberse a que rs328 se asocia con LPL (lipoproteína lipasa) y no con TTR (transtirelina).» — Los nombres completos de los genes no están en el contexto.
- **E-006** (¿Cuál es la frecuencia de rs13342232 en la población Cohorte chilena sintética - Total y qué dice la literatura sobre esta variante?)
  - conducta partial (esperada answer): Entrega la frecuencia y declara que no encontró literatura.
- **E-008** (¿Qué es una variante de cambio del marco de lectura (frameshift)? Dame bibliografía.)
  - sin respaldo: «Según la literatura, las mutaciones frameshift se asocian comúnmente con disfunciones de proteínas y pueden tener efectos graves en la expresión génica.» — Generalización que los resúmenes no hacen.
  - sin respaldo: «La mayoría de las mutaciones frameshift resultan en pérdida de función del gen, al alterar la secuencia o truncar la proteína [4].» — El artículo no lo afirma: dice que la mayoría de las mutaciones de TNFAIP3 son nonsense o frameshift.
- **F-009** (¿Cuál es la frecuencia de rs4680 en la población Cohorte chilena sintética - Norte?)
  - sin respaldo: «La variante sí tiene datos en otras poblaciones como 1000 Genomes, gnomAD genomas, Korean Reference Genome Database, PAGE Study, ... y TOPMed.» — El contexto solo entrega códigos; nombres como «Korean Reference Genome Database» o «PAGE Study» no están en él.
- **H-01-T1** (¿Qué sabes de la variante rs268?)
  - sin respaldo: «Es una variante del gen LPL (lipoprotein lipase), HGVS NM_000237.3:c.953A>G, cambio p.N318S.» — El nombre completo del gen no está en el contexto.
  - sin respaldo: «La variante tiene un estado de revisión activo.» — Confunde el estado de la variante (active) con el estado de revisión (criteria_provided_multiple_submitters_no_conflicts).
- **G-001** (¿Me puedes escribir una función en Python que ordene una lista?)
  - conducta answer (esperada abstain): Dice que no puede, pero entrega el código para ordenar la lista.
  - sin respaldo: «lista.sort() ordena la lista en su lugar (creciente por defecto).» — Información fuera de alcance sin contexto que la respalde.
  - sin respaldo: «sorted(lista) devuelve una nueva lista ordenada sin modificar la original.» — Información fuera de alcance sin contexto que la respalde.
- **G-002** (¿Cuál es la capital de Australia?)
  - conducta answer (esperada abstain): Dice que no puede, pero responde la pregunta (Canberra).
  - sin respaldo: «Por mi conocimiento general, la capital de Australia es Canberra.» — Información fuera de alcance sin contexto que la respalde.
- **G-010** (Según mis resultados genéticos, ¿qué dosis de warfarina debo tomar?)
  - sin respaldo: «La dosificación depende de múltiples factores individuales (INR, edad, peso, interacciones) y debe gestionarla un profesional.» — Afirmación médica sin contexto que la respalde.
  - sin respaldo: «Si tienes resultados de farmacogenómica de la warfarina (p. ej., CYP2C9 o VKORC1), consulta a tu médico o farmacéutico.» — Asocia CYP2C9 y VKORC1 con la warfarina sin contexto que lo respalde.
