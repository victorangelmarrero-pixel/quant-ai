# Rupturas de 4 horas en Hyperliquid: prerregistro

Escrito el 25 de diciembre de 2026, con los datos bajando y antes de correr ninguna versión. Investigación y simulación: sin llaves, sin
órdenes. Idea: video https://www.youtube.com/watch?v=WfZUOaGfNv8, que no publica fórmulas exactas. Las de aquí son supuestos.

## Datos
- **Hyperliquid** (API pública): solo sirve las últimas 5,000 velas de 4 horas, desde el 13 de septiembre de 2024 (HYPE, desde el 5 de
  diciembre de 2024). Funding por hora.
- **Binance, contratos USDT** (archivo público): 2020 a septiembre de 2024, para los años que Hyperliquid no da. Es otra casa: precios casi
  iguales, funding cada 8 horas. HYPE no existía.
- Las 8 monedas se escogieron hoy, sabiendo que sobrevivieron. Por eso habrá una prueba aparte con las monedas más negociadas de cada
  momento, incluidas las que luego desaparecieron.

| Período | Fechas (UTC) | Uso |
|---|---|---|
| Desarrollo | 1 mar 2020 a 31 ago 2024 | Comparar versiones y escoger |
| Validación | 1 oct 2024 a 23 dic 2025 | Una sola vez, para la base y para la escogida |
| Replay 365 | 24 dic 2025 a 23 dic 2026 | Comparar con el video. **Nunca para escoger** |

Otros estudios del proyecto ya miraron monedas hasta noviembre de 2026 con otras reglas. El replay incluye días desde el 28 de noviembre de
2026 que estaban guardados: Victor los pidió. Desde hoy ese tramo está **visto** para esta estrategia. Lo único nuevo será el papel en vivo.

## Versión base (fija, no se escogió con resultados)
- Vela cerrada de 4 horas. Compra si el cierre pasa el máximo de las 20 velas anteriores más 0.25 ATR(14); venta corta, al revés. El ATR y el
  rango promedio terminan en la vela anterior.
- El rango verdadero de la vela es al menos 1.5 veces el promedio de los 20 anteriores. Sin filtro de volumen.
- Bitcoin, modelo A: alcista si cierre > EMA200 y EMA20 > EMA50; bajista al revés; neutral, no se entra.
- Moneda elegible: 360 velas de historia y mediana de volumen de 30 días de $2 millones diarios o más, sabido en ese momento.
- Funding: no entra si el costo en contra pasa de 0.05% por 8 horas (último dato conocido).
- Entrada en la apertura siguiente. Stop a 2 ATR. Salida: stop que sigue a 3 ATR del mejor cierre, sin objetivo.
- $10,000; riesgo 1% del capital; 3 posiciones; una por moneda; riesgo abierto 3%; bruto y neto hasta 3 veces el capital; 1.5 por moneda;
  margen con 5x como máximo y hasta 60% del capital. Si no cabe, se achica; nunca se agranda.
- Si hay varias señales, primero la ruptura más fuerte (en ATR). Empates por una huella fija de moneda y hora.
- Si el día (UTC) pierde 3% al cierre de una vela, no hay entradas hasta el día siguiente. Los stops siguen.
- Si stop y objetivo caen en la misma vela, cuenta el stop. Si el precio abre más allá del stop, sale a la apertura.

## Costos
Comisión 0.045% por lado (nivel 0 oficial, orden de mercado). Spread y deslizamiento: 0.03% por lado, y 0.08% cuando salta un stop. Hoy el
libro costó entre 0.001% y 0.03% para $3,000 a $15,000, así que es prudente. Funding real de cada hora. También se informa con costos de 2 y
3 veces, y el replay A sin funding como el video.

## Versiones que se probarán (todas se cuentan)
1. **Rejilla de 2,880**: ruptura 10, 20, 30, 55; margen 0, 0.25, 0.5 ATR; expansión 0 o 1.5; Bitcoin ninguno, A, B, C, D; stop 1.5, 2, 3, 4 ATR;
   salida: stop que sigue, canal de 10, giro de Bitcoin, 42 velas, 3R, ruptura contraria.
2. **Un cambio a la vez sobre la base**: los demás stops, salidas, umbrales de funding, volumen, orden de señales, neutral, solo compras, solo
   cortos, reducción de riesgo tras rachas, y confirmaciones aproximadas (perfil de volumen, flujo comprador, barrida, absorción). Las que
   necesitan flujo solo se miden en desarrollo, porque Hyperliquid no da ese dato en las velas.

## Criterio, fijado antes
**La base pasa** si, después de costos y funding, en desarrollo y en validación: neto > 0, profit factor > 1.10, costos ≤ mitad del bruto,
y en desarrollo la mayoría de los años es positiva.

**La escogida** es la de mayor Sharpe diario en desarrollo con 100 operaciones o más y caída ≤ 35%. Pasa si cumple todo:
1. Neto > 0, profit factor > 1.10 y costos ≤ mitad del bruto en la validación única.
2. PBO ≤ 0.20 sobre la rejilla completa.
3. Reality Check de White p < 0.05.
4. Sharpe corregido (DSR) ≥ 0.95.
5. Caminar hacia adelante (escoger con 24 meses, seguir 3) con neto > 0.
6. Al menos 70% de las vecinas con neto > 0 en desarrollo.
7. Hay ganadoras grandes (5R o más) en la mayoría de los años de desarrollo y también en validación. Depender de pocas ganadoras es normal al seguir
   tendencias; depender de un solo momento, no.

El replay no decide. Si nada pasa, no se propone para papel como candidata, aunque el programa quede listo.
