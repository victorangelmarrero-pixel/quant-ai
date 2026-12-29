# Day trading BTC: resultado (2026-12-03)

**Ninguna de las 6 reglas pasó.** Todas pierden dinero en Validación (may 2022–ago 2024) y en Prueba histórica (ago 2024–nov 2026) incluso con el costo más barato (0.30% ida y vuelta). Período reservado no tocado. Reglas y criterio fijados antes en preregistro.md.

## Neto con $1,000 por operación, costo 0.30% ida y vuelta
| Regla | Validación: ops / neto / PF | Prueba: ops / neto / PF | Ganancia bruta prom. por op. (val / prueba) |
|---|---|---|---|
| D1 Ruptura rango de apertura | 503 / -$775 / 0.80 | 523 / -$1,497 / 0.62 | 0.15% / 0.01% |
| D2 Momentum intradía | 419 / -$1,077 / 0.70 | 428 / -$1,144 / 0.65 | 0.04% / 0.03% |
| D3 Reversión RSI | 189 / -$525 / 0.71 | 216 / -$318 / 0.82 | 0.02% / 0.15% |
| D4 Día en tendencia | 500 / -$337 / 0.93 | 439 / -$1,075 / 0.73 | 0.23% / 0.06% |
| D5 Ruptura máximo de ayer | 296 / -$629 / 0.79 | 322 / -$500 / 0.79 | 0.09% / 0.14% |
| D6 Cruce EMA 9/21 | 436 / -$884 / 0.69 | 425 / -$1,268 / 0.57 | 0.10% / 0.00% |

Costo ida y vuelta 0.30%: en ningún caso la ganancia bruta promedio llega ni a 2× el costo (0.60%); en casi todos ni siquiera cubre el costo. Con 0.60% o con Robinhood (2.2%) las pérdidas son mucho mayores (Robinhood: -$4,000 a -$11,000 por ventana). Meses positivos con 0.30%: entre 4 y 13 de 28.

Dato interesante: antes de 2022 (ventana de entrenamiento, informativa) D2 y D5 sí ganaban con 0.30% (+$1,382 y +$1,767). Esa ventaja se fue achicando; en los últimos 4.5 años ya no alcanza para pagar costos.

## Verificación
- 11,715 operaciones revisadas por programa: ninguna se superpone y todas abren y cierran el mismo día UTC.
- Ejemplo real (D1): entra 2025-03-10 12:00 a $83,571, toca el stop y sale 14:00 a $80,027 (-4.2%). Siguiente operación empieza 2025-03-11 06:00, después de cerrar la anterior.

Archivos: preregistro.md, daytrade.py, operaciones.csv, resultados.csv.
