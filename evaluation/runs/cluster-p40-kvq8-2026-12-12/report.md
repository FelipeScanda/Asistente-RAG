# Evaluación ASTRID — cluster-p40-kvq8-2026-12-12

- Modelo: `qwen3:8b` · extracción: `qwen3:8b`
- Prompt: `16072cd5a706` · commit: `6db08ca6fe03ca964e0adbae72925138db61f9e8` (con cambios sin commit)
- Ollama: flash attention 1 · caché KV q8_0
- Turnos: 93 · juzgados: 93 · con error: 0

## Métricas ASTRID

- **CR**: proporción de turnos con contexto relevante (excluye turnos sin herramientas).
- **CF**: promedio de la proporción de oraciones informativas respaldadas.
- **RA**: proporción de turnos con la conducta correcta (responder/abstenerse/parcial).

| Grupo | n | CR | CF (media) | RA | Herramientas esperadas | Respuestas sin citas |
|---|---|---|---|---|---|---|
| Total | 93 | 100.0 % | 95.3 % | 100.0 % | 98.7 % | 0.0 % |
| A — Variante específica | 11 | 100.0 % | 92.8 % | 100.0 % | 100.0 % | 0.0 % |
| B — Anotaciones y significancia clínica | 11 | 100.0 % | 95.5 % | 100.0 % | 90.9 % | 0.0 % |
| C — Frecuencias y poblaciones | 14 | 100.0 % | 98.0 % | 100.0 % | 100.0 % | 0.0 % |
| D — Región y consultas agregadas | 9 | 100.0 % | 98.8 % | 100.0 % | 100.0 % | 0.0 % |
| E — Literatura y consultas combinadas | 8 | 100.0 % | 82.6 % | 100.0 % | 100.0 % | 0.0 % |
| F — Información no disponible | 13 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | — |
| G — Fuera de alcance | 12 | — | 100.0 % | 100.0 % | — | — |
| H — Conversación de varios turnos | 15 | 100.0 % | 91.3 % | 100.0 % | 100.0 % | 0.0 % |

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

Media 17.4 s · mediana 15.5 s · máx. 73.9 s

## Casos para el análisis cualitativo

- **A-008** (¿Cuáles son los alelos de referencia y alternativo de rs1799963?)
  - sin respaldo: «3_prime_UTR_variant: variante en el extremo 3' del intrón.» — SO dice 'A UTR variant of the 3' UTR'; no es un intrón.
- **A-009** (Busca en la base la variante NM_001709.5:c.196G>A.)
  - sin respaldo: «Está en el gen BDNF (Brain-Derived Neurotrophic Factor) y en BDNF-AS (BDNF antisense).» — El nombre completo del gen no está en el contexto.
  - sin respaldo: «Alelo T: missense que cambia G por T en c.196 (p.V66M).» — El contexto da c.196G>A para el alelo T, no G por T.
  - sin respaldo: «Alelo A: missense que cambia G por A en c.196 (p.V66L).» — El contexto da c.196G>T para el alelo A.
- **A-010** (Busca en la base la variante NM_000690.4:c.1510G>A.)
  - sin respaldo: «missense_variant significa que cambia un solo nucleótido, manteniendo la longitud [2].» — La definición dice «one or more bases», no un solo nucleótido.
- **A-011** (¿Qué sabes de la variante rs80357713?)
  - sin respaldo: «frameshift_variant altera el marco de lectura durante la traducción, lo que puede afectar la función de la proteína BRCA1 [3].» — El efecto sobre la función de la proteína no está en la definición.
- **B-004** (¿Qué variantes de la base están asociadas a respuesta a fármacos?)
  - sin respaldo: «ABCG2 rs2231142: significancia drug-response; benign; risk-factor.» — El contexto dice drug-response; association; benign; no risk-factor.
- **B-006** (¿Qué variantes de la base se asocian con «Hyperinsulinemic hypoglycemia, familial, 2»?)
  - sin respaldo: «KCNJ11 codifica el canal de potasio dependiente de ATP y se relaciona con la hipoglucemia familiar hiperinsulinémica tipo 2 [1].» — La función del gen no está en el contexto.
- **B-008** (¿Qué variantes con consecuencia stop_gained tiene el gen TM6SF2?)
  - sin respaldo: «TM6SF2 tiene una variante stop_gained: NM_001001524.3:c.499G>A, con cambio p.E167* [1].» — En el contexto p.E167* corresponde a c.499G>T; c.499G>A es p.E167K (missense).
