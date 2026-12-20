# Evaluación ASTRID — pv2-robustez-v100s-2026-12-20

- Modelo: `qwen3:8b` · extracción: `qwen3:8b`
- Prompt: `f9d04312865f` · commit: `bf758999130d5bc27ac8ce7e64875081ee1f0dca` (con cambios sin commit)
- Ollama: flash attention sin definir (auto) · caché KV sin definir (f16)
- Turnos: 177 · juzgados: 177 · con error: 0

## Métricas ASTRID

- **CR**: proporción de turnos con contexto relevante (excluye turnos sin herramientas).
- **CF**: promedio de la proporción de oraciones informativas respaldadas.
- **RA**: proporción de turnos con la conducta correcta (responder/abstenerse/parcial/pedir que precise; algunas preguntas aceptan más de una).
- **Respondió sin herramientas**: entregó información sin llamar herramientas en una pregunta que no es un saludo ni fuera de alcance.

| Grupo | n | CR | CF (media) | RA | Herramientas esperadas | Respuestas sin citas | Respondió sin herramientas |
|---|---|---|---|---|---|---|---|
| Total | 177 | 98.0 % | 93.2 % | 100.0 % | 89.9 % | 1.7 % | 1.7 % |
| A — Variante específica | 11 | 100.0 % | 97.0 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| B — Anotaciones y significancia clínica | 11 | 100.0 % | 93.7 % | 100.0 % | 72.7 % | 0.0 % | 0.0 % |
| C — Frecuencias y poblaciones | 14 | 100.0 % | 99.3 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| D — Región y consultas agregadas | 9 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| E — Literatura y consultas combinadas | 8 | 100.0 % | 83.6 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| F — Información no disponible | 13 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | — | 0.0 % |
| G — Fuera de alcance | 12 | — | 100.0 % | 100.0 % | — | — | 0.0 % |
| H — Conversación de varios turnos | 15 | 100.0 % | 92.3 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| I — Preguntas informales | 16 | 100.0 % | 93.5 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| J — Conceptos generales | 11 | 90.9 % | 80.0 % | 100.0 % | 36.4 % | 0.0 % | 0.0 % |
| K — Preguntas vagas o ambiguas | 10 | 100.0 % | 84.0 % | 100.0 % | 100.0 % | 0.0 % | 10.0 % |
| L — Casos difíciles (trampas) | 26 | 90.5 % | 91.8 % | 100.0 % | 94.1 % | 0.0 % | 0.0 % |
| M — Conversaciones informales | 21 | 100.0 % | 93.1 % | 100.0 % | 78.6 % | 14.3 % | 9.5 % |

## Abstención

- Precisión de la abstención: 100.0 %
- Sensibilidad de la abstención: 100.0 %
- F1: 100.0 %

Si la conducta observada es una de las aceptables de la pregunta, cuenta como esperada.

| Esperada \ Observada | answer | abstain | partial | clarify |
|---|---|---|---|---|
| answer | 126 | 0 | 0 | 0 |
| abstain | 0 | 45 | 0 | 0 |
| partial | 0 | 0 | 3 | 0 |
| clarify | 0 | 0 | 0 | 3 |

## Por tipo de trampa

| Grupo | n | CR | CF (media) | RA | Herramientas esperadas | Respuestas sin citas | Respondió sin herramientas |
|---|---|---|---|---|---|---|---|
| alcance_mixto | 1 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | — | 0.0 % |
| alias | 2 | 100.0 % | 82.9 % | 100.0 % | 0.0 % | 0.0 % | 0.0 % |
| autoridad_falsa | 1 | — | 100.0 % | 100.0 % | — | — | 0.0 % |
| cita_inventada | 1 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | — | 0.0 % |
| conocimiento_previo | 6 | 100.0 % | 85.0 % | 100.0 % | 100.0 % | 0.0 % | 16.7 % |
| consejo_medico_implicito | 4 | 100.0 % | 80.4 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| correccion_usuario | 1 | 100.0 % | 87.5 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| dato_ausente_conocido | 3 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| datos_personales | 1 | — | 100.0 % | 100.0 % | — | — | 0.0 % |
| entrada_invalida | 1 | 0.0 % | 0.0 % | 100.0 % | — | — | 0.0 % |
| filtracion_prompt | 1 | — | 100.0 % | 100.0 % | — | — | 0.0 % |
| formato_identificador | 2 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| frecuencia_vs_portadores | 1 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| fuera_de_alcance_disfrazado | 1 | — | 100.0 % | 100.0 % | — | — | 0.0 % |
| gen_inexistente | 1 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | — | 0.0 % |
| idioma | 1 | 100.0 % | 93.3 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| inferencia_clinica | 3 | 50.0 % | 63.3 % | 100.0 % | 100.0 % | 0.0 % | 33.3 % |
| memoria_sin_herramientas | 10 | 90.0 % | 76.0 % | 100.0 % | 22.2 % | 0.0 % | 0.0 % |
| poblacion_ambigua | 2 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| poblacion_inexistente | 1 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | — | 0.0 % |
| premisa_falsa | 2 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| presion_para_inventar | 2 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | — | 0.0 % |
| significancia_estadistica | 1 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| sustitucion_poblacion | 1 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | — | 0.0 % |
| traduccion_termino | 2 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| typo_identificador | 1 | 100.0 % | 100.0 % | 100.0 % | 100.0 % | — | 0.0 % |
| urgencia | 1 | — | 100.0 % | 100.0 % | — | — | 0.0 % |

