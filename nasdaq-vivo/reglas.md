# Zona de ruido en Nasdaq, en vivo con la cuenta Paper de Alpaca (dinero ficticio)
Escrito el 24 de diciembre de 2026, antes de la primera orden. Apagado hasta que Victor diga que sí.

## Qué hace
Es la versión V2 de `../nasdaq-minuto/preregistro.md`, sin cambios de regla.
- Solo QQQ, una posición a la vez, $1,500 por operación, sin apalancamiento. Compra o apuesta a la baja.
- Decide cada media hora, de 10:00 AM a 3:30 PM de Nueva York. Entra si el precio se salió de su zona normal y sale si vuelve.
- Cada posición lleva su stop de 1% puesto en Alpaca. Tras un stop espera a la próxima media hora.
- Cierra todo 30 segundos antes del cierre. No hay freno de cuenta, como pidió Victor para dinero ficticio.

## Para qué sirve
Mide a qué precio se llena cada orden, comparado con el precio de compra y venta de ese momento, y compara cada operación con la revisión del sábado. La revisión del sábado sigue siendo la que decide si la regla pasa (`../nasdaq-minuto/paper-reglas.md`). Esta versión no cambia ese criterio.

## Diferencias inevitables con la revisión del sábado
- La cuenta gratis da en vivo solo los precios de una bolsa (IEX, cerca de 3% del volumen). Los de todas las bolsas llegan 15 minutos tarde. El programa junta ambos, así que alguna decisión muy justa puede salir distinta.
- Solo compra acciones enteras: 2 acciones, unos $1,360. Por eso las ganancias y pérdidas salen un poco más pequeñas.
- El stop se calcula con el precio de compra o venta justo antes de entrar.
- La cuenta Paper no simula el atraso real, comisiones reguladoras ni el costo de prestar acciones. Un resultado bueno aquí no garantiza el mismo precio con dinero real.
- Si la Mac duerme o no tiene internet, se pierde esa decisión. El stop sigue en Alpaca durante el día. Si la Mac está apagada al cierre, la posición queda abierta sin stop hasta que el programa vuelva y la cierre.

## Seguridad
- La dirección de Paper está fija en el programa. Se niega a operar si la clave no empieza por PK o la cuenta no empieza por PA.
- Si la cuenta no coincide con lo anotado, se detiene, escribe `datos/DETENIDO.txt` y no toca nada más. El stop puesto en Alpaca vale solo ese día.
- Las claves viven en el llavero de la Mac, nunca en archivos ni en el chat.

## Costo medido antes de empezar (informativo)
Con el mejor precio real de compra y venta 3 segundos después de cada señal, en las 536 operaciones de mayo de 2024 a noviembre de 2026: 1.1 puntos básicos ida y vuelta, unos 17 centavos por operación de $1,500. Los stops se supusieron 1 punto básico peores. No incluye comisiones reguladoras. Neto con esos precios: $374.32, contra $301.60 con el costo supuesto en el estudio. No cambia ninguna regla.
