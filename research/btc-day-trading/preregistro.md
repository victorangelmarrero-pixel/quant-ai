# Day trading BTC: pre-registro (escrito 2026-12-03 04:58 UTC, antes de correr nada)

Nada de esto se cambia después de ver resultados. Un resultado malo se reporta tal cual.

## Datos y ventanas
- Coinbase BTC/USD velas de 1 hora, el mismo archivo registrado (SHA-256 ae0b0c7c…d91a9), 2015-07-08 a 2026-11-29 21:00 UTC.
- Ventanas iguales al registro del proyecto: Entrenamiento 2015-07-08 → 2022-05-10 05:00 (solo informativo), Validación 2022-05-10 05:00 → 2024-08-19 08:00, Prueba histórica 2024-08-19 08:00 → 2026-11-29 21:00. Período reservado (desde 2026-11-29 21:00) NO se usa.
- Las velas de 5 minutos solo cubren desde 2023-11, así que no se usan (no cubren las ventanas completas).

## Reglas comunes
- Solo compra (spot, sin préstamo, sin cortos). Una sola posición a la vez. $1,000 fijos por operación, sin reinvertir.
- Día = día UTC. Toda posición se cierra al cierre de la vela de las 23:00 UTC (fin del día). Nunca se pasa la noche abierta.
- La señal se calcula al cierre de una vela completa; se ejecuta a la apertura de la siguiente. No se abren entradas en la vela de 23:00.
- Una operación cuenta en una ventana solo si entra y sale dentro de ella.

## Las 6 ideas (todas se reportan)
- D1 Ruptura del rango de apertura: rango = máximo/mínimo de las velas 00:00–03:00. Desde la vela 04:00, si una vela cierra sobre el máximo del rango, compra en la apertura siguiente. Stop en el mínimo del rango (si la vela abre por debajo, sale a la apertura). Máx. 1 operación por día.
- D2 Momentum intradía: si el cierre de la vela 11:00 > apertura de la vela 00:00, compra a la apertura de la vela 12:00 y vende al fin del día.
- D3 Reversión RSI: RSI(14, Wilder, 1h) cierra < 30 → compra en la siguiente apertura; sale en la apertura siguiente a un cierre con RSI > 50, o al fin del día.
- D4 Día en tendencia: si el cierre diario de ayer > su promedio de 200 días, compra a la apertura de las 00:00 y vende al fin del día.
- D5 Ruptura del máximo de ayer: si una vela cierra sobre el máximo del día anterior, compra en la apertura siguiente, vende al fin del día. Máx. 1 por día.
- D6 Cruce de medias: EMA9 cruza sobre EMA21 (1h) → compra en la siguiente apertura; sale en la apertura siguiente al cruce hacia abajo, o al fin del día.

## Costos
- Principal (exchange barato): comisión 0.10% + deslizamiento 0.05% por lado = 0.30% ida y vuelta.
- Sensibilidad: 0.60% ida y vuelta (exchange promedio) y 2.2% (Robinhood). También bruto sin costos.

## Criterio de éxito (con costo principal, en Validación Y en Prueba histórica)
1. Al menos 50 operaciones.
2. Ganancia neta > $0.
3. Profit factor neto ≥ 1.15.
4. Ganancia bruta promedio por operación ≥ 2× el costo ida y vuelta (regla 5: si el costo supera la mitad del bruto, es frágil).
5. Caída máxima ≤ $250 (25% del monto por operación).
Se reporta además: meses positivos y años positivos. Con 6 ideas a la vez, una que pase por poco puede ser suerte; por eso debe pasar en las dos ventanas.
Si alguna pasa: proponer 1 mes de paper trading antes de dinero real.
