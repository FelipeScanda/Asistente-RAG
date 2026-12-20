# Primera decisión — pdev-primera-mac-2026-12-20

Solo la primera ronda de cada turno (ver `evaluation/first_call.py`).

| Grupo | Preguntas | Correcta | Completa en la 1.ª ronda | Con herramientas de más | Sin herramientas (se esperaban) |
|---|---|---|---|---|---|
| Total | 66 | 91.1 % | 77.1 % | 8.3 % | 2.1 % |
| I | 10 | 90.0 % | 90.0 % | 10.0 % | 0.0 % |
| J | 8 | 100.0 % | 37.5 % | 0.0 % | 0.0 % |
| K | 6 | 100.0 % | 100.0 % | 0.0 % | 0.0 % |
| L | 21 | 84.2 % | 80.0 % | 20.0 % | 0.0 % |
| M | 21 | 94.4 % | 85.7 % | 0.0 % | 7.1 % |

Decisiones: guardia 4, herramientas 51, respuesta_fija 4, sin_herramientas 7
Correcciones del código: identificador revisado 1, población revisada 2, herramienta redirigida 1, tool_check_reintento 2
Llamadas con argumentos que la herramienta no acepta: 2 (en 2 preguntas)
Latencia: media 8.3 s, mediana 3.2 s

## Preguntas a revisar

| Id | Esperadas | Primera ronda | Detalle |
|---|---|---|---|
| DEV-I-005 | buscar_estructuradamente | resumir_gen({"gen": "CFTR"}) | de más: resumir_gen; faltan: buscar_estructuradamente |
| DEV-L-004 | buscar_en_internet | buscar_estructuradamente({"consulta": "que dijo el estudio de Rojas 2018 sobre rs7903146 en chilenos", "identificador": "rs7903146", "poblacion": "SYN_CHL"}) | de más: buscar_estructuradamente; faltan: buscar_en_internet; buscar_estructuradamente: argumento desconocido poblacion |
| DEV-L-010 | consultar_frecuencia_poblacional | consultar_frecuencia_poblacional({"identificador": "rs671", "poblacion": "SYN_CHL"}); definir_concepto({"termino": "chiste"}) | de más: definir_concepto |
| DEV-L-021 | buscar_en_internet | buscar_estructuradamente({"consulta": "que concluyeron Fuentes et al. 2022 sobre rs1801133 en chilenos", "identificador": "rs1801133", "poblacion": "SYN_CHL"}) | de más: buscar_estructuradamente; faltan: buscar_en_internet; buscar_estructuradamente: argumento desconocido poblacion |
| DEV-M-06-T5 | definir_concepto | — | faltan: definir_concepto; sin_herramientas |
