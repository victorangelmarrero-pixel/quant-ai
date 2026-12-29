# Ideas nuevas de day trading en Nasdaq (QQQ) y S&P 500 (SPY): prerregistro
Escrito el 22 de diciembre de 2026 antes de calcular ninguna ganancia. Hasta aquí solo se revisó la calidad de los datos. No se cambia después de ver resultados. Se reportan las 10 ideas, ganen o pierdan.

Aviso: antes de escribir esto se leyeron estudios publicados de I1 (zona de ruido) que llegan a noviembre de 2026. Para esa idea el periodo reciente NO es una prueba a ciegas.

## Datos (conector de Robinhood)
- Diarios de QQQ y SPY, 2 ene 2008 a 27 nov 2026 (4,756 días cada uno, todos reales), ajustados por divisiones, no por dividendos.
- Velas de 30 minutos, reales solo del 30 ene al 27 nov 2026 (208 días completos y uno corto). Lo anterior viene relleno con un precio repetido y se descarta.
- El periodo reservado del proyecto (desde el 29 nov 2026) no se pide ni se usa.

## Reglas comunes
$1,500 ficticios fijos por operación, sin reinvertir y sin apalancamiento. Todo se abre y se cierra el mismo día. Una sola posición a la vez por instrumento. QQQ es la prueba principal; SPY sirve para confirmar.

## Costos (ida y vuelta)
Principal: lo mayor entre 0.02% y 2 centavos por acción (supuesto: Robinhood sin comisión, 1 centavo de spread y 1 de deslizamiento). Sensibilidad: 0.01% y 0.05% fijos. No se cobra préstamo de acciones en las ventas en corto (posición intradía).

## Grupo A: ideas con 19 años de datos diarios (pueden aprobar)
- A1 Ruptura de volatilidad al alza: si el precio sube desde la apertura 0.5 veces el rango (máximo menos mínimo) de ayer, compra en ese nivel y vende al cierre.
- A2 La misma a la baja: vende en corto en apertura menos 0.5 veces el rango de ayer, cierra al cierre.
- A3 Lunes: compra en la apertura del lunes y vende al cierre.
- A4 Rebote tras caída: si abre 0.5% o más por debajo del cierre de ayer, compra en la apertura y vende al cierre.
- A5 Seguir el salto: si abre 0.5% o más por encima del cierre de ayer, compra en la apertura y vende al cierre.
- A6 Día en tendencia: si el cierre de ayer supera su promedio de 200 días, compra en la apertura y vende al cierre (en Bitcoin ya perdió).
Control, no cuenta como idea: comprar en la apertura y vender al cierre todos los días.

Ventanas: 2008-2019 y 2020-27 nov 2026. Se muestra además 2023 en adelante, informativo.

### Criterio de éxito (todo a la vez, QQQ, costo principal, en LAS DOS ventanas)
1. Al menos 100 operaciones. 2. Neto mayor que $0. 3. Profit factor neto de 1.15 o más. 4. Ganancia bruta promedio de al menos 2 veces el costo. 5. Caída máxima de $375 o menos. 6. Ganancia promedio mayor que pérdida promedio (requisito de Victor).
Además, en todo el historial: 60% o más de los años positivos, t neto de 2.4 o más (se prueban 6 ideas a la vez) y SPY con neto positivo en las dos ventanas.

## Grupo B: ideas de velas de 30 minutos (solo 10 meses, NO pueden aprobar ni descartarse aquí)
Solo dicen cómo habrían ido en 2026. Señal al cierre de una vela, ejecución a la apertura de la siguiente.
- I1 Zona de ruido, compra y corto (Zarattini, Aziz y Barbon 2024): ruido = promedio de 14 días del movimiento absoluto desde la apertura hasta esa hora. Límite alto = max(apertura, cierre de ayer) x (1+ruido); bajo = min(...) x (1-ruido). Cada media hora de 10:00 a 15:30: compra si está sobre el alto, corto si está bajo el bajo. Sale si cruza max(alto, VWAP) en compras o min(bajo, VWAP) en cortos, o al cierre. VWAP aproximado con velas de 30 minutos.
- I2 La misma, solo compras.
- I3 Última media hora: si a las 10:00 el precio está sobre el cierre de ayer, compra de 15:30 a 16:00; si está debajo, corto. No opera en días cortos.
- I4 Ruptura de apertura 3 a 1: a las 10:00 sigue la dirección de la primera media hora; stop al otro lado de ese rango; objetivo 3 veces el riesgo; si no, sale al cierre. Si una vela toca stop y objetivo, cuenta el stop.

Conteo del proyecto: 10 ideas nuevas.
