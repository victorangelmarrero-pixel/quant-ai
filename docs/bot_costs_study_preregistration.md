# Estudio del bot cripto con y sin costos: prerregistro

Escrito el 22 de diciembre de 2026, antes de correr el estudio y antes de ver resultados.
Solo mide el bot actual. No optimiza, no elige una versión nueva y no cambia la prueba en vivo.

## Qué se prueba

Las 13 versiones de `crypto-multi` (12 que operan y `validated`, que nunca opera), con el mismo código de
la prueba en vivo (`phase7.engine._portfolio`): 8 monedas, velas de 1 hora, solo compras, sin
apalancamiento, máximo 7 horas, una posición por moneda, máximo 4 abiertas y 3 entradas por día, 20% de
reserva y freno definitivo al caer 30% desde el máximo. Se reportan las 13, ganen o pierdan.

Tamaño pedido por Victor: $1,500 ficticios por operación. El código apuesta 15% del capital inicial, con
tope de 15% del capital que quede, así que la cuenta es de $10,000 y la apuesta baja de $1,500 si la
cuenta pierde. También se corre la cuenta de $100 (con costos) para ver si el tamaño cambia el resultado.

## Datos

Copia congelada de Coinbase `data/snapshots/coinbase-phase6d`, cada moneda desde su primera vela guardada
(BTC desde julio de 2015) hasta el 29 de noviembre de 2026, 21:00 UTC. El período reservado, desde esa
hora, no se carga. Se quita una vela solo si su precio de apertura es menos de la mitad o más del doble
tanto del cierre anterior como de la apertura siguiente (precio imposible). No se rellenan huecos.

## Cuentas

Una cuenta nueva por cada año calendario (2015 y 2026 incompletos), con 56 horas previas para los
indicadores, como en vivo. Así el freno del 30% de un año no apaga los siguientes. Es la medida principal.
El total es la suma de los años, sin reinvertir.

## Costos, fijados antes de ver resultados

Ampliado el mismo día, sin haber visto resultados (solo se comprobó que el programa corre), porque Victor
pidió probar también un exchange más barato. Comisiones de quien toma precio, cuenta pequeña, leídas el 22
de diciembre de 2026 en las páginas oficiales. Por lado, en puntos básicos (100 = 1%):

| Escenario | Comisión | Medio spread | Deslizamiento | Ida y vuelta |
|---|---|---|---|---|
| Cero | 0 | 0 | 0 | 0% |
| Binance.US | 2 | 5 | 5 | 0.24% |
| Promedio de exchanges | 67.33 | 5 | 5 | 1.55% |
| Robinhood (el bot actual) | 0 | 95 | 15 | 2.20% |

- Binance.US 0.02%, Kraken Pro 0.80% y Gemini 1.20%: el promedio es 0.6733% por lado. La página oficial de
  Coinbase no se pudo leer y Bitstamp llegó vacía, así que no entran.
- Binance.US publica a Puerto Rico entre sus regiones aceptadas (4 de noviembre de 2026).
- Medio spread y deslizamiento son supuestos. Comprar y vender $1,500 en el libro público de Binance.US ese
  día costaba de 1 a 13 puntos básicos ida y vuelta en los pares con USDT y de 2 a 10 en los de USD, salvo
  LTC/USD, que costaba 104. Un solo momento no garantiza lo mismo en otros días ni en el pasado.

## Mediciones

- **A. El bot corrido con cada costo.** El filtro del bot descarta señales cuyo costo pesa demasiado, así que
  con costos menores hace más operaciones.
- **B. Las mismas operaciones del bot con costo de Robinhood, sin cobrar el costo.**
- Fuera de Robinhood, el control de spread anormal conserva la referencia real de 190 puntos básicos: con un
  spread supuesto casi nulo rechazaría casi todo y ya no se estaría midiendo el mismo bot.

## Qué se reporta por versión

Operaciones, bruto, costos, neto, profit factor, porcentaje de aciertos, ganancia promedio, pérdida
promedio, caída máxima (la peor de los años), años positivos, bruto promedio por operación contra el costo
ida y vuelta, y entradas recortadas por volumen. Una posición abierta al cierre del año se valora a mercado.

## Criterio, fijado antes

- **Gana de verdad:** neto mayor que $0 en ese escenario de costo, profit factor mayor que 1, al menos 30 operaciones y más de la
  mitad de los años con operaciones en positivo.
- **Tiene ventaja antes de costos:** lo mismo, medido con costo cero.
- **Ventaja frágil:** el costo ida y vuelta supera la mitad del bruto promedio por operación.
- Con 12 versiones parecidas, que pase una sola es evidencia débil.

## Verificación

Antes de reportar se comprueba en todos los registros que ninguna operación de una moneda empieza antes de
que termine la anterior de esa cuenta, que nunca hay más de 4 abiertas, que ninguna dura más de lo
permitido y que bruto menos costos da el neto. Se muestra un ejemplo real.
