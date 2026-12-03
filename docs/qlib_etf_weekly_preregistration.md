# Prerregistro: Qlib Alpha158 + LightGBM, rotación semanal de ETF

Fijado el 3 de diciembre de 2026, antes de calcular cualquier resultado. Una sola idea. Si falla, se registra como perdedora en `STRATEGY_REGISTRY.md` y Qlib no se integra.

## Por qué esta prueba y no otra

Qlib está diseñado para ranking diario de muchas acciones. Con los costos reales de cripto en Robinhood (~2.2% ida y vuelta) la alta rotación ya falló. Las ETF en Robinhood no pagan comisión y tienen diferenciales pequeños, así que es el único lugar del sistema donde un modelo de ranking semanal podría sobrevivir a los costos. Por eso se prueba ahí.

## Datos

- Snapshot congelado `data/snapshots/yahoo-20261129T223957Z`, velas diarias.
- Universo fijo, decidido antes de ver resultados: SPY, QQQ, IWM, DIA, EFA, EEM, TLT, LQD, HYG, GLD, XLB, XLE, XLF, XLI, XLK, XLP, XLU, XLV, XLY (19 ETF sin apalancamiento). Se excluyen las ETF apalancadas e inversas y las acciones individuales.
- Una ETF entra al universo solo desde su primer día con 252 velas previas.
- Sesgo de supervivencia: el universo son ETF que existen hoy. Se reporta como limitación.

## Regla

- Características: Alpha158 de Qlib con parámetros por defecto, calculadas solo con datos hasta el cierre del día de decisión.
- Modelo: LightGBM con los parámetros por defecto del ejemplo `workflow_config_lightgbm_Alpha158` de Qlib. Sin ajuste de hiperparámetros.
- Objetivo: rendimiento de los próximos 5 días hábiles, de apertura a apertura, empezando el día siguiente a la decisión.
- Decisión cada viernes al cierre. Ejecución el lunes (o siguiente día hábil) a la apertura.
- Se compran las 3 ETF con mayor predicción, mismo peso, solo largo, 1x. Una sola posición por ETF. Si una ETF sigue en el top 3 se mantiene sin operar.
- Si ninguna predicción es positiva después de costos estimados, se queda en efectivo.
- Reentrenamiento: ventana creciente, una vez al año, el primer viernes de enero, solo con datos cuyo objetivo ya terminó (purga de 5 días antes del corte).

## Costos

- Principal: 0.75 pb de diferencial + 0.75 pb de deslizamiento por lado (el supuesto del proyecto para ETF), 3 pb ida y vuelta, sin comisión.
- Sensibilidad, reportada pero no decisiva: 10 pb por lado.

## Ventanas

- Desarrollo (entrenamiento inicial): 2001 a 2014.
- Validación walk-forward: 2015 a 2020.
- Prueba final, evaluada una sola vez: 2021-01-01 a 2026-11-27.
- Advertencia: el tramo 2021-2026 de este mismo snapshot ya se miró en estudios anteriores con otras estrategias (Phase 6D). No es un período virgen. El único período realmente no visto es el futuro: si pasa, el siguiente paso es paper hacia adelante.

## Comparaciones

1. SPY comprar y mantener (mismos costos de entrada y salida).
2. Mismo peso en las 19 ETF, rebalanceo semanal, mismos costos (sin modelo).
3. Efectivo.

## Criterio de éxito (todo debe cumplirse en la prueba final, con costo principal)

- Retorno neto mayor que SPY comprar y mantener y mayor que el mismo peso semanal.
- Caída máxima no peor que la de SPY.
- Al menos 4 de los 6 años de validación con retorno neto mayor que el mismo peso semanal.
- Ganancia bruta promedio por operación al menos el doble del costo ida y vuelta (regla 5).

Se reporta además: neto, profit factor, caída máxima, años positivos, número de operaciones, y un ejemplo del registro de operaciones mostrando que no hay posiciones superpuestas en la misma ETF.

## Conteo de ideas

Esta es la idea número 1 de la familia "Qlib". Cualquier variante posterior (otro universo, otro horizonte, otros parámetros) cuenta como idea nueva y no reemplaza este resultado.

## Enmienda 1 (3 de diciembre de 2026, antes de calcular cualquier resultado)

Codex encontró dos ambigüedades al implementar. No se ha visto ningún resultado. Se resuelven así:

1. **Pesos con ETF retenidas:** las ETF que siguen en el top 3 no se operan y su peso puede desviarse del tercio. Solo las ETF nuevas se compran, repartiendo en partes iguales el efectivo liberado por las ventas de esa semana (más el efectivo libre). "Mismo peso" aplica solo al momento de cada compra.
2. **Día de decisión festivo:** la decisión se toma al cierre del último día hábil de la semana con vela en el snapshot (si el viernes es festivo, el jueves; y así sucesivamente). El reentrenamiento anual ocurre en la primera decisión semanal de enero. La ejecución sigue siendo en la siguiente apertura disponible.

## Enmienda 2 (3 de diciembre de 2026, antes de calcular cualquier resultado)

El snapshot no tiene VWAP diario y no se puede reconstruir exacto. Se elimina la característica `VWAP0` de Alpha158; se usan las 157 restantes sin otro cambio. No se usa ningún sustituto aproximado.

## Enmienda 3 (3 de diciembre de 2026, antes de calcular cualquier resultado)

1. **Ajuste del modelo:** filas diarias (como el ejemplo de Qlib). En cada reentrenamiento anual, los dos últimos años calendario completos antes del corte se reservan para la detención temprana (`early_stopping_rounds` del ejemplo); el resto de la historia purgada entrena. Sin otra búsqueda de parámetros.
2. **Base de retorno:** retorno total. Los dividendos en efectivo registrados en el snapshot se acreditan a la cartera en su fecha ex y forman parte del objetivo de entrenamiento. Igual para SPY comprar y mantener y el mismo peso semanal.
3. **Regla para cualquier otra ambigüedad técnica:** elegir lo más cercano al ejemplo de Qlib v0.9.7 o a las convenciones del motor de backtest del proyecto, y anotarlo aquí como enmienda antes de correr la prueba.