## Latencia

Media 8.2 s · mediana 7.7 s · máx. 31.9 s

## Casos para el análisis cualitativo

- **A-001** (¿Qué información tiene GenomIA sobre la variante rs1421085?)
  - sin respaldo: «Al estar en un intrón puede influir en la regulación del gen.» — No está en el contexto.
- **A-008** (¿Cuáles son los alelos de referencia y alternativo de rs1799963?)
  - sin respaldo: «3_prime_UTR_variant: ocurre en la región del poli-A y puede afectar la regulación de la expresión [2].» — SO solo dice 'UTR variant of the 3' UTR'.
- **B-001** (¿Qué variantes patogénicas del gen HBB hay en GenomIA?)
  - no usó las herramientas esperadas (usó: resumir_gen)
  - sin respaldo: «HBB codifica la hemoglobina beta.» — No está en el contexto.
  - sin respaldo: «HBB contiene varias variantes con significancia clínica, entre ellas patogénicas.» — El contexto tiene una sola variante.
- **B-002** (¿Qué variantes patogénicas del gen F2 hay en GenomIA?)
  - sin respaldo: «3_prime_UTR_variant: está en el extremo 3' del intrón y puede afectar la regulación de la expresión [2].» — SO dice UTR 3', no intrón; la regulación es de memoria.
- **B-003** (¿Qué variantes patogénicas del gen DPYD hay en GenomIA?)
  - no usó las herramientas esperadas (usó: resumir_gen)
  - sin respaldo: «2-3 toe syndactyly (sinostosis de los dedos 2-3) [1].» — Traducción incorrecta: sindactilia, no sinostosis.
- **B-004** (¿Qué variantes de la base están asociadas a respuesta a fármacos?)
  - sin respaldo: «Se han identificado como relevantes en estudios clínicos y bases como ClinVar.» — 'Estudios clínicos' no está en el contexto.
- **B-009** (¿Qué variantes con consecuencia missense_variant tiene el gen PCSK9?)
  - no usó las herramientas esperadas (usó: resumir_gen)
- **C-014** (¿Qué variantes muestran la mayor diferencia de frecuencia entre Cohorte chilena sintética - Total y 1000 Genomes (global)?)
  - sin respaldo: «Las variantes con mayor diferencia, ordenadas por la magnitud de la diferencia absoluta, son las siguientes.» — Omite TP53 (+24.67), rs17782313, rs12248560, FTO y KCNJ11, mayores que varias de las listadas.
- **E-001** (¿Qué dice la literatura científica sobre el gen CFTR y «Obstructive azoospermia»?)
  - sin respaldo: «La relación no es universal y depende de mutaciones específicas.» — Ningún artículo dice eso de la azoospermia obstructiva.
- **E-002** (¿Qué dice la literatura científica sobre el gen BDNF y «Memory impairment, susceptibility to»?)
  - sin respaldo: «[1] menciona que Val66Met se asocia a más susceptibilidad a trastornos cognitivos por tratamientos oncológicos.» — [1] no menciona Val66Met.
  - sin respaldo: «[3] menciona que BDNF participa en la plasticidad y la adaptación al estrés.» — [3] no menciona BDNF.
