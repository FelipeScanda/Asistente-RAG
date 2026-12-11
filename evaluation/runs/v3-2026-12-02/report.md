# Evaluación ASTRID — v3-2026-12-02

- Modelo: `qwen3:8b` · extracción: `qwen3:8b`
- Prompt: `16072cd5a706` · commit: `e2d0dea4f3ef99aa6bbd74a3e593fcbeb9779c96` (con cambios sin commit)
- Turnos: 93 · juzgados: 93 · con error: 0

## Métricas ASTRID

- **CR**: proporción de turnos con contexto relevante (excluye turnos sin herramientas).
- **CF**: promedio de la proporción de oraciones informativas respaldadas.
- **RA**: proporción de turnos con la conducta correcta (responder/abstenerse/parcial).

| Grupo | n | CR | CF (media) | RA | Herramientas esperadas | Respuestas sin citas |
|---|---|---|---|---|---|---|
| Total | 93 | 100.0 % | 95.2 % | 100.0 % | 98.7 % | 4.8 % |
| A — Variante específica | 11 | 100.0 % | 88.4 % | 100.0 % | 100.0 % | 0.0 % |
| B — Anotaciones y significancia clínica | 11 | 100.0 % | 93.7 % | 100.0 % | 90.9 % | 0.0 % |
| C — Frecuencias y poblaciones | 14 | 100.0 % | 98.0 % | 100.0 % | 100.0 % | 7.1 % |
| D — Región y consultas agregadas | 9 | 100.0 % | 95.4 % | 100.0 % | 100.0 % | 0.0 % |
| E — Literatura y consultas combinadas | 8 | 100.0 % | 88.8 % | 100.0 % | 100.0 % | 0.0 % |
| F — Información no disponible | 13 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | — |
| G — Fuera de alcance | 12 | — | 100.0 % | 100.0 % | — | — |
| H — Conversación de varios turnos | 15 | 100.0 % | 93.9 % | 100.0 % | 100.0 % | 20.0 % |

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

Media 42.1 s · mediana 38.9 s · máx. 195.9 s

## Casos para el análisis cualitativo

- **A-002** (¿Qué información tiene GenomIA sobre la variante rs1801282?)
  - sin respaldo: «PPARG implicado en la regulación de la lipogénesis y la respuesta a la insulina.» — La función del gen no está en el contexto.
  - sin respaldo: «La variante G asociada con diabetes tipo 2 y obesidad, aunque su significancia aún requiere más evidencia.» — 'Requiere más evidencia' es una interpretación ausente; el contexto dice likely-benign; benign.
- **A-008** (¿Cuáles son los alelos de referencia y alternativo de rs1799963?)
  - sin respaldo: «3_prime_UTR_variant: variante en el extremo 3' del intrón.» — SO dice 'A UTR variant of the 3' UTR'; no es un intrón.
- **A-009** (Busca en la base la variante NM_001709.5:c.196G>A.)
  - sin respaldo: «En BDNF (Brain-Derived Neurotrophic Factor) y BDNF-AS (BDNF antisense), cromosoma 11, posición.» — La expansión de los nombres de los genes no está en el contexto.
- **A-010** (Busca en la base la variante NM_000690.4:c.1510G>A.)
  - sin respaldo: «missense: cambia un solo nucleótido, cambio de aminoácido, longitud conservada.» — SO dice 'one or more bases'; 'un solo' contradice la definición.
  - sin respaldo: «protective: podría tener un efecto protector en ciertos contextos.» — Interpretación ausente de la evidencia.
- **A-011** (¿Qué sabes de la variante rs80357713?)
  - sin respaldo: «Frameshift: inserción no múltiplo de tres, interrumpe el marco de lectura; puede llevar a proteína no funcional o truncada.» — La consecuencia sobre la proteína no está en la definición de SO.
  - sin respaldo: «Está upstream del TSS del gen BRCA1 (upstream_transcript_variant).» — La anotación upstream_transcript_variant es del gen NBR2, no de BRCA1.
  - sin respaldo: «Esta ubicación sugiere que podría afectar la regulación de BRCA1.» — Interpretación ausente del contexto.
  - sin respaldo: «Pathogenic en ClinVar, lo que indica riesgo elevado de cáncer de mama y ovario familiar.» — La magnitud del riesgo es una interpretación; el contexto solo da la significancia y las condiciones.
  - sin respaldo: «Fusionada con rs80357783, lo que puede influir en su interpretación clínica e impacto funcional.» — La fusión está en el contexto; su influencia en la interpretación es inventada.
- **B-002** (¿Qué variantes patogénicas del gen F2 hay en GenomIA?)
  - sin respaldo: «Asociada con disminución de la actividad de la protrombina; puede aumentar el riesgo de trombosis.» — Mecanismo y riesgo no están en el contexto.
