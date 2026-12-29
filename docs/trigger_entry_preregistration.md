# ¿Mirar cada hora o actuar en el momento?: prerregistro

Escrito el 24 de diciembre de 2026, antes de bajar los precios que faltan y antes de correr nada. Lo pidió Victor: que el bot
vigile el precio y compre cuando se cumplan las condiciones, no cuando toque la hora. Dinero ficticio. Las pruebas vivas no
cambian. Cuenta como **una idea nueva** (vigilar cada 5 minutos) probada en 4 reglas.

## Qué se compara

Mismas reglas, monedas (BTC, ETH, SOL, XRP, DOGE, ADA, LINK), $10,000 y $1,500 por compra, costo de 0.24% ida y vuelta, una
posición por moneda, stop loss y límites de riesgo. Cuatro reglas: tendencia, impulso y regreso al promedio (número 1, stop fijo, 7
horas) y T4 (promedio de 200 días, 7 días).

| Versión | Cuándo mira las condiciones de entrada y de salida |
|---|---|
| **Hora** | al cerrar cada hora en punto, como hoy |
| **Momento** | cada 5 minutos |

"Momento" usa las últimas horas completas contadas hacia atrás desde ese instante (a las 3:10, la hora de 2:10 a 3:10). Así la
regla sigue midiendo horas enteras y solo cambia cuándo mira. Compra en la apertura de los 5 minutos siguientes. Las dos versiones
corren sobre las mismas velas de 5 minutos, y en las dos el stop se revisa en cada vela de 5 minutos. El promedio de 200 días sale
de las horas en punto ya cerradas. El volumen que limita el tamaño es el de la última hora en las dos.

**La suerte de la hora:** además se corre la versión de una hora mirando siempre al minuto 5, 10, 15... 55 en vez de al 0. Si los
12 relojes dan resultados muy distintos, la hora en punto es en parte suerte, como dice Victor.

## Datos

Velas de 5 minutos de Coinbase, del 2021-01-01 al 2024-06-30. Las de diciembre de 2023 en adelante ya estaban guardadas; las
anteriores se bajan gratis con el mismo programa del proyecto. Una moneda entra cuando tiene datos. Desde julio de 2024 no se
abre. No se rellenan huecos. Una cuenta nueva cada trimestre (14), para que una cuenta parada por pérdidas no tape el resto.
Primeras compras desde el 15 de enero de 2021, para calentar los indicadores.

## Cómo se decide

Se suma el neto de los 14 trimestres. **Momento es mejor** en una regla si:

1. gana más neto que Hora, y el intervalo de 95% de la diferencia (remuestreando trimestres) queda sobre cero;
2. su peor caída dentro de un trimestre no es mayor;
3. gana más que los 12 relojes de una hora.

La idea **pasa** si es mejor en al menos 3 de las 4 reglas y en ninguna es peor con el mismo criterio al revés. Si pierde dinero en las
dos versiones, se dice: perder menos no es ganar. También se reporta costo, número de operaciones y precio de entrada.

Límites: 5 minutos no es "al instante"; el deslizamiento es supuesto y puede ser mayor al comprar en pleno salto.

## Resultado (24 de diciembre de 2026, corrido una vez, reglas sin cambios)

**No pasa.** Vigilar cada 5 minutos no fue mejor en ninguna de las 4 reglas y fue claramente peor en regreso al promedio.
Neto después de 0.24% ida y vuelta, 14 trimestres con cuenta nueva cada uno:

| Regla | Cada hora | En el momento | Diferencia, intervalo 95% | Los 12 minutos posibles | Operaciones |
|---|---|---|---|---|---|
| Tendencia | -$6,393 | -$7,605 | -$3,499 a +$913 | -$8,728 a -$6,122 | 2,299 / 2,710 |
| Impulso | -$6,964 | -$8,605 | -$4,066 a +$1,119 | -$9,681 a -$5,764 | 2,482 / 2,868 |
| Regreso al promedio | -$887 | -$4,625 | -$5,784 a -$1,697 | -$3,110 a -$809 | 433 / 973 |
| T4 | +$3,976 | +$3,508 | -$2,864 a +$2,838 | +$1,240 a +$4,464 | 540 / 625 |

- La suma de las 4 pasó de -$10,267 a -$17,327, con 1,422 operaciones más y $4,796 más en costos.
- El minuto en que se mira cambia el resultado: hay suerte. T4 fue la única con ganancia en los 12 minutos.
- La peor caída trimestral también fue mayor en el momento, en las 4 reglas.
- 76,637 operaciones en las 728 corridas, 0 superpuestas, máximo 4 posiciones a la vez.
- Límites: son fechas del diseño, ya miradas; XRP tiene pocas velas porque Coinbase no la negoció en gran parte del período.