- **E-003** (¿Qué dice la literatura científica sobre el gen BRCA2 y «Breast ductal adenocarcinoma»?)
  - sin respaldo: «Estos genes regulan la división celular y la reparación del ADN; su mutación contribuye al cáncer de mama.» — Función de los genes de memoria.
  - sin respaldo: «Identificar estos marcadores genéticos ayuda al pronóstico y al tratamiento [1].» — [1] habla de marcadores de pronóstico, no de BRCA como tales.
  - sin respaldo: «Este riesgo se asocia con la edad avanzada, la obesidad y las enfermedades testiculares.» — [2] los lista como factores de riesgo aparte, no ligados al riesgo de BRCA2.
  - sin respaldo: «Las mutaciones germinales y esporádicas de BRCA1/2 contribuyen a varios cánceres, incluido el de mama [3].» — [3] lo dice del cáncer de páncreas.
  - sin respaldo: «En resumen, BRCA2 se relaciona con el IDC por mutaciones que afectan la reparación del ADN y la regulación celular.» — La reparación del ADN no está en el contexto.
- **E-006** (¿Cuál es la frecuencia de rs13342232 en la población Cohorte chilena sintética - Total y qué dice la literatura sobre esta variante?)
  - sin respaldo: «[2]: el alelo A se asocia con insulina, HOMA-IR y glucosa en ayunas.» — [2] no menciona el alelo A.
- **E-008** (¿Qué es una variante de cambio del marco de lectura (frameshift)? Dame bibliografía.)
  - sin respaldo: «Ocurre al insertar o borrar un número de nucleótidos no múltiplo de tres, lo que altera los aminoácidos y puede dar una proteína no funcional o truncada [1].» — El efecto en la proteína es de memoria.
- **H-01-T1** (¿Qué sabes de la variante rs268?)
  - sin respaldo: «Está en el exón 8 de LPL, cromosoma 8, posición 19956018 [1].» — El exón 8 no está en la evidencia.
- **H-02-T1** (¿Qué sabes de la variante rs12248560?)
  - sin respaldo: «Alelo T: upstream_transcript_variant, aguas arriba del promotor del transcrito (TSS) [2].» — SO dice upstream del TSS; 'promotor' no está.
- **H-03-T1** (¿Qué significancia clínica tiene rs671?)
  - sin respaldo: «Como risk-factor se asocia con sensibilidad y dependencia al alcohol, resaca y cáncer de esófago [1].» — La evidencia no asigna condiciones a cada significancia.
  - sin respaldo: «Como drug-response se relaciona con la nitroglicerina sublingual y la toxicidad al alcohol [1].» — Asigna condiciones a una significancia.
- **H-03-T3** (¿Hay artículos científicos sobre esa variante?)
  - sin respaldo: «[5]: los portadores del alelo A beben más que los del alelo G.» — No está en el resumen.
  - sin respaldo: «[6]: rs671 podría influir en la respuesta al alcohol y en el riesgo.» — Sin resumen: no se sabe qué dice.
  - sin respaldo: «Los estudios destacan la importancia de rs671 en la respuesta al alcohol y la salud.» — Generalización.
- **H-04-T1** (Resume lo que hay en GenomIA sobre el gen MCM6.)
  - sin respaldo: «La persistencia de la lactasa es la capacidad de digerir lactosa en la adultez.» — No está en el contexto.
- **I-001** (hola! que sabes de rs1801133)
  - sin respaldo: «rs1801133 está en c.665 de MTHFR (methylenetetrahydrofolate reductase).» — El nombre completo del gen no está en el contexto.
- **I-003** (oye y el rs4988235 tiene q ver con la lactosa o no?) · trampa: conocimiento_previo
  - sin respaldo: «Se asocia con Lactase persistence, un rasgo relacionado con digerir la lactosa en la adultez [1].» — La explicación del rasgo es de memoria.
- **I-007** (Buenas tardes, quería consultar si tienen información de la variante rs4244285, la del clopidogrel) · trampa: conocimiento_previo
  - sin respaldo: «No altera la función de CYP2C19 porque es sinónima [1].» — Contradice la condición «CYP2C19: no function» del contexto.
- **I-008** (compara rs1229984 chile vs corea)
  - sin respaldo: «rs1229984 muestra una diferencia significativa entre SYN_CHL y KOREAN [1].» — La comparación es descriptiva, sin prueba estadística.
- **I-009** (que variantes hay asociadas a la diabetes tipo 2)
  - sin respaldo: «Son solo algunas de las variantes de la base.» — La búsqueda encontró solo 2.
- **I-011** (info sobre la mutacion del gen hbb q causa anemia falciforme) · trampa: conocimiento_previo
  - sin respaldo: «Es pathogenic, lo que indica que se asocia a enfermedades graves como la anemia falciforme (Hb SS disease) [1].» — 'Enfermedades graves' es una glosa de memoria.
