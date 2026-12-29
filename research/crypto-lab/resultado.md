# Laboratorio con monedas: resultado

25 de diciembre de 2026. Dinero ficticio. Reglas escritas antes en `preregistro.md`; la elegida quedó en `elegida.md` antes de bajar los precios de confirmación.

**De 94,320 combinaciones, una se escogió con las reglas escritas y pasó la confirmación. No está demostrada: queda como candidata para probar en vivo con dinero ficticio.**

## La elegida: "calma y ruptura"
Compra cuando el precio estuvo muy quieto (bandas de 3 días entre el 20% más estrecho de los últimos 90 días), rompe el máximo de 3 días y está sobre su promedio de 50 días. Stop fijo de 2 ATR. Vende a los 7 días si el stop no saltó. $1,500 por operación, las 7 monedas de T4.

| Neto después de costos | 2015 a junio 2024 (para escoger) | Julio 2024 a 27 nov 2026 (una sola vez) |
|---|---|---|
| Neto a 0.24% | $19,079 | **$2,652** |
| Mismo dinero promedio en las monedas | $5,077 | $293 |
| Operaciones | 472 | 236 |
| Profit factor | 2.70 | 1.47 |
| Caída máxima | $1,328 | $1,940 |
| Años positivos | 10 de 10 | 3 de 3 (2026: $134) |
| Aciertos | 26% | 18% |
| Ganancia y pérdida promedio | $246 y $32 | $192 y $29 |
| Costos entre bruto | 8% | 24% |
| Neto a 1.55% (promedio de 3 casas) | $9,916 | -$2,053 |
| Neto a 2.20% (Robinhood) | $5,369 | -$3,710 |

## Controles contra trampa
| Control | Resultado | |
|---|---|---|
| Caminar hacia adelante, 2018 a junio 2024 | $8,163 contra $3,589 del mismo dinero; 6 de 7 tramos | cumple |
| PBO (0.20 o menos) | 0.13 | cumple |
| 59 mercados barajados | nota real 1.58; barajados, promedio 1.15 y máximo 1.54; p 0.017 | cumple |
| Vecinas con neto positivo | 100% | cumple |
| Reality Check contra el mismo dinero (menor de 0.05) | 0.056 | **no llega** |
| Deflated Sharpe con todas las pruebas (0.95 o más) | casi 0 | **no llega** |

## Qué la hace frágil
- En la confirmación, sin sus 5 mejores operaciones de 236 queda en $0. Intervalo del 95%: -$1,990 a $8,082. La probabilidad de $0 o menos es 16%.
- Rindió menos que en los años para escoger y 2026 casi no ganó.
- En 101 monedas que no se usaron para escoger, incluidas retiradas: 643 operaciones, +$3,489 a 0.24%, -$3,732 a 1.04%. La ventaja fuera de las 7 es pequeña.
- Julio de 2024 a noviembre de 2026 no es limpio: ya se había usado con otras reglas. Ahora también queda usado para esta. Solo precios nuevos la confirman.
- Caminar hacia adelante escogió otras combinaciones, casi todas de la misma familia. Mide el método de escoger, no esta regla exacta.

## Otras cosas aprendidas
- El 61% de las combinaciones ganó algo. Con monedas que subieron tanto, ganar no prueba nada.
- La mejor combinación de cada mercado barajado mostró una ganancia típica de $23,765: eso es lo que "gana" la suerte sola cuando se busca entre miles.
- Rango de apertura con monedas: 12% ganó algo y 0 de 5,040 fueron elegibles. No sirve aquí.
- T4: $26,004 con XRP completo, caída $1,866. 1,009 elegibles tienen mejor nota suavizada, pero T4 está en una zona donde casi todas ganan. En los barajados, 7% igualó su nota. En otras monedas perdió $4,261. La nueva no la reemplaza (gana menos en los mismos años) y se mueve distinto: correlación semanal 0.49.
- La mejor nota de todas (ruptura de 7 días, stop de 12 ATR, objetivo de 6 veces el riesgo) dio $34,676, pero se parece a T4 (0.68) y por eso no se corrió después de junio de 2024.

## Comprobaciones
- El simulador rápido repite las 962 operaciones de T4 al centavo.
- La elegida se reescribió aparte y se corrió en el motor real: mismas 472 y 236 operaciones, mismo neto. 0 posiciones encimadas.
- Ejemplo bueno: ADA, comprada el 7 nov 2024 a $0.3716, vendida el 14 a $0.5778, +$820. Malo: SOL, comprada el 21 nov 2024 a $254.89, vendida por stop el 24 a $245.44, -$59.
- Costo supuesto: comisión de Binance.US verificada; spread y deslizamiento son supuestos.

## Conteo
94,320 más unas 500 anteriores. Todas están en `todas-las-combinaciones.parquet`, también las perdedoras.
