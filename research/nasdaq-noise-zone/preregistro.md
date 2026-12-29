# Zona de ruido en Nasdaq con datos por minuto: prerregistro
Escrito el 24 de diciembre de 2026, antes de tener los datos. No cambia después de ver resultados. Las 2 versiones se reportan, ganen o pierdan.

## Lo que ya se sabe (esta prueba no es a ciegas)
- Estudios publicados de esta idea llegan hasta noviembre de 2026: en Nasdaq ganó después de costos, en S&P 500 dejó de ganar desde mayo de 2024.
- Nuestra prueba con velas de 30 minutos (30 ene a 27 nov 2026) ya se vio: +$60 en 159 operaciones.
Por eso, aprobar aquí solo da derecho a una prueba en vivo con dinero ficticio, nunca directo a dinero real.

## Datos
QQQ por minuto, Alpaca, sesión regular según el calendario de la bolsa, ajustado por divisiones. Hasta el 27 nov 2026: el periodo reservado (desde el 29 nov) no se descarga. SPY se corre igual, solo informativo. Orden fijo, sin elegir según el resultado:
1. Fuente SIP (todas las bolsas), desde enero de 2016, si la cuenta gratis la permite.
2. Si no, fuente IEX (una sola bolsa), desde la primera fecha completa disponible.
Un día se descarta si falta el precio en alguna decisión por más de 5 minutos. Se reporta cuántos.

## Regla
- Ruido de cada hora: promedio de los 14 días anteriores del movimiento absoluto desde la apertura hasta esa hora.
- Límite alto = max(apertura, cierre de ayer) x (1 + ruido). Límite bajo = min(apertura, cierre de ayer) x (1 - ruido).
- Decisiones cada media hora, de 10:00 a 15:30 de Nueva York, con el último precio anterior a esa hora. Se ejecuta en la apertura del minuto siguiente.
- Compra si está sobre el límite alto y el VWAP. Vende en corto si está bajo el límite bajo y el VWAP.
- Sale si pierde max(límite alto, VWAP) en compras o min(límite bajo, VWAP) en cortos, o al cierre del día. Puede darse vuelta en la misma decisión.
- $1,500 ficticios fijos por operación, sin apalancamiento ni reinversión. Una sola posición a la vez. Nada pasa la noche.

## Versiones (2 ideas en el conteo del proyecto)
- V1: tal como se publicó. Su stop se mueve y se revisa cada media hora.
- V2: igual, más un stop fijo a 1% de la entrada, revisado cada minuto (regla de Victor: toda versión lleva stop loss). Si el minuto abre más allá del stop, sale a esa apertura. Después de ese stop no vuelve a entrar hasta la siguiente decisión.

## Costos, ida y vuelta
Principal: lo mayor entre 0.02% y 2 centavos por acción (supuesto: sin comisión, 1 centavo de spread y 1 de deslizamiento). Exigente: 0.05%. El 1x es lo principal; 2x y 4x solo se muestran si una versión pasa.

## Criterio de éxito
Con SIP las ventanas son 2016-2020 y 2021-27 nov 2026. Con IEX son la primera y la segunda mitad de los días disponibles. Todo a la vez:
1. En cada ventana: 100 operaciones o más, neto mayor que $0, profit factor de 1.15 o más, ganancia promedio mayor que pérdida promedio, bruto promedio de al menos 2 veces el costo y caída máxima de $375 o menos.
2. En total: 60% o más de los años positivos y t del resultado diario de 2.24 o más (corrige por 2 versiones).
3. Neto mayor que $0 con el costo exigente de 0.05%, en total.
4. Neto mayor que $0 desde el 10 de mayo de 2024, cuando se publicó la idea.
Si pasan las dos, se elige la de menor caída máxima. Si no pasa ninguna, no se ajusta: queda como idea perdedora.
Se reporta también comprar y mantener QQQ con $1,500 y cuánto de la ganancia viene de los 14 mejores días.
Antes de añadirla al sistema: correlación diaria con las estrategias que ya corren menor de 0.3. Después, paper en vivo con precios nuevos.