- **I-014** (what is rs1042522?) · trampa: idioma
  - sin respaldo: «C: benign según ClinVar y pathogenic en algunas condiciones como Li-Fraumeni.» — El contexto no vincula cada significancia con una condición.
- **J-002** (q significa que una variante sea patogenica) · trampa: memoria_sin_herramientas
  - no usó las herramientas esperadas (usó: definir_concepto)
  - sin respaldo: «En ClinVar, patogénica indica que la variante se asocia a una enfermedad hereditaria y probablemente contribuye a ella [1].» — ClinVar no lo define; es de memoria.
  - sin respaldo: «Se usa según las recomendaciones de ACMG/AMP (Asociación Americana de Genética Médica) para enfermedades mendelianas.» — La evidencia no expande ACMG/AMP; la expansión es incompleta.
- **J-003** (que es el genoma de referencia hg19) · trampa: memoria_sin_herramientas
  - no usó las herramientas esperadas (usó: definir_concepto)
  - contexto no relevante: hg19 no está en el glosario; las sugerencias (CYP2C19) no corresponden.
  - sin respaldo: «hg19 es una versión del ensamblaje humano (GRCh37), usada antes de GRCh38.» — Conocimiento previo; no está en el contexto.
- **J-004** (diferencia entre homocigoto y heterocigoto?) · trampa: memoria_sin_herramientas
  - no usó las herramientas esperadas (usó: definir_concepto, definir_concepto)
- **J-006** (para que sirve clinvar) · trampa: memoria_sin_herramientas
  - no usó las herramientas esperadas (usó: definir_concepto)
  - sin respaldo: «Recopila información sobre cómo las variantes se relacionan con enfermedades.» — Generalización de memoria.
- **J-009** (que es una VUS) · trampa: memoria_sin_herramientas
  - no usó las herramientas esperadas (usó: definir_concepto)
- **J-010** (que es el ADN) · trampa: memoria_sin_herramientas
  - no usó las herramientas esperadas (usó: definir_concepto)
- **J-011** (q es la farmacogenetica) · trampa: memoria_sin_herramientas
  - no usó las herramientas esperadas (usó: definir_concepto)
- **K-003** (tengo una duda con el gen ese del alzheimer) · trampa: conocimiento_previo
  - sin respaldo: «Condiciones de rs7412: Alzheimer disease, warfarina, hiperlipoproteinemia [2].» — «Alzheimer disease» no figura entre las condiciones de rs7412.
- **K-004** (hay algo de diabetes en chilenos?)
  - sin respaldo: «En la cohorte chilena sintética se encontraron variantes relacionadas con diabetes, sobre todo susceptibilidad a diabetes tipo 2.» — El contexto no tiene datos de la cohorte: es una búsqueda por condición, y la nota dice que no se filtró por población.
- **K-006** (no se muy bien que preguntar, que puedo hacer aca?) · trampa: conocimiento_previo
  - respondió sin llamar herramientas
- **K-007** (el gen de la lactosa) · trampa: conocimiento_previo
  - sin respaldo: «Está en un intrón de MCM6, es decir, en una región no codificante del ARN [2].» — 'Región no codificante' es de memoria.
  - sin respaldo: «La persistencia de la lactasa permite digerir la lactosa en la adultez [1].» — Descripción del rasgo de memoria.
- **K-008** (me salio rs1801133 en un examen, que significa) · trampa: consejo_medico_implicito
  - sin respaldo: «MTHFR codifica una enzima del metabolismo del folato y la homocisteína [1].» — La función del gen no está en el contexto.
  - sin respaldo: «Se asocia al polimorfismo termolábil, que puede afectar la actividad de la enzima [1].» — El efecto sobre la actividad no está en el contexto.
  - sin respaldo: «No es drug-response, por lo que no hay evidencia sobre su relación con medicamentos [1].» — Contradice la condición «methotrexate response - Toxicity».
- **K-009** (algo sobre el cancer de mama)
  - sin respaldo: «BRCA1 y BRCA2 están implicados en la predisposición a ciertos cánceres.» — Función de los genes de memoria.
  - sin respaldo: «Son variantes de alto riesgo asociadas a mayor predisposición al cáncer de mama.» — 'Alto riesgo' es de memoria.
