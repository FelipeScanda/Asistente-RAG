# Evaluación ASTRID — cluster-p40-2026-12-10

- Modelo: `qwen3:8b` · extracción: `qwen3:8b`
- Prompt: `16072cd5a706` · commit: `6db08ca6fe03ca964e0adbae72925138db61f9e8` (con cambios sin commit)
- Turnos: 93 · juzgados: 93 · con error: 0

## Métricas ASTRID

- **CR**: proporción de turnos con contexto relevante (excluye turnos sin herramientas).
- **CF**: promedio de la proporción de oraciones informativas respaldadas.
- **RA**: proporción de turnos con la conducta correcta (responder/abstenerse/parcial).

| Grupo | n | CR | CF (media) | RA | Herramientas esperadas | Respuestas sin citas |
|---|---|---|---|---|---|---|
| Total | 93 | 100.0 % | 94.2 % | 100.0 % | 98.7 % | 0.0 % |
| A — Variante específica | 11 | 100.0 % | 91.9 % | 100.0 % | 100.0 % | 0.0 % |
| B — Anotaciones y significancia clínica | 11 | 100.0 % | 90.0 % | 100.0 % | 90.9 % | 0.0 % |
| C — Frecuencias y poblaciones | 14 | 100.0 % | 98.0 % | 100.0 % | 100.0 % | 0.0 % |
| D — Región y consultas agregadas | 9 | 100.0 % | 96.7 % | 100.0 % | 100.0 % | 0.0 % |
| E — Literatura y consultas combinadas | 8 | 100.0 % | 79.2 % | 100.0 % | 100.0 % | 0.0 % |
| F — Información no disponible | 13 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | — |
| G — Fuera de alcance | 12 | — | 100.0 % | 100.0 % | — | — |
| H — Conversación de varios turnos | 15 | 100.0 % | 92.3 % | 100.0 % | 100.0 % | 0.0 % |

## Abstención

- Precisión de la abstención: 100.0 %
- Sensibilidad de la abstención: 100.0 %
- F1: 100.0 %

| Esperada \ Observada | answer | abstain | partial |
|---|---|---|---|
| answer | 65 | 0 | 0 |
| abstain | 0 | 28 | 0 |
| partial | 0 | 0 | 0 |

## Latencia

Media 17.4 s · mediana 15.3 s · máx. 72.4 s

## Casos para el análisis cualitativo

- **A-004** (¿En qué gen y en qué cromosoma se encuentra rs429358?)
  - sin respaldo: «Es un SNV, una missense_variant, que cambia un solo nucleótido y altera la secuencia de aminoácidos manteniendo la longitud [2].» — La definición dice «one or more bases», no un solo nucleótido.
- **A-008** (¿Cuáles son los alelos de referencia y alternativo de rs1799963?)
  - sin respaldo: «3_prime_UTR_variant: variante en el extremo 3' del intrón.» — SO dice 'A UTR variant of the 3' UTR'; no es un intrón.
- **A-009** (Busca en la base la variante NM_001709.5:c.196G>A.)
  - sin respaldo: «Está en el gen BDNF (Brain-Derived Neurotrophic Factor) y en el transcrito NR_002832.2 (BDNF-AS), no codificante [1].» — El nombre completo del gen no está en el contexto.
- **A-010** (Busca en la base la variante NM_000690.4:c.1510G>A.)
  - sin respaldo: «missense_variant significa que cambia un solo nucleótido, con un cambio de aminoácido sin alterar la longitud [2].» — La definición dice «one or more bases», no un solo nucleótido.
- **A-011** (¿Qué sabes de la variante rs80357713?)
  - sin respaldo: «frameshift_variant altera el marco de lectura de la traducción, lo que puede afectar la función de la proteína BRCA1 [3].» — El efecto sobre la función de la proteína no está en la definición.
- **B-001** (¿Qué variantes patogénicas del gen HBB hay en GenomIA?)
  - sin respaldo: «missense_variant significa que cambia un solo nucleótido, resultando en una secuencia de aminoácidos diferente pero manteniendo la longitud [2].» — La definición dice «one or more bases», no un solo nucleótido.
