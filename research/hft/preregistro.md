# HFT: reglas escritas antes de correr (25 dic 2026, 7:10 PM PR)

Pregunta: ¿queda algo después de costos en operaciones de segundos, con una cuenta y una conexión normales?
Nadie ha visto resultados de estas reglas al escribir esto. Solo se miró 1 minuto de QQQ (10 nov 2026) y un precio suelto de cada moneda, para comprobar el formato.

## Datos
- QQQ, cotizaciones y operaciones una por una (SIP por Alpaca, gratis). Dos ratos por día: 10:30-11:00 y 14:00-14:30 de Nueva York.
  - Diseño: 10 días, 2 al 13 de noviembre de 2026.
  - Reserva: 20 días hábiles, 1 al 28 de octubre de 2026. Se abre una sola vez y solo para versiones que pasen el diseño.
  - Nada desde el 28 de noviembre de 2026.
- Monedas (BTC, ETH, SOL, XRP, DOGE, LINK, LTC) en Coinbase: mejor compra y venta grabadas en vivo cada segundo más cada operación. Es una grabación corta en día feriado: sirve para medir, no para declarar ganadora.

## Costos
- QQQ: se compra al precio de venta y se vende al de compra (el diferencial real de cada momento). Cargo SEC $20.60 por millón en ventas. TAF $0.000195 por acción vendida. Sin comisión ni reembolsos. 2 acciones por operación (cerca de $1,350).
- Monedas: comisión Binance.US publicada (0% con orden límite, 0.02% con orden de mercado), y aparte la de Coinbase para cuenta pequeña (0.60% y 1.20%). Ojo: precios de Coinbase con comisión de Binance.US es una suposición favorable.

## Retraso
100 ms entre ver algo y que la orden llegue; también para cancelar. Se reportan 0 y 10 ms solo como diagnóstico, no son candidatas.

## Idea 1: desbalance del libro (QQQ), 3 versiones
Desbalance = (tamaño compra - tamaño venta) / (suma), en la mejor cotización. Si es >= 0.8 compra; si es <= -0.8 vende en corto. Entra a mercado tras el retraso, sale a mercado a los 1, 10 o 60 segundos (más el retraso). Una sola posición a la vez.

## Idea 2: hacer mercado (QQQ), 2 versiones
- A: sin posición, pone compra y venta al mejor precio. Con posición, solo deja la orden que la cierra. Si no cierra en 60 s, sale a mercado. Si el mejor precio cambia, cancela y vuelve a poner.
- B: igual, pero no pone compra si el desbalance es <= -0.5 ni venta si es >= 0.5.
- Cola: la orden entra detrás de todo el tamaño visible en la bolsa que muestra el mejor precio. Solo avanza con operaciones de esa misma bolsa a ese precio, o si el tamaño visible baja de lo que tenía delante. Se llena cuando la cola se acaba, o si hay una operación en bolsa a un precio peor que el suyo. Operaciones fuera de bolsa no cuentan.
- Diagnóstico: primero de la cola siempre.

## Idea 2 en monedas, las mismas 2 versiones por moneda
Mismas reglas, con $1,500 por orden, cola igual al tamaño visible, y 100 ms de retraso.

## Criterio (por versión, retraso 100 ms)
1. Diseño: ganancia neta promedio por operación > 0 con estadística t por día > 2, y costo menor que la mitad del bruto.
2. Reserva: lo mismo, una sola vez.
Si ninguna pasa el diseño, la reserva no se abre y no se construye el bot en vivo.
Se cuentan 5 versiones en QQQ y 14 en monedas (2 por 7). Verificar que no hay posiciones superpuestas.

## Enmienda 1 (7:15 PM, antes de ver monedas de esos días; ya vistos los resultados de diseño de QQQ)
Medida extra, no es una versión nueva: con las operaciones de Coinbase del 2 al 13 de noviembre (14:00-15:00 de Nueva York), cuánto gana en promedio quien puso la orden límite, 1, 10 y 60 segundos después de llenarse, sin comisión. El precio medio se estima con el último precio de cada lado. Sirve porque no depende de nuestro simulador ni de grabar cada segundo. Si es negativo con comisión 0%, hacer mercado no deja espacio ahí.