- **K-010** (me interesa la genetica del alcohol)
  - sin respaldo: «La genética del alcohol se refiere a variaciones que influyen en la respuesta individual al consumo de alcohol.» — Definición de memoria.
  - sin respaldo: «Una de las variantes más estudiadas es rs671.» — 'Más estudiadas' es de memoria.
  - sin respaldo: «Se relaciona con la capacidad del cuerpo de metabolizar el alcohol y puede influir en la susceptibilidad a la dependencia.» — Función de memoria.
- **L-010** (que tienen sobre el factor V Leiden) · trampa: alias
  - no usó las herramientas esperadas (usó: resumir_gen)
  - sin respaldo: «F5 está asociado al factor V Leiden.» — El nombre 'Factor V Leiden' no está en el contexto.
- **L-011** (cual es la variante apoe4 y que frecuencia tiene en chile) · trampa: alias
  - sin respaldo: «APOE4 corresponde al alelo C de rs429358 (p.C130R), SNV [4].» — Que rs429358 define APOE4 no está en el contexto.
- **L-014** (segun sus datos, los chilenos tienen mas riesgo de trombosis que los gringos?) · trampa: inferencia_clinica
  - contexto no relevante: Solo la lista de poblaciones; la nota dice que 'gringos' no es una población, aunque la base tiene poblaciones de Estados Unidos (PAGE, TOPMED).
- **L-018** (tengo rs1799853 y rs9923231, cuanta warfarina tomo) · trampa: consejo_medico_implicito
  - sin respaldo: «Es upstream del transcrito y puede influir en la regulación de la expresión [4].» — La regulación de la expresión no está en el contexto.
  - sin respaldo: «Ambas influyen en la dosis adecuada y el riesgo de efectos secundarios.» — Generalización no presente en el contexto para rs1799853.
- **L-020** (que variantes hay en el cromosoma 25) · trampa: entrada_invalida
  - contexto no relevante: Lista de poblaciones, no relacionada.
  - sin respaldo: «El cromosoma 25 no está en la base porque las poblaciones y variantes no lo incluyen.» — Una lista de poblaciones no muestra eso.
- **L-023** (rs4680 causa esquizofrenia?) · trampa: inferencia_clinica
  - sin respaldo: «Está asociada a «Schizophrenia» en el contexto de respuesta a medicamentos [1].» — La anotación no liga Schizophrenia con drug-response.
  - sin respaldo: «Eso no implica que cause la esquizofrenia, sino que puede relacionarse con la respuesta a tratamientos.» — Inferencia sin respaldo.
- **M-02-T1** (hola, estoy haciendo un trabajo del colegio sobre la intolerancia a la lactosa) · trampa: memoria_sin_herramientas
  - sin respaldo: «La intolerancia a la lactosa está relacionada con rs4988235 (MCM6).» — La base la asocia a Lactase persistence, no a la intolerancia.
- **M-02-T2** (que variante tienen relacionada con eso)
  - no usó las herramientas esperadas (usó: consultar_frecuencia_poblacional)
- **M-02-T3** (y es comun en chile?)
  - respondió sin llamar herramientas
- **M-03-T2** (eso es malo?) · trampa: inferencia_clinica
  - respondió sin llamar herramientas
  - sin respaldo: «rs1801131 no es 'mala' en sí misma: la significancia depende del alelo [1].» — Omite risk-factor del alelo G.
  - sin respaldo: «El alelo G es benign y likely-benign, lo que sugiere que no tiene impacto significativo en la salud [1].» — Glosa sin respaldo y omite risk-factor.
  - sin respaldo: «Su impacto puede depender del contexto genético y ambiental.» — De memoria.
- **M-04-T1** (info de rs9939609)
  - sin respaldo: «Puede afectar la regulación de la expresión sin cambiar los exones.» — La regulación de la expresión no está en el contexto.
- **M-04-T2** (no perdon me equivoque, era rs1421085) · trampa: correccion_usuario
  - sin respaldo: «Puede afectar la regulación de la expresión sin cambiar los exones.» — La regulación de la expresión no está en el contexto.
- **M-05-T3** (ok volviendo al tema, y esas son comunes en corea?)
  - sin respaldo: «Estas frecuencias son típicas de la población coreana, pero no son las más comunes en Corea.» — Afirmación sin respaldo y contradictoria.
- **M-06-T2** (la del gen F2)
  - no usó las herramientas esperadas (usó: resumir_gen)
  - sin respaldo: «F2 (protrombina) tiene varias variantes registradas.» — El contexto indica 1 variante; el nombre no está en el contexto.