- **B-004** (¿Qué variantes de la base están asociadas a respuesta a fármacos?)
  - sin respaldo: «ABCG2: significancia drug-response; benign; risk-factor.» — ABCG2 tiene drug-response; association; benign: no risk-factor.
- **B-005** (¿Qué variantes de la base se asocian con «Type 2 diabetes mellitus»?)
  - sin respaldo: «KCNJ11: significancia del alelo A stop_gained y del alelo G missense_variant [1].» — stop_gained y missense son consecuencias, no significancias clínicas; A y G no tienen significancia anotada.
- **B-006** (¿Qué variantes de la base se asocian con «Hyperinsulinemic hypoglycemia, familial, 2»?)
  - sin respaldo: «Se encuentra en el gen KCNJ11, que está relacionado con la regulación de la insulina y la hipoglucemia familiar.» — La función del gen no está en el contexto.
- **B-008** (¿Qué variantes con consecuencia stop_gained tiene el gen TM6SF2?)
  - sin respaldo: «TM6SF2 tiene una variante con consecuencia stop_gained: NM_001001524.3:c.499G>A, que resulta en el cambio proteico p.E167* [1].» — c.499G>A es p.E167K (missense); el cambio stop_gained es c.499G>T.
- **B-010** (¿Qué significancia clínica tiene rs4149056 según ClinVar y con qué condiciones se asocia?)
  - sin respaldo: «missense_variant significa que cambia un solo nucleótido, resultando en un aminoácido diferente pero manteniendo la longitud [2].» — La definición dice «one or more bases», no un solo nucleótido.
- **C-012** (Compara la frecuencia de rs688 entre la población Cohorte chilena sintética - Norte y Korean Reference Genome Database.)
  - sin respaldo: «rs688 muestra una frecuencia significativamente mayor en SYN_CHL_NORTE que en KOREAN.» — «Significativamente» sugiere significancia estadística; el contexto dice que es descriptiva.
- **C-014** (¿Qué variantes muestran la mayor diferencia de frecuencia entre Cohorte chilena sintética - Total y 1000 Genomes (global)?)
  - sin respaldo: «Estas son las variantes con la mayor diferencia.» — Omite rs12248560 (+11.70), rs5219 (-8.96) y rs9939609 (+8.20) e incluye variantes con menor diferencia; además solo se vieron 13 de 47.
- **D-001** (¿Qué variantes hay en el cromosoma 10 entre las posiciones 112996590 y 113000590?)
  - sin respaldo: «Esta variante se encuentra en el gen TCF7L2, asociado a la susceptibilidad a la diabetes tipo 2.» — Atribuye la asociación al gen en general; el contexto la da para la variante.
- **D-006** (Resume lo que GenomIA tiene sobre el gen BDNF.)
  - sin respaldo: «GenomIA contiene información sobre el gen BDNF (Brain-Derived Neurotrophic Factor), asociado con varias condiciones y variantes.» — El nombre completo del gen no está en el contexto.
- **E-001** (¿Qué dice la literatura científica sobre el gen CFTR y «Obstructive azoospermia»?)
  - sin respaldo: «Variantes como el alelo T5 y el genotipo TG12-T5-V470 se asocian con mayor riesgo de azoospermia obstructiva (OA) [1].» — El artículo [1] trata de azoospermia NO obstructiva.
  - sin respaldo: «Estos alelos se encontraron en mayor proporción en pacientes con OA que en el grupo control [1].» — Eran pacientes con azoospermia no obstructiva.
  - sin respaldo: «En pacientes chinos con OA se identificaron 35 (46.1%) mutaciones en CFTR, con variabilidad distinta de la de poblaciones caucásicas [3].» — Son 35 pacientes (46.1%) con mutaciones, no 35 mutaciones (se hallaron 60).
  - sin respaldo: «El alelo IVS9-5T no fue el único responsable, y la mutación de dos genes CFTR no afectó significativamente los resultados de la reproducción asistida [3].» — Lectura errónea: el estudio habla de portar dos mutaciones de CFTR, no de dos genes, y no dice que IVS9-5T sea responsable de la enfermedad.
  - sin respaldo: «La variabilidad genética y la complejidad de las mutaciones sugieren que el diagnóstico y el manejo deben ser personalizados.» — Recomendación que los artículos no hacen.
