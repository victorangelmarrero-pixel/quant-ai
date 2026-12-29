# Shorts con dinero ficticio: resultado

23 de diciembre de 2026. Reglas en `docs/shorts_preregistration.md` (con la Enmienda 1). **Ninguna de las 5 versiones pasa.** La
prueba fuera de muestra (julio 2024 a noviembre 2026) no se abrió, como estaba escrito.

Julio 2015 a junio 2024, cuenta ficticia de $10,000 nueva cada año, posición de $1,500, suma de todos los años, neto después de costos.

| Base | A solo compra | B solo compra en perpetuo | C compra y short | D solo shorts |
|---|---|---|---|---|
| B1 tendencia, salida actual | -$5,528 | -$13,913 | -$22,116 | -$19,403 |
| B2 reversión, salida actual | -$3,025 | -$3,927 | -$13,982 | -$10,882 |
| B3 impulso, salida actual | -$856 | -$9,072 | -$14,373 | -$14,600 |
| B4 tendencia, 7 días | $26,258 | $19,727 | $14,882 | -$3,660 |
| B5 impulso, 7 días | $25,674 | $19,836 | $18,119 | -$3,833 |

## Las 10 ideas

| Idea | Operaciones | Shorts | Neto | Profit factor | Años positivos (de 10) | Peor caída de una cuenta | Bruto | Costos y financiación |
|---|---|---|---|---|---|---|---|---|
| B1-C | 5,963 | 2,978 | -$22,116 | 0.72 | 0 | $3,320 | $7,851 | $29,966 |
| B2-C | 1,452 | 889 | -$13,982 | 0.46 | 0 | $3,043 | -$5,991 | $7,992 |
| B3-C | 6,321 | 2,858 | -$14,373 | 0.84 | 1 | $3,496 | $19,023 | $33,376 |
| B4-C | 2,566 | 1,293 | $14,882 | 1.15 | 7 | $3,790 | $31,416 | $17,402 |
| B5-C | 2,219 | 1,068 | $18,119 | 1.20 | 7 | $3,856 | $32,739 | $15,520 |
| B1-D | 4,411 | 4,411 | -$19,403 | 0.68 | 0 | $3,115 | $3,098 | $22,478 |
| B2-D | 900 | 900 | -$10,882 | 0.37 | 0 | $2,503 | -$5,847 | $5,035 |
| B3-D | 4,000 | 4,000 | -$14,600 | 0.76 | 1 | $3,166 | $6,694 | $21,225 |
| B4-D | 1,473 | 1,473 | -$3,660 | 0.92 | 3 | $3,557 | $5,329 | $9,238 |
| B5-D | 1,235 | 1,235 | -$3,833 | 0.91 | 3 | $3,486 | $3,709 | $8,000 |

## Condiciones que no cumplió cada una

- B1: net, shorts_alone, consistency, drawdown, cost
- B2: net, shorts_alone, consistency, loss_smaller_than_win, drawdown, cost
- B3: net, shorts_alone, consistency, drawdown, cost
- B4: net, shorts_alone, cost
- B5: net, shorts_alone

## Solo shorts, por año

| Base | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 |
|---|---|---|---|---|---|---|---|---|---|---|
| B1 | -$381 | -$1,252 | -$544 | -$1,688 | -$2,074 | -$2,277 | -$2,491 | -$2,814 | -$3,010 | -$2,873 |
| B2 | -$170 | -$384 | -$1,775 | -$909 | -$895 | -$1,273 | -$2,471 | -$976 | -$1,088 | -$941 |
| B3 | -$191 | -$904 | -$1,203 | $265 | -$1,867 | -$2,803 | -$1,076 | -$2,670 | -$2,995 | -$1,155 |
| B4 | $124 | -$290 | -$1,210 | $4,214 | -$1,228 | -$1,222 | -$1,638 | $1,965 | -$3,007 | -$1,368 |
| B5 | -$34 | -$831 | -$1,437 | $4,330 | -$1,559 | -$2,024 | -$2,694 | $2,828 | -$2,841 | $429 |

## Con otros costos (operaciones cerradas; no decide)

| Idea | Costo principal | Comisión publicada por Robinhood | Subida brusca | Financiación x5 |
|---|---|---|---|---|
| B1-C | -$22,116 | -$8,860 | -$23,937 | -$24,157 |
| B2-C | -$13,982 | -$10,441 | -$16,420 | -$14,467 |
| B3-C | -$14,353 | $364 | -$16,651 | -$17,038 |
| B4-C | $14,014 | $20,569 | $6,701 | $2,667 |
| B5-C | $17,220 | $22,896 | $11,414 | $5,594 |
| B1-D | -$19,380 | -$9,432 | -$22,255 | -$20,859 |
| B2-D | -$10,882 | -$8,650 | -$13,384 | -$11,180 |
| B3-D | -$14,531 | -$5,170 | -$17,827 | -$16,221 |
| B4-D | -$3,909 | -$399 | -$11,733 | -$9,661 |
| B5-D | -$4,291 | -$1,312 | -$10,685 | -$9,811 |

Con el cargo de $0.01 por moneda (interpretación sin confirmar), todas las C y D pierden.

## Comprobaciones

56,757 operaciones en los 200 registros: 0 superpuestas en la misma moneda, máximo 4 abiertas, bruto menos costos menos financiación
da el neto en todas, y ninguna liquidación. La suite completa del proyecto pasa.

## Límites

- Precios de compra simple como aproximación de un perpetuo; spread y deslizamiento supuestos.
- Las 7 monedas se eligieron hoy, y son de las que sobrevivieron. Eso favorece a la compra y perjudica al short.
- El freno del 30% detuvo cuentas en varios años y también evita ver qué habrían hecho después.
- Los resultados positivos de A en B4 y B5 no son un hallazgo nuevo: son T1 y M1 del shadow log, cuya versión elegida (M2) falló
  después, de julio 2024 a noviembre 2026.
- Falla esta señal de bajada con estas salidas y costos. No dice nada de otras señales.
