# Tendencia de 200 días en Bitcoin, en vivo y con stop loss: prerregistro

Escrito el 22 de diciembre de 2026, antes de programarla, antes de encenderla y antes de ver ningún resultado de
la versión con stop. Solo dinero ficticio. Victor la pidió como respaldo, con $1,500 y con stop loss. Se corren
dos cuentas separadas. La original ya estaba contada en `STRATEGY_REGISTRY.md`. **La del stop es una idea nueva
más**, gane o pierda.

## Reglas

**`trend200`**, la de `docs/btc_trend_preregistration.md` sin cambios: al cierre diario (vela de las 23:00 UTC),
comprado si el cierre está por encima del promedio de los últimos 200 cierres diarios, en efectivo si no. Se
ejecuta en la primera apertura desde las 00:00 UTC siguientes, con el límite de 6 horas. Si falta el cierre de un
día o alguno de los 200, no se decide y sigue como estaba.

**`trend200_stop15`**, igual, más un stop loss:

- Nivel: 15% por debajo del precio de entrada, fijo, sin moverse. Es un número redondo elegido una sola vez, sin
  comparar niveles. Con $1,500 limita la pérdida planificada a unos $225 más costos.
- Se revisa en cada vela de 1 hora desde la de entrada. Si el mínimo toca el stop, vende al stop, o a la apertura
  de esa vela si abrió por debajo.
- Después de un stop espera en efectivo hasta que un cierre diario quede en el promedio o por debajo. Solo
  entonces puede volver a comprar.
- Una vela cuyo mínimo es menos de la mitad del cierre anterior se toma como dato malo: no activa el stop y queda
  anotada.

Ambas: BTC/USD al contado, precios de Coinbase, $1,500 fijos por entrada, sin reinvertir, sin apalancamiento, una
posición a la vez. Cada una empieza en efectivo y compra en su primera decisión si está por encima del promedio.

## Costos

El principal es Binance.US: por lado, comisión 2 puntos básicos, medio spread 5 y deslizamiento 5 (0.24% ida y
vuelta). Las mismas operaciones se muestran también con el promedio de tres exchanges (77.33 por lado, 1.55%) y
con Robinhood (110 por lado, 2.20%). El costo no cambia las decisiones de esta regla. Fuentes y supuestos:
`docs/bot_costs_study_preregistration.md`.

## Revisión histórica de la versión con stop, una sola vez

Antes de encenderla se corre una vez sobre la copia congelada, con las ventanas de
`docs/btc_trend_preregistration.md` y sin cargar nada desde el 29 de noviembre de 2026. Se reporta al lado de la
original con los tres costos. Las ventanas ya se habían visto con la regla original, así que es evidencia débil. El
resultado no cambia el nivel del stop ni si se enciende: Victor pidió las dos.

## En vivo

- Empieza a las 00:00 UTC del día que quede en `data/paper/btc-trend200/schedule.json`. La primera decisión es el
  cierre de ese día. Corre dos veces al día y, si la Mac duerme, recupera los días al despertar.
- Las velas aceptadas y las decisiones guardadas no se reescriben. Si al recalcular cambia algo ya guardado, la
  prueba se bloquea.
- Se evalúa **una sola vez, el 29 de noviembre de 2027 a las 21:00 UTC**. Antes solo se muestra cómo va.

**Período reservado (29 nov 2026 a 29 nov 2027).** Esta prueba corre aparte y no es la evaluación única de ese
período, que sigue pendiente con su regla y ventana originales. Pero avanza dentro de él: desde hoy se irán viendo
precios y resultados de BTC de esas fechas, y el promedio de 200 días necesita los cierres desde el 29 de
noviembre. Por eso ninguna versión nueva de BTC diseñada después de hoy puede usar ese período como limpio. Para
estas dos reglas, ya congeladas, mirarlo no permite ajustarlas.

## Criterio

Cada una pasa solo si, con el costo principal: al menos 3 operaciones cerradas, neto mayor que $0, caída máxima no
mayor que $1,500 y neto dividido entre caída máxima mejor que comprar y mantener $1,500 de BTC (si mantener pierde,
basta con que sea mayor que 0). Con menos de 3 operaciones es "no concluyente". La del stop es mejor que la original
solo si su neto es mayor y su caída máxima no es mayor. Se reportan las dos. Nada de esto autoriza dinero real.