- **C-012** (Compara la frecuencia de rs688 entre la población Cohorte chilena sintética - Norte y Korean Reference Genome Database.)
  - sin respaldo: «rs688 (LDLR c.1773C>T, p.N591N) muestra una frecuencia significativamente más alta en SYN_CHL_NORTE que en KOREAN.» — «Significativamente» sugiere significancia estadística; el contexto dice que es descriptiva.
- **C-014** (¿Qué variantes muestran la mayor diferencia de frecuencia entre Cohorte chilena sintética - Total y 1000 Genomes (global)?)
  - sin respaldo: «Estas son las variantes con la mayor diferencia.» — Omite rs12248560 (+11.70), rs5219 (-8.96) y rs9939609 (+8.20) e incluye variantes con menor diferencia; además solo se vieron 13 de 47.
- **D-006** (Resume lo que GenomIA tiene sobre el gen BDNF.)
  - sin respaldo: «GenomIA tiene información sobre BDNF (Brain-Derived Neurotrophic Factor).» — El nombre completo del gen no está en el contexto.
- **E-001** (¿Qué dice la literatura científica sobre el gen CFTR y «Obstructive azoospermia»?)
  - sin respaldo: «CFTR es el principal gen patogénico en CAVD, que causa azoospermia obstructiva y fertilidad masculina [2].» — El contexto dice infertilidad masculina, no fertilidad.
- **E-002** (¿Qué dice la literatura científica sobre el gen BDNF y «Memory impairment, susceptibility to»?)
  - sin respaldo: «BDNF está relacionado con la neuroplasticidad del córtex prefrontal [3].» — El artículo [3] no menciona BDNF.
- **E-005** (¿Cuál es la frecuencia de rs328 en la población Cohorte chilena sintética - Norte y qué dice la literatura sobre esta variante?)
  - sin respaldo: «rs328 se asocia con triglicéridos más bajos, lo que sugiere un posible efecto protector en el metabolismo lipídico [3].» — El «efecto protector» es una interpretación que el contexto no hace.
- **E-007** (¿Qué es una variante missense? Dame bibliografía.)
  - sin respaldo: «Una variante missense cambia un solo nucleótido, sustituye un aminoácido y no altera la longitud [1].» — La definición dice «one or more bases», no un solo nucleótido.
- **E-008** (¿Qué es una variante de cambio del marco de lectura (frameshift)? Dame bibliografía.)
  - sin respaldo: «Una variante frameshift altera el marco de lectura durante la traducción, lo que resulta en una proteína alterada o no funcional.» — «No funcional» no está en el contexto.
- **H-02-T1** (¿Qué sabes de la variante rs12248560?)
  - sin respaldo: «Alelo T: upstream_transcript_variant [2], es decir, la alteración ocurre aguas arriba del promotor del transcrito (TSS) [2].» — La definición habla del TSS, no del promotor; la paráfrasis no es fiel.
- **H-03-T1** (¿Qué significancia clínica tiene rs671?)
  - sin respaldo: «Risk-factor: sensibilidad al alcohol, dependencia, resaca y mala respuesta al 'nitrato de glicérida' sublingual.» — El contexto no vincula cada condición con una significancia; 'nitrato de glicérida' traduce mal 'nitroglycerin'.
  - sin respaldo: «Drug-response: respuesta al 'nitrato de glicérida' y toxicidad del alcohol.» — El contexto no vincula cada condición con una significancia; 'nitrato de glicérida' traduce mal 'nitroglycerin'.
  - sin respaldo: «missense_variant significa que cambia un solo nucleótido, manteniendo la longitud [2].» — La definición dice «one or more bases», no un solo nucleótido.
- **H-03-T3** (¿Hay artículos científicos sobre esa variante?)
  - sin respaldo: «rs671 se relaciona con una menor capacidad para metabolizar el alcohol [3].» — El contexto no dice que la variante reduzca la capacidad de metabolizar el alcohol.
- **H-05-T1** (Resume lo que hay en GenomIA sobre el gen TCF7L2.)
  - sin respaldo: «GenomIA contiene información sobre el gen TCF7L2, que está asociado con la susceptibilidad a la diabetes tipo 2.» — Atribuye la asociación al gen en general; el contexto la da para su variante.
- **H-05-T2** (¿Cuáles de esas variantes son patogénicas?)
  - sin respaldo: «Hay variantes likely-risk-allele y risk-factor, lo que sugiere un mayor riesgo de diabetes tipo 2, pero no son necesariamente patogénicas en el sentido estricto de causar una enfermedad.» — Interpreta qué significa «patogénica»; el contexto no lo dice.