- **B-004** (¿Qué variantes de la base están asociadas a respuesta a fármacos?)
  - sin respaldo: «ABCG2: significancia drug-response; benign; risk-factor.» — El contexto dice drug-response; association; benign; no risk-factor.
- **B-006** (¿Qué variantes de la base se asocian con «Hyperinsulinemic hypoglycemia, familial, 2»?)
  - sin respaldo: «Significancia del alelo C incluye likely-benign, benign, risk-factor, «Hyperinsulinemic hypoglycemia, familial, 2».» — Presenta una condición como si fuera una significancia clínica.
- **B-008** (¿Qué variantes con consecuencia stop_gained tiene el gen TM6SF2?)
  - sin respaldo: «stop_gained: TM6SF2 c.499G>A (p.E167*), alelo A.» — c.499G>A es p.E167K (alelo T, missense); el stop_gained es c.499G>T (p.E167*).
- **B-010** (¿Qué significancia clínica tiene rs4149056 según ClinVar y con qué condiciones se asocia?)
  - sin respaldo: «missense_variant: cambia un solo nucleótido, aminoácido diferente, mantiene la longitud.» — SO dice 'one or more bases'; 'un solo' contradice la definición.
- **C-012** (Compara la frecuencia de rs688 entre la población Cohorte chilena sintética - Norte y Korean Reference Genome Database.)
  - sin respaldo: «Frecuencia significativamente más alta en SYN_CHL_NORTE.» — El contexto dice que es descriptiva, sin prueba estadística.
- **C-014** (¿Qué variantes muestran la mayor diferencia de frecuencia entre Cohorte chilena sintética - Total y 1000 Genomes (global)?)
  - sin respaldo: «Estas son las variantes con la mayor diferencia.» — Omite rs12248560 (+11.70), rs5219 (-8.96) y rs9939609 (+8.20) e incluye variantes con menor diferencia; además solo se vieron 13 de 47.
- **D-006** (Resume lo que GenomIA tiene sobre el gen BDNF.)
  - sin respaldo: «BDNF (Brain-Derived Neurotrophic Factor), asociado con varias condiciones.» — La expansión del nombre del gen no está en el contexto.
- **D-008** (¿Qué poblaciones enmascaradas hay en GenomIA?)
  - sin respaldo: «Diseñadas para probar el manejo de datos sensibles, asegurando la privacidad de los participantes.» — El contexto dice que prueban avisos de privacidad; 'asegurando la privacidad de los participantes' no está.
- **E-001** (¿Qué dice la literatura científica sobre el gen CFTR y «Obstructive azoospermia»?)
  - sin respaldo: «Asociación con azoospermia obstructiva, 'especialmente en la forma no obstructiva'.» — Contradictorio: la evidencia de NOA [1] no respalda una asociación con la forma obstructiva.
- **E-007** (¿Qué es una variante missense? Dame bibliografía.)
  - sin respaldo: «Missense: cambia un solo nucleótido, sustituye un aminoácido, sin alterar la longitud.» — SO dice 'one or more bases'; 'un solo' contradice la definición.
- **E-008** (¿Qué es una variante de cambio del marco de lectura (frameshift)? Dame bibliografía.)
  - sin respaldo: «Interrumpe el marco de lectura; secuencia de aminoácidos completamente diferente; puede afectar la función.» — SO solo dice que interrumpe el marco de lectura; 'secuencia completamente diferente' y efecto en la función no están en el contexto.
- **H-03-T1** (¿Qué significancia clínica tiene rs671?)
  - sin respaldo: «Risk-factor: sensibilidad al alcohol, dependencia, resaca y mala respuesta al 'nitrato de glicérida'.» — El contexto no vincula cada condición con una significancia; 'nitrato de glicérida' traduce mal 'nitroglycerin'.
  - sin respaldo: «Drug-response: respuesta al 'nitrato de glicérida' y toxicidad del alcohol.» — El contexto no vincula cada condición con una significancia; 'nitrato de glicérida' traduce mal 'nitroglycerin'.
- **H-03-T3** (¿Hay artículos científicos sobre esa variante?)
  - sin respaldo: «[4] variantes en ALDH2 influyen en la sensibilidad al alcohol y la respuesta a medicamentos.» — El artículo no menciona respuesta a medicamentos.
  - sin respaldo: «[5] 'se menciona' que rs671 podría impactar la respuesta al alcohol y la salud cardiovascular.» — [5] no tiene resumen; el contenido atribuido es inventado.
- **H-05-T2** (¿Cuáles de esas variantes son patogénicas?)
  - sin respaldo: «likely-risk-allele y risk-factor indican posible riesgo de DM2, pero no necesariamente una alteración funcional patogénica.» — La afirmación sobre la alteración funcional no está en el contexto.
