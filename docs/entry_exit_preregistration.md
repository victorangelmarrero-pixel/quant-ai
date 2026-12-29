# No comprar tras un salto y stop que sube: prerregistro

Escrito el 24 de diciembre de 2026, antes de correr ninguna de estas versiones. Solo historial y dinero ficticio.
No cambia ninguna prueba en vivo ni enciende nada.

## De dónde sale

Victor vio en la prueba en vivo de $1,500 que el bot compra después del salto y vende enseguida. En sus primeras 72
operaciones (17 momentos de compra), las 20 que siguieron a una subida mayor de 5% en 6 horas perdieron $632 y el resto
ganó $98. Son dos días: sirven para sacar la idea, no para ajustar números. Los umbrales de abajo son números redondos
escogidos sin probar otros.

## Datos y costos

Los de `shadow_log_algorithm_preregistration.md`: historial congelado de Coinbase, 1 hora, 8 monedas, 2015-07-10 a
2024-06-30, $10,000, $1,500 por operación, 1x, 0.24% ida y vuelta, mismos límites del motor (incluida la parada
definitiva al caer 30%), una posición por moneda. El tramo de julio de 2024 a noviembre de 2026 **ya se gastó y no se abre**.
El tramo de diseño ya se miró muchas veces (360 combinaciones, 8 versiones y 3 niveles), así que ganar aquí es
evidencia débil.

## Definiciones, todas con datos del cierre de la señal o anteriores

- **Salto:** el cierre subió en 6 horas más de 4 veces el ATR de 14 horas medido antes de esas 6 horas.
- **J (no comprar tras un salto):** se descarta la señal si la vela de la señal tiene salto.
- **P (esperar un retroceso):** si hubo salto en alguna de las últimas 24 velas, solo se compra cuando el cierre está al
  menos 1.5 ATR por debajo del cierre más alto de esas 24 velas y la señal original sigue activa.
- **S2 / S4 (stop que sube):** el `TrailingATR` del motor. Al cierre de cada hora el stop sube a máximo de la vela menos
  2 o 4 ATR; nunca baja. El stop inicial no cambia.

## Lista cerrada: 8 versiones, más una combinación como máximo

| Base | Versiones |
|---|---|
| Tendencia actual (7 horas) | J, P |
| Impulso actual (7 horas) | J, P |
| T4 (tendencia, filtro de 200 días, hasta 7 días) | J, P, S2, S4 |

El stop que sube a 7 horas ya se midió en `bot_costs_study_result.md` y no se repite. Si en T4 pasa alguna de J o P
**y** alguna de S2 o S4, se corre una sola combinación con la mejor de cada tipo por neto entre caída máxima.

## Condición para decir que una versión mejora a su base

Todas a la vez, después de costos:

1. Neto mayor que $0 y mayor que el de su base.
2. Neto entre caída máxima mayor que el de su base.
3. Neto mayor que el de su base en las dos mitades: hasta 2019-12-31 y desde 2020-01-01 (por fecha de salida).
4. Al menos 30 operaciones, costo no mayor que la mitad del bruto y pérdida promedio menor que ganancia promedio.

Se reportan todas, pasen o no. Si una pasa en T4, solo se puede confirmar en papel con precios nuevos. Si ninguna pasa, T4
queda como está.

## Resultado (24 de diciembre de 2026, 2:40 PM)

Programa: `scripts/entry_exit_study.py`. Datos: `data/reports/entry-exit-study/`. **Ninguna de las 8 versiones pasó**, así que
no se corrió la combinación. T4 queda como está. Ideas contadas: 8, todas perdieron contra su base.

| Versión | Neto | Caída máxima | Neto/caída | Operaciones | Se paró por caer 30% |
|---|---|---|---|---|---|
| Tendencia actual | -$2,034 | $3,405 | -0.60 | 2,799 | sí |
| + J | -$2,319 | $3,272 | -0.71 | 2,740 | sí |
| + P | -$2,068 | $3,408 | -0.61 | 1,763 | sí |
| Impulso actual | $2,624 | $5,412 | 0.48 | 3,812 | sí |
| + J | $1,547 | $4,940 | 0.31 | 3,907 | sí |
| + P | $1,337 | $4,913 | 0.27 | 2,953 | sí |
| **T4** | **$28,036** | $3,064 | 9.15 | 1,169 | no |
| + J | $25,825 | $2,819 | 9.16 | 1,154 | no |
| + P | $24,662 | $2,416 | 10.21 | 999 | no |
| + S2 | $474 | $4,489 | 0.11 | 1,692 | sí |
| + S4 | $7,787 | $6,422 | 1.21 | 1,612 | no |

- No comprar tras un salto baja un poco la caída de T4, pero quita ganancia en las dos mitades.
- El stop que sube corta las ganadoras: T4 gana solo en 22% de sus operaciones, y las 266 que llegan a 7 días dejaron
  $66,506 contra -$38,471 de las 903 que tocan el stop. Con S4 solo 3 operaciones llegaron a 7 días.
- Verificado: las tres bases dieron lo mismo que en el estudio anterior y no hay posiciones encimadas en ninguna versión.
- Las versiones a 7 horas se pararon en fechas distintas, así que sus netos no cubren los mismos meses.
