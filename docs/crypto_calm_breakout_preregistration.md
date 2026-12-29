# Calma y ruptura, con dinero ficticio: prerregistro

Escrito el 25 de diciembre de 2026, antes de encenderla. Victor aprobó ese día prenderla al lado de T4. El programa no tiene conexión
para operar. La hora de inicio queda en `schedule.json`.

## De dónde sale
Es la candidata B del laboratorio con monedas (94,320 combinaciones), sin cambiarle nada. Resultado completo:
`laboratorio-monedas/resultado.md` en la biblioteca del proyecto. Para escoger, 2015 a junio de 2024: $19,079, caída $1,328. Confirmación
única, julio de 2024 a 27 de noviembre de 2026: $2,652 en 236 operaciones, caída $1,940. Es frágil: sin sus 5 mejores operaciones ese tramo
queda en $0, y no llegó al Reality Check (0.056) ni al Deflated Sharpe. Los dos tramos ya están usados: solo cuentan precios nuevos.

## Reglas
- BTC, ETH, SOL, XRP, DOGE, ADA y LINK contra USD, velas de 1 hora de Coinbase.
- Compra en la apertura siguiente cuando una vela cierra y se cumplen las tres:
  1. En alguna de las 24 velas anteriores, el ancho de las bandas de 72 horas (4 desviaciones entre el promedio) estuvo entre el 20% más
     estrecho de las últimas 2,160 horas (90 días).
  2. El cierre pasa el máximo de las 72 horas anteriores.
  3. El cierre está sobre el promedio de sus últimas 1,200 horas (50 días).
- **Stop loss en cada operación**, fijo: 2 ATR de 14 horas debajo del cierre de la señal. Si el precio salta, sale a la apertura.
- Sin objetivo. Sale por stop o a las 168 velas (7 días).
- $10,000 ficticios, $1,500 por operación, una posición por moneda, 4 en total, 3 compras por día, sin apalancamiento. Usa el motor de
  siempre, con su filtro de spread anormal. Sin parada de cuenta, como pidió Victor para las pruebas nuevas: la caída solo se anota. El
  motor conserva un límite interno de 50%, al que el estudio nunca se acercó.
- Costo supuesto: 0.24% ida y vuelta (Binance.US).
- Cada hora se recalcula desde el inicio. Si cambiaría algo ya guardado, se bloquea.

## Cuándo y cómo se decide
Dura 180 días y se evalúa **una sola vez, al final**. En la confirmación hizo unas 8 operaciones al mes. Pasa solo si, después de costos:
1. Neto mayor que $0 y capital final, con lo abierto, mayor que $10,000.
2. Neto mayor que tener el mismo dinero promedio repartido en esas monedas, antes de costos.
3. Al menos 30 operaciones cerradas. Con menos, "no concluyente".
4. Pérdida promedio menor que la ganancia promedio.
5. Costos no mayores que la mitad de la ganancia bruta.

También se informa: profit factor, caída máxima, neto sin sus 5 mejores operaciones, costos de 1.55% y 2.20%, y correlación diaria con T4 en
esos mismos días. Las reglas no se cambian durante la prueba. Si pasa, se habla con Victor del siguiente paso. No autoriza dinero real.
