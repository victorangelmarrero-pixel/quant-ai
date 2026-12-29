# IFVG (hueco invertido): ¿sale demasiado temprano?

Escrito el 25 de diciembre de 2026, **antes** de medir qué hizo el precio después de las salidas y antes de correr ninguna versión nueva.
Motivo: Victor vio muchas operaciones que salieron antes de lo que debían.

## 1. Revisión de la prueba
Un programa aparte vuelve a recorrer cada operación minuto a minuto, con las velas de `NQ-1min` (importadas por separado). Debe encontrar la
misma salida. Regla escrita: stop fijo bajo el barrido, objetivo a 2 veces el riesgo que se llena si el precio lo pasa por 1 tick, stop primero si
caen en la misma vela, y cierre a las 15:55.

## 2. Qué pasó después de cada salida
Para todas las salidas, separadas por motivo, hasta las 15:55 de ese día: cuánto más avanzó a favor, dónde estaba a las 15:55, y cuántas veces
regresó al precio de entrada. Se informan las dos direcciones del resultado. Los ejemplos se escogen con una regla fija: la ganadora que más
habría ganado esperando a las 15:55, la que más habría devuelto, y la mediana (medidas en R, entre las salidas por objetivo de largos).

## 3. Salidas más largas
Mismas entradas, stop inicial, tamaño ($200 de riesgo, MNQ enteros), costo ($2.74 por MNQ) y una operación al día. Solo cambia la salida.
Ya probadas entre las 5,400 y no se repiten: 1R, 1.5R, 2R, liquidez más cercana a 1R o más, y mitad en 1R con el resto en esa liquidez.

| Versión | Regla |
|---|---|
| 3R | objetivo a 3 veces el riesgo |
| Cierre | sin objetivo: stop inicial o 15:55 |
| Stop que sube 1R | sin objetivo: el stop va 1R por debajo del máximo de los minutos ya cerrados y nunca baja |
| Stop bajo mínimos | sin objetivo: el stop sube a cada mínimo confirmado de velas de 5 minutos (3 velas a cada lado), menos 0.01% |

Los dos stops que suben solo usan minutos ya cerrados. Largos y cortos aparte: **8 versiones, todas contadas**.

Períodos: búsqueda 2016-01-04 a 2022-07-18 y después 2022-07-19 a 2024-09-20. El segundo ya se miró con la salida de 2R, así que no es una prueba
limpia. La reserva sigue cerrada.

**Pasa** solo si cumple todo: neto mayor que el de 2R en los dos períodos; neto mayor que 0, profit factor de 1.10 o más y bruto de al menos 2 veces
el costo en los dos; y mejora diaria contra 2R en la búsqueda con p < 0.05/8 (bootstrap por bloques de 10 días, 10,000 repeticiones, semilla 0).
Si ninguna pasa, la salida de 2R se queda como está.
