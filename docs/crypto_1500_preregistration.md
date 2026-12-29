# Prueba en papel de $1,500 por operación con costo de Binance.US: prerregistro

Escrito el 22 de diciembre de 2026, antes de encenderla y antes de ver ningún resultado de esta configuración.
Solo dinero ficticio. No se conecta a ningún exchange para operar ni autoriza dinero real. Cuenta como **una
configuración más probada**, gane o pierda.

## Qué pidió Victor (22 de diciembre)

Correr la prueba con $1,500, con el costo de un exchange que no cobre tanto, y que las pérdidas sean más
pequeñas que las ganancias. Se lee como $1,500 ficticios por operación, aparte y al mismo tiempo que
`crypto-multi`, que no cambia.

## Reglas

- Mercado `crypto-1500`. Las mismas 13 versiones de `crypto-multi` (12 que operan y `validated`, que nunca
  opera). Una cuenta ficticia de $10,000 por versión.
- 15% del capital inicial por operación, con tope de 15% del capital que quede: $1,500, algo menos si la cuenta
  pierde o si otro límite del motor de riesgo lo recorta.
- BTC, ETH, SOL, XRP, DOGE, ADA y LINK contra USD. **LTC queda fuera**: comprar y vender $1,500 en el libro de
  LTC/USD de Binance.US costaba 104 y 99 puntos básicos en dos lecturas del 22 de diciembre.
- Velas de 1 hora de Coinbase, solo compras, sin apalancamiento, máximo 7 horas. 28 días desde la hora de inicio
  que queda en `schedule.json`. Si la Mac duerme, recupera las horas al despertar y las marca como tardías.
- **Filtro nuevo:** una entrada se rechaza si lo que ganaría neto en su objetivo no es mayor que lo que perdería
  neto en su stop, ambos con costos de ida y vuelta. Limita cada entrada. No garantiza que la ganancia promedio
  supere a la pérdida promedio, porque muchas operaciones cierran por tiempo y un salto de precio puede pasar
  el stop.
- El control de spread anormal conserva la referencia de 190 puntos básicos de `crypto-multi`. Su medida sale
  del rango de las velas, no del libro de Binance.US, y con 10 puntos rechazaría señales por ruido.

## Costo principal, fijo desde el inicio

Por lado: comisión 2 puntos básicos, medio spread 5, deslizamiento 5. Ida y vuelta, 0.24%.

- La comisión se leyó en la página oficial de Binance.US el 22 de diciembre (ver
  `docs/bot_costs_study_preregistration.md`). Falta confirmar que aplique igual por API.
- Spread y deslizamiento son supuestos. Dos lecturas del libro ese día, para $1,500 ida y vuelta y sin comisión,
  dieron de 1.5 a 11.5 puntos básicos en las 7 monedas, contra 20 supuestos. No garantiza otros momentos.
- Precios y volumen vienen de Coinbase. Binance.US negocia menos, así que el límite por volumen no lo refleja.
- Todas las operaciones usan este costo supuesto, no cotizaciones en vivo.

Al reportar, las **mismas operaciones** se recalculan con el promedio de tres exchanges (1.55%) y con Robinhood
(2.20%). Es referencia y no decide. Con esos costos el bot habría tomado menos operaciones.

## Qué se reporta y criterio

Por versión: operaciones, bruto, costos, neto, profit factor, aciertos, ganancia promedio, pérdida promedio,
caída máxima, horas tardías y comparación con comprar y mantener las 7 monedas por igual. Se reportan las 13.

Una versión **pasa a otra prueba más larga** solo si, después del costo principal: neto mayor que $0, profit
factor mayor que 1, al menos 30 operaciones, ganancia promedio mayor que la pérdida promedio y costo no mayor
que la mitad de su ganancia bruta. Con menos de 30 operaciones el resultado es "no concluyente". Con 12
versiones parecidas en 28 días, que pase una sola es evidencia débil. Nada de esto autoriza dinero real.
No se cambian reglas ni costos durante la prueba.
