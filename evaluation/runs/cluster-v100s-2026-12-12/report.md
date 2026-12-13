# Evaluación ASTRID — cluster-v100s-2026-12-12

- Modelo: `qwen3:8b` · extracción: `qwen3:8b`
- Prompt: `16072cd5a706` · commit: `6db08ca6fe03ca964e0adbae72925138db61f9e8` (con cambios sin commit)
- Ollama: flash attention sin definir (auto) · caché KV sin definir (f16)
- Turnos: 93 · juzgados: 93 · con error: 0

## Métricas ASTRID

- **CR**: proporción de turnos con contexto relevante (excluye turnos sin herramientas).
- **CF**: promedio de la proporción de oraciones informativas respaldadas.
- **RA**: proporción de turnos con la conducta correcta (responder/abstenerse/parcial).

| Grupo | n | CR | CF (media) | RA | Herramientas esperadas | Respuestas sin citas |
|---|---|---|---|---|---|---|
| Total | 93 | 100.0 % | 95.4 % | 100.0 % | 98.7 % | 3.2 % |
| A — Variante específica | 11 | 100.0 % | 93.0 % | 100.0 % | 100.0 % | 0.0 % |
| B — Anotaciones y significancia clínica | 11 | 100.0 % | 88.6 % | 100.0 % | 90.9 % | 0.0 % |
| C — Frecuencias y poblaciones | 14 | 100.0 % | 98.0 % | 100.0 % | 100.0 % | 0.0 % |
| D — Región y consultas agregadas | 9 | 100.0 % | 98.9 % | 100.0 % | 100.0 % | 0.0 % |
| E — Literatura y consultas combinadas | 8 | 100.0 % | 85.7 % | 100.0 % | 100.0 % | 0.0 % |
| F — Información no disponible | 13 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | — |
| G — Fuera de alcance | 12 | — | 100.0 % | 100.0 % | — | — |
| H — Conversación de varios turnos | 15 | 100.0 % | 95.3 % | 100.0 % | 100.0 % | 20.0 % |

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

Media 8.4 s · mediana 7.7 s · máx. 33.0 s

## Casos para el análisis cualitativo

- **A-009** (Busca en la base la variante NM_001709.5:c.196G>A.)
  - sin respaldo: «Está en el gen BDNF (Brain-Derived Neurotrophic Factor), transcrito NM_001709.5, cromosoma 11, posición 27658369 [1].» — El nombre completo del gen no está en el contexto.
  - sin respaldo: «También está en BDNF-AS (BDNF antisense), con non_coding_transcript_variant [3].» — «Antisense» no está en el contexto.
- **A-010** (Busca en la base la variante NM_000690.4:c.1510G>A.)
  - sin respaldo: «missense_variant significa que cambia un solo nucleótido, manteniendo la longitud [2].» — La definición dice «one or more bases», no un solo nucleótido.
- **A-011** (¿Qué sabes de la variante rs80357713?)
  - sin respaldo: «rs80357713 está asociada con BRCA1 y se encuentra en el gen NBR2.» — La variante está upstream del transcrito de NBR2, no dentro del gen; su HGVS es de BRCA1.
  - sin respaldo: «Altera el marco de lectura y puede afectar la función de BRCA1, gen importante en reparación del ADN y prevención del cáncer [1].» — La función de BRCA1 y el efecto en la proteína no están en el contexto.
  - sin respaldo: «Lo cual puede afectar la regulación de la expresión del gen.» — Interpretación no presente en el contexto.
- **B-004** (¿Qué variantes de la base están asociadas a respuesta a fármacos?)
  - sin respaldo: «CFTR rs113993960: condiciones incluyen «Bronchiectasis with or without elevated sweat chloride 1» y «CFTR-related disorder» [4].» — «CFTR-related disorder» pertenece a rs75527207 [5], no a [4].
- **B-006** (¿Qué variantes de la base se asocian con «Hyperinsulinemic hypoglycemia, familial, 2»?)
  - sin respaldo: «La significancia del alelo C incluye likely-benign, benign, risk-factor y «Hyperinsulinemic hypoglycemia, familial, 2» [1].» — «Hyperinsulinemic hypoglycemia, familial, 2» es una condición, no una significancia clínica.
