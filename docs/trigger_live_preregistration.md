# Vigilar y comprar en el momento, con dinero ficticio: prerregistro

Escrito el 24 de diciembre de 2026, sin haber visto el resultado de `trigger_entry_preregistration.md`. **Preparada, no encendida.**
Encenderla necesita el sí de Victor. Va aparte de las pruebas vivas y no las cambia. Es la misma idea nueva de ese estudio (no
cuenta dos veces), ahora con precios nuevos.

## Qué hace

- Vigila BTC, ETH, SOL, XRP, DOGE, ADA y LINK en Coinbase. Unos 20 segundos después de cerrar cada vela de 5 minutos revisa si se
  cumplen las condiciones de cada regla: tendencia, impulso, regreso al promedio y T4 (sobre el promedio de 200 días).
- **Anota en el momento** en `alerts.jsonl`: hora en que se cumplió, hora en que la vio, precio de la señal, precio que vio al
  detectarla y el valor de cada condición. Anota cuando empieza a cumplirse y cuando deja de cumplirse.
- La cartera "momento" compra en la apertura de los 5 minutos que siguen a la señal. Al lado, la misma regla mirando solo al
  cerrar la hora, con las mismas velas. Son 8 carteras de $10,000 ficticios (4 reglas por 2 formas).
- $1,500 por compra, 0.24% ida y vuelta supuesto, stop loss en cada compra, una posición por moneda, 4 en total, 3 compras por
  día, parada si cae 30%. Sin apalancamiento. Mismas salidas que hoy (7 horas, o 7 días en T4).
- Las carteras se recalculan una vez por hora con las velas guardadas, que no se cambian. El precio y la hora de compra salen de la
  vela, no de cuándo se hizo la cuenta. Si cambiaría algo ya guardado, se bloquea.
- Si la Mac duerme, recupera las velas y marca esas alertas como tardías.
- La diferencia entre el precio visto y el supuesto se reporta: dice si el costo de 0.24% se queda corto.

## Cuándo se decide

Dura 28 días y se evalúa una sola vez, al final. "Momento" pasa si la suma de sus 4 carteras termina con ganancia, gana más que la
suma de las 4 de cada hora, gana en al menos 3 de las 4 reglas y su peor caída no es mayor en la suma de las carteras. Con menos de
30 operaciones en total no se concluye. 28 días son un indicio, no una prueba. No autoriza dinero real.
