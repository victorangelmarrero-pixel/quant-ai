# Tendencia hasta 7 días con filtro de 200 días, con dinero ficticio: prerregistro

Escrito el 22 de diciembre de 2026, antes de encenderla y antes de ver ningún resultado en vivo. Solo dinero ficticio: el
programa no tiene conexión para operar. Victor pidió el 24 de diciembre de 2026 correr
la prueba de 200 días con las otras monedas; la hora de inicio queda en `schedule.json`.

## De dónde sale

Es la versión T4 de `docs/shadow_log_algorithm_preregistration.md`, sin cambiarle nada a la regla. La elegida allí fue M2 y
no pasó por su caída. T4 se escoge ahora, después de ver ese fallo, porque tuvo la mejor relación entre ganancia y caída del
diseño (neto $28,036, caída máxima $3,064). Es otra elección hecha mirando los mismos años, así que su resultado histórico
es optimista. T4 **no** se ha corrido de julio de 2024 a noviembre de 2026 y no se va a correr: ese tramo ya se usó.
Solo cuentan los precios nuevos. Ideas contadas hasta aquí: 8 versiones, 3 niveles de apalancamiento y 360 combinaciones.

## Reglas

- BTC, ETH, SOL, XRP, DOGE, ADA y LINK contra USD, velas de 1 hora de Coinbase. LTC queda fuera por el costo medido en
  `docs/crypto_1500_preregistration.md`. En el diseño, T4 ganó $22,105 sin contar las operaciones de LTC.
- Entra con la señal de tendencia actual, solo si el cierre está por encima del promedio de las últimas 4,800 velas de 1 hora
  (200 días). Compra en la siguiente apertura. $10,000 ficticios y $1,500 por operación (15% del capital), sin apalancamiento.
- **Stop loss en cada operación**, el mismo de hoy: 2 veces el movimiento típico (ATR) por debajo del cierre de la señal, fijo.
  Si el precio salta por debajo, vende al precio de apertura, que puede ser peor que el stop.
- Sin objetivo de ganancia. Sale por stop o a las 168 velas (7 días).
- Una posición por moneda, 4 en total, 3 operaciones nuevas por día y parada permanente si cae 30% desde su máximo.
- Costo supuesto: 0.24% ida y vuelta (Binance.US: comisión leída en su página; spread y deslizamiento supuestos).
- Al lado corren las tres carteras actuales con las mismas monedas, precios, capital y costos. No cambian las otras pruebas.
- Se guardan todas las señales: tomadas, rechazadas por los límites y descartadas por estar debajo de 200 días.
- Cada hora se recalcula desde el inicio con las velas guardadas. Si cambiaría algo ya guardado, se bloquea. Si la Mac
  duerme, recupera las horas al despertar y queda anotado cuándo se registró cada compra y venta.

## Cuándo y cómo se decide

Dura 180 días desde la hora de inicio que quede en `schedule.json` y se evalúa **una sola vez, al final**. Antes solo se
muestra cómo va. En el diseño hizo unas 11 operaciones al mes, pero pasó 22 de 108 meses sin operar: puede quedarse
semanas en efectivo y eso no es un fallo.

Pasa solo si cumple todo, después de costos:

1. Neto mayor que $0 y mayor que el de la mejor de las tres actuales. El capital final, con lo abierto, supera $10,000.
2. Caída máxima no mayor que la de esa cartera, o neto mayor que su propia caída máxima.
3. Al menos 30 operaciones cerradas. Con menos, el resultado es "no concluyente".
4. Pérdida promedio menor que la ganancia promedio.
5. Costos no mayores que la mitad de la ganancia bruta.
6. Neto mayor que tener el mismo dinero promedio repartido en esas monedas, sin algoritmo y antes de costos.

También se informa: profit factor, meses positivos, costos de 1.55% y 2.20% sobre las mismas operaciones, y la correlación
diaria con `btc-trend200`, que también usa un promedio de 200 días. Las reglas no se cambian durante la prueba. Si pasa, se
conversa con Victor el siguiente paso. No autoriza dinero real ni apalancamiento.

## Ensayo del programa (22 de diciembre de 2026, antes de encender)

Con datos del diseño, del 2 de enero al 30 de junio de 2024 y 11 corridas seguidas: el resultado de T4 es idéntico al del
estudio en las mismas fechas y monedas (141 operaciones). El ensayo solo revisa el programa; esas fechas ya eran del diseño.
En ellas T4 ganó $727, las tres actuales perdieron ($381 a $1,345) y T4 **no habría pasado**: su caída de $1,589 supera
la condición 2. Las reglas no se cambian por eso.