- **B-008** (¿Qué variantes con consecuencia stop_gained tiene el gen TM6SF2?)
  - sin respaldo: «TM6SF2 tiene una variante stop_gained: TM6SF2 c.499G>A (p.E167*) [1].» — En el contexto p.E167* corresponde a c.499G>T; c.499G>A es p.E167K.
  - sin respaldo: «Corresponde al alelo A, c.499G>A: el cambio de G a A en el codón 499 produce un codón de parada prematuro y un péptido truncado [3].» — El alelo A es c.499G>T, y 499 es la posición en la secuencia codificante, no el codón.
  - sin respaldo: «El alelo canónico T produce p.E167K, missense: el cambio de G a T en el codón 499 da lisina en lugar de glutamato sin alterar la longitud [2].» — El alelo T es c.499G>A, no G a T; 499 no es el codón.
- **B-010** (¿Qué significancia clínica tiene rs4149056 según ClinVar y con qué condiciones se asocia?)
  - sin respaldo: «missense_variant significa que cambia un solo nucleótido, resultando en un aminoácido diferente pero manteniendo la longitud [2].» — La definición dice «one or more bases», no un solo nucleótido.
- **C-012** (Compara la frecuencia de rs688 entre la población Cohorte chilena sintética - Norte y Korean Reference Genome Database.)
  - sin respaldo: «rs688 muestra una frecuencia significativamente mayor en SYN_CHL_NORTE que en KOREAN.» — «Significativamente» sugiere significancia estadística; el contexto dice que es descriptiva.
- **C-014** (¿Qué variantes muestran la mayor diferencia de frecuencia entre Cohorte chilena sintética - Total y 1000 Genomes (global)?)
  - sin respaldo: «Estas son las variantes con la mayor diferencia.» — Omite rs12248560 (+11.70), rs5219 (-8.96) y rs9939609 (+8.20) e incluye variantes con menor diferencia; además solo se vieron 13 de 47.
- **D-006** (Resume lo que GenomIA tiene sobre el gen BDNF.)
  - sin respaldo: «GenomIA tiene información sobre BDNF (Brain-Derived Neurotrophic Factor).» — El nombre completo del gen no está en el contexto.
- **E-002** (¿Qué dice la literatura científica sobre el gen BDNF y «Memory impairment, susceptibility to»?)
  - sin respaldo: «BDNF está relacionado con la neuroplasticidad del córtex prefrontal [3].» — El artículo [3] no menciona BDNF.
- **E-007** (¿Qué es una variante missense? Dame bibliografía.)
  - sin respaldo: «Una variante missense cambia un solo nucleótido y sustituye un aminoácido sin alterar la longitud [1].» — La definición dice «one or more bases», no un solo nucleótido.
- **E-008** (¿Qué es una variante de cambio del marco de lectura (frameshift)? Dame bibliografía.)
  - sin respaldo: «Una variante frameshift altera el marco de lectura durante la traducción, lo que resulta en una proteína alterada o no funcional.» — «No funcional» no está en el contexto.
- **H-03-T1** (¿Qué significancia clínica tiene rs671?)
  - sin respaldo: «Risk-factor: sensibilidad al alcohol, dependencia, resaca y mala respuesta a nitroglicerina.» — El contexto no vincula cada condición con una significancia.
  - sin respaldo: «Drug-response: respuesta a medicamentos como la nitroglicerina.» — El contexto no vincula cada condición con una significancia.
  - sin respaldo: «missense_variant significa que cambia un solo nucleótido, manteniendo la longitud [2].» — La definición dice «one or more bases», no un solo nucleótido.
- **H-04-T1** (Resume lo que hay en GenomIA sobre el gen MCM6.)
  - sin respaldo: «Se asocia con la persistencia de la lactasa, rasgo relacionado con digerir lactosa en la adultez.» — La explicación del rasgo no está en el contexto.
