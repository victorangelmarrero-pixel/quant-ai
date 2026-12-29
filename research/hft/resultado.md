# HFT: resultado (25 dic 2026)
Conclusión: 0 de 5 versiones en QQQ pasan y ninguna de las 14 de monedas muestra ventaja distinguible de la suerte. No se construye bot en vivo. La reserva de octubre no se abrió.
pb = punto básico = 0.01%. En una operación de unos $1,350, 1 pb son 13 centavos.

## QQQ, 2 al 13 nov 2026, 10 horas en total, retraso 100 ms
| Versión | Operaciones | Bruto pb | Costo pb | Neto pb | Neto total | Profit factor | Días positivos |
|---|---|---|---|---|---|---|---|
| Desbalance, 1 s | 26,987 | +0.018 | 0.655 | -0.637 | -$2,334 | 0.17 | 0 de 10 |
| Desbalance, 10 s | 3,469 | -0.138 | 0.652 | -0.790 | -$372 | 0.46 | 0 de 10 |
| Desbalance, 60 s | 580 | -0.312 | 0.653 | -0.965 | -$76 | 0.68 | 1 de 10 |
| Hacer mercado A | 27,455 | -0.386 | 0.209 | -0.595 | -$2,205 | 0.06 | 0 de 10 |
| Hacer mercado B | 20,622 | -0.394 | 0.209 | -0.603 | -$1,676 | 0.11 | 0 de 10 |

En desbalance el bruto va de precio medio a precio medio y el costo incluye el diferencial. En hacer mercado el bruto ya incluye el diferencial y el costo son los cargos.
Diagnóstico: con 0 ms y siempre primero en la cola, hacer mercado sigue perdiendo (-0.217 pb la mejor). Con 0 ms el desbalance de 1 s da +0.082 pb bruto contra 0.66 de costo.
Segundo cálculo, sin el simulador: en todas las operaciones reales en bolsa, quien puso la orden límite gana 0.001 pb a los 10 ms y pierde 0.049 pb al segundo.
Cero posiciones superpuestas en las 5 versiones.

## Monedas (Coinbase)
Simulación con 33 minutos grabados el 25 dic (coins_final.txt), suponiendo la comisión de Binance.US: 12 de 14 versiones negativas; Litecoin +0.58 y +0.06 pb (t 0.9 y 0.1, 56 y 44 operaciones). Con la comisión de Coinbase para cuenta pequeña, todas pierden más de 120 pb por operación.
Operaciones de nov 2 al 13, 1 hora por día, sin comisión: quien puso la límite, a los 60 s: LTC +0.67 pb (-0.05 ponderado por dólares), SOL +0.14, XRP +0.04, LINK +0.02, DOGE -0.11, ETH -0.35. BTC no se terminó de bajar.

## Límites
- 10 horas de QQQ y 33 minutos de monedas en día feriado. Alcanza para medir, no para probar una ganadora.
- Las fotos de monedas son cada segundo: nuestra reacción es más lenta que 100 ms y eso exagera algo la pérdida.
- No se midió Binance.US directamente, el libro de NQ de la Mac, ni arbitraje entre bolsas.
- El costo SEC es el de hoy; el TAF se cobró aunque está en $0 hasta el 31 de diciembre.

## Fuentes
- Binance.US 0% / 0.02%: https://blog.binance.us/zero-fee-trading/
- Coinbase 0.60% / 1.20%: https://tokenecho.io/guides/coinbase-advanced-trade-fees/
- SEC y TAF: https://dollarsahead.com/finra-trading-activity-fee/
- Carreras de 79 microsegundos en promedio: https://www.nber.org/digest/202110/race-exploit-stock-price-differences-between-exchanges
- Hacer mercado en Bitcoin con órdenes reales, "highly unprofitable" las estrategias comunes: https://arxiv.org/html/2502.18625v2
