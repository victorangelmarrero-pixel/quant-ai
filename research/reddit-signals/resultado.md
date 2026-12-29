# Señales de Reddit: resultado (25 dic 2026)

11 versiones contadas, 0 pasaron. Reglas en preregistro.md, programa en codigo.py, todas las operaciones en los CSV.
$1,500 por operación (futuros: 1 MNQ), máximo 6 posiciones a la vez, una por instrumento. Se verificó en los 13 registros que no hay posiciones superpuestas en el mismo instrumento.

## 2021-2023 (para escoger)
| Mercado | Versión | Operaciones | Antes de costos | Costos | Neto | Factor de ganancia | Caída máxima | Años positivos |
|---|---|---|---|---|---|---|---|---|
| Acciones | comprar, 1 día | 1,682 | -$7,580 | $7,832 | -$15,413 | 0.73 | $16,632 | 0 de 3 |
| Acciones | comprar, 5 días | 799 | $265 | $3,797 | -$3,532 | 0.93 | $10,492 | 0 de 3 |
| Acciones | corto, 1 día | 1,682 | $8,393 | $9,906 | -$1,514 | 0.97 | $9,292 | 1 de 3 |
| Acciones | corto, 5 días (elegida) | 781 | $12,417 | $9,234 | $3,183 | 1.07 | $6,598 | 1 de 3 |
| Memecoins | comprar, 24 horas | 71 | $784 | $1,108 | -$324 (+$528 con costo 0.24%) | 0.91 | $2,152 | 1 de 3 |
| Memecoins | comprar, 5 días | 48 | -$1,194 | $749 | -$1,942 (-$1,366 con costo 0.24%) | 0.61 | $3,357 | 1 de 3 |
| Micro Nasdaq | comprar, 1 día | 157 | -$4,051 | $392 | -$4,443 | 0.82 | $8,689 | 1 de 3 |
| Micro Nasdaq | comprar, 5 días | 86 | -$5,197 | $215 | -$5,412 | 0.83 | $11,369 | 1 de 3 |
| Micro Nasdaq | corto, 1 día (elegida) | 157 | $2,697 | $392 | $2,304 | 1.11 | $3,568 | 1 de 3 |
| Micro Nasdaq | corto, 5 días | 79 | $2,422 | $198 | $2,225 | 1.09 | $6,174 | 1 de 3 |

## 2024-2025 (una sola vez)
| Mercado | Versión | Operaciones | Antes de costos | Costos | Neto | Factor de ganancia | Caída máxima | Años positivos |
|---|---|---|---|---|---|---|---|---|
| Acciones | corto, 5 días | 576 | $1,152 | $6,664 | -$5,512 | 0.85 | $10,765 | 0 de 2 |
| Micro Nasdaq | corto, 1 día | 98 | -$2,046 | $245 | -$2,291 | 0.87 | $4,677 | 0 de 2 |
| Opciones | put, 5 días (desde feb 2024) | 536 | -$33,609 | $28,557 | -$62,166 | 0.73 | $81,185 | 0 de 2 |
| Memecoins | no se abrió: ninguna versión ganó en 2021-2023 | | | | | | | |

La pérdida de opciones supera una cuenta de $10,000: en la práctica se habría quedado sin dinero mucho antes. La prueba siguió contando sin parar porque la regla no tenía freno de cuenta.

## Límites
- Las menciones son por día, no por minuto. No prueba que reaccionar en minutos no sirva.
- Se cuentan menciones, no si hablan bien o mal, ni el contenido de un rumor.
- Memecoins: solo DOGE, SHIB, PEPE, BONK y WIF tienen precio en Coinbase, y varias desde fechas tardías. SAFEMOON, HAWK, HEGE, VINU y CUMMIES no están, así que faltan justo las que murieron. Con pocas operaciones no se puede saber mucho.
- Nasdaq usa el movimiento de QQQ, no el precio real de MNQ. Los costos de acciones, préstamo, opciones y MNQ son supuestos.
- Opciones: vencimiento desde el primer viernes a 14 días; si ese viernes no tenía operaciones se probó el siguiente, hasta 4 semanas más (detalle fijado al programarlo, antes de ver resultados). En 17 de 536 la salida usó un precio anterior al último día.
- "Años positivos" agrupa por fecha de entrada; las entradas de los primeros días de 2024 van con el diseño y no se cuentan como año.

Datos de menciones: YoloStocks (https://yolostocks.live), CC BY 4.0.

## Dato aparte (comparación con días al azar)
Vender en corto tras un salto de menciones perdió menos que hacerlo en días al azar con las mismas acciones, ya dentro de la lista: mejor que 98.7% de 1,000 repeticiones en 2021-2023 (azar: -$4,481) y que todas en 2024-2025 (azar: -$13,951). La señal dice algo (después del salto la acción suele ir peor que en otros días), pero no alcanza para pagar los costos. La versión con días elegibles se añadió después de ver el resultado, para corregir la comparación original; no cambia el veredicto.
