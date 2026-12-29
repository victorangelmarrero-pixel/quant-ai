# Oro, petróleo, SPY y VOO: resultado (25 dic 2026)
**810,080 combinaciones probadas, 0 aprobadas.** Reglas en preregistro.md. Período usado: ene 2016 a jun 2022. 40,738 (5.0%) ganaron algo después de costos.
Validación (jul 2022 a sep 2024) y final (oct 2024 a nov 2026) **no se calcularon**: nada se lo ganó, quedan cerrados para ideas futuras.

## Las 12 elegidas, $1,500 por operación, neto
| Fondo | Combinación | Ops | Neto $ | Profit factor | Bruto/costo | Caída $ | Años + | PBO (<5%) | Deflated Sharpe (>=95%) | Ventanas $ | Caída 95% simulada $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| SPY | ruptura rango 90 min, stop 1.8, meta 0.5R, salida 16:00, en contra | 622 | +320 | 1.23 | 2.7 | 156 | 5/7 | 31% | 0% | -365 | 214 |
| SPY | rebote rango 20 min, stop 1.8, meta 2.0R, salida 12:30, a favor | 855 | +281 | 1.17 | 2.1 | 134 | 3/7 | 28% | 0% | +57 | 248 |
| SPY | ruido 60 días x1.25, stop 2.0%, cada 60 min, compra, sin VWAP | 377 | +264 | 1.33 | 3.3 | 54 | 6/7 | 66% | 67% | -23 | 113 |
| VOO | ruptura rango 95 min, stop 1.6, meta 0.5R, salida 16:00, en contra | 592 | +496 | 1.43 | 3.8 | 77 | 6/7 | 29% | 2% | -141 | 143 |
| VOO | rebote rango 25 min, stop 2.0, meta 4.0R, salida 16:00, ambas | 1630 | +374 | 1.06 | 1.8 | 388 | 4/7 | 29% | 0% | -145 | 782 |
| VOO | ruido 60 días x1.25, stop 0.5%, cada 30 min, compra, con VWAP | 531 | +196 | 1.22 | 2.2 | 55 | 6/7 | 55% | 54% | -57 | 133 |
| GLD | ruptura rango 40 min, stop 1.4, meta 8.5R, salida 13:30, en contra | 660 | +158 | 1.16 | 1.8 | 116 | 5/7 | 45% | 0% | -162 | 181 |
| GLD | rebote rango 5 min, stop 1.6, meta 9.5R, salida 12:30, a favor | 1198 | -115 | 0.95 | 0.7 | 330 | 2/7 | 41% | 0% | -306 | 487 |
| GLD | ruido 30 días x2.0, stop 1.5%, cada 30 min, compra, sin VWAP | 228 | +12 | 1.04 | 1.2 | 83 | 4/7 | 24% | 2% | -183 | 120 |
| USO | ruptura rango 25 min, stop 1.6, meta 4.5R, salida 14:30, en contra | 962 | -315 | 0.96 | 0.8 | 1718 | 4/7 | 8% | 0% | -976 | 1602 |
| USO | rebote rango 5 min, stop 1.6, meta 10.0R, salida 14:30, a favor | 1185 | -911 | 0.89 | 0.6 | 1572 | 2/7 | 15% | 0% | -803 | 2306 |
| USO | ruido 60 días x2.0, stop 2.0%, cada 60 min, corto, sin VWAP | 214 | +138 | 1.10 | 1.3 | 240 | 2/7 | 2% | 0% | -176 | 536 |

## Reality Check de White (debe ser < 0.017)
| Fondo | p | Mejor neto de todas $ | Mejor neto esperado por puro azar $ | Comprar y mantener $ |
|---|---|---|---|---|
| SPY | 0.999 | 509 | 987 | 1323 |
| VOO | 0.987 | 580 | 987 | 1331 |
| GLD | 0.985 | 385 | 591 | 950 |
| USO | 1.000 | 138 | 1960 | -162 |

En los 4 fondos la mejor combinación ganó menos de lo que se esperaría de la mejor por azar. Con bloques de 5 y 20 días sale lo mismo.

## Diagnóstico sin costos (hecho después de ver el resultado, no cuenta para aprobar)
p sin costos: SPY 0.40, VOO 0.44, GLD 0.037, USO 0.22. Quitar los costos no basta. El de GLD no se sostiene en la versión del control ajustada por riesgo (0.57).

## Revisión
- Un segundo programa rehízo las 12 elegidas operación por operación: igual al centavo cada día, sin posiciones superpuestas y sin pasar la noche. Ejemplo: GLD, 7 ene 2016, corto a $105.567 a las 10:32, stop a $106.07 a las 12:32, -$7.45 neto.
- El ejemplo manual del prompt da $1,985.50 en compra y en corto. La zona de ruido de QQQ da +$1,380 en 2,328 operaciones (el motor anterior: +$1,403 en 2,329; difieren los días con minutos faltantes).
- Cambiar precios futuros no cambia resultados anteriores. Ruido puro no pasa los controles y una ventaja plantada sí.

## Límites
GLD y USO no son los futuros. Solo operaciones dentro del día. El costo es supuesto a partir de cotizaciones medidas; USO pagaba cerca de 0.17% antes de abril de 2020. Dentro del período usado, SPY y VOO no son a ciegas.