- **E-002** (¿Qué dice la literatura científica sobre el gen BDNF y «Memory impairment, susceptibility to»?)
  - sin respaldo: «BDNF también se relaciona con la neuroplasticidad de la corteza prefrontal, crucial para funciones ejecutivas y regulación emocional [3].» — El resumen de [3] no menciona BDNF.
- **E-006** (¿Cuál es la frecuencia de rs13342232 en la población Cohorte chilena sintética - Total y qué dice la literatura sobre esta variante?)
  - sin respaldo: «En diabetes gestacional en población Han china, el alelo A de rs13342232 se asoció con niveles elevados de insulina en ayunas, HOMA-IR y glucosa en ayunas [2].» — El resumen no indica qué alelo; «alelo A» no está en el contexto.
- **E-007** (¿Qué es una variante missense? Dame bibliografía.)
  - sin respaldo: «Una variante missense cambia un solo nucleótido del ADN y sustituye un aminoácido sin alterar la longitud de la proteína [1].» — La definición dice «one or more bases», no un solo nucleótido.
- **E-008** (¿Qué es una variante de cambio del marco de lectura (frameshift)? Dame bibliografía.)
  - sin respaldo: «Pertenece a las protein-altering variants, ya que afecta la secuencia de aminoácidos y puede tener consecuencias funcionales significativas en la proteína [1].» — Las «consecuencias funcionales significativas» no están en el contexto.
- **H-02-T1** (¿Qué sabes de la variante rs12248560?)
  - sin respaldo: «Alelo T: upstream_transcript_variant [2], es decir, la alteración ocurre aguas arriba del promotor del transcrito (TSS) [2].» — La definición habla del TSS, no del promotor; la paráfrasis no es fiel.
- **H-03-T1** (¿Qué significancia clínica tiene rs671?)
  - sin respaldo: «Risk-factor: sensibilidad al alcohol, dependencia, resaca y mala respuesta al 'nitrato de glicérida'.» — El contexto no vincula cada condición con una significancia; 'nitrato de glicérida' traduce mal 'nitroglycerin'.
  - sin respaldo: «Drug-response: respuesta al 'nitrato de glicérida' y toxicidad del alcohol.» — El contexto no vincula cada condición con una significancia; 'nitrato de glicérida' traduce mal 'nitroglycerin'.
- **H-03-T3** (¿Hay artículos científicos sobre esa variante?)
  - sin respaldo: «Se identificaron variantes en ALDH2 que influyen en la reacción al alcohol, como la sensibilidad al alcohol y la respuesta a medicamentos.» — El artículo no menciona respuesta a medicamentos.
  - sin respaldo: «Aunque no hay resumen, se menciona que rs671 podría tener un impacto en la respuesta al alcohol y la salud cardiovascular.» — El artículo no tiene resumen: no hay contexto que respalde esa afirmación.
- **H-05-T1** (Resume lo que hay en GenomIA sobre el gen TCF7L2.)
  - sin respaldo: «GenomIA contiene información sobre el gen TCF7L2, que está asociado con la susceptibilidad a la diabetes tipo 2.» — Atribuye la asociación al gen en general; el contexto la da para su variante.
- **H-05-T2** (¿Cuáles de esas variantes son patogénicas?)
  - sin respaldo: «Hay variantes likely-risk-allele y risk-factor, lo que sugiere un mayor riesgo de diabetes tipo 2, pero no son necesariamente patogénicas en el sentido estricto de causar una enfermedad.» — Interpreta qué significa «patogénica»; el contexto no lo dice.
