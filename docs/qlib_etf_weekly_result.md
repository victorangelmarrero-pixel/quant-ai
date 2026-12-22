# Resultado: Qlib Alpha158 + LightGBM, rotación semanal de ETF

Prerregistro: [qlib_etf_weekly_preregistration.md](qlib_etf_weekly_preregistration.md) con enmiendas 1 a 4, todas escritas antes de correr (la enmienda 4 quedó en el archivo a las 15:08 del 3 de diciembre; la corrida terminó a las 15:11). Corrida única: `data/reports/qlib-etf-weekly/20261203T191109Z/`. Script: `scripts/research_qlib_etf_weekly.py`.

## Veredicto: FALLA (idea 1 de la familia Qlib)

| Criterio | Resultado |
|---|---|
| Neto en prueba final mayor que SPY y que mismo peso | FALLA: 84.6% contra 102.9% (SPY) y 74.6% (mismo peso) |
| Caída máxima no peor que SPY | FALLA: 28.7% contra 24.1% |
| Ganar al mismo peso en 4 de 6 años de validación | "Pasa" 6/6, pero es espurio (ver abajo) |
| Bruto por operación al menos el doble del costo | "Pasa" con solo 3 operaciones, espurio |

## Por qué el resultado no dice nada a favor de Qlib

- En los 12 reentrenamientos anuales, LightGBM se detuvo en la ronda 1 (`best_iteration = 1`). El modelo predice el mismo valor para las 19 ETF cada año: solo hay 12 valores distintos en 11,799 predicciones.
- Con todas las predicciones empatadas, la regla de desempate del prerregistro (orden fijo del universo) eligió SPY, QQQ e IWM. Se compraron una vez y se mantuvieron hasta el final: 3 operaciones por ventana, sin superposición (verificado en el registro de lotes, por ejemplo SPY 2021-01-11 a 2026-11-27).
- Los "pases" de validación vienen de QQQ en 2015-2020, no de una predicción. Un modelo sin información con otro orden de desempate habría dado otro resultado.
- Lección para próximos prerregistros: exigir que el modelo produzca un ranking no trivial (por ejemplo, más de una predicción distinta por fecha) como condición previa, para que un modelo vacío no pueda "pasar" criterios.

## Límites

Universo con sesgo de supervivencia (ETF que existen hoy). El tramo 2021-2026 ya se había mirado con otras estrategias. Costos supuestos de 3 pb ida y vuelta. No se ajustó nada después de ver el resultado y no se probarán variantes bajo este prerregistro.
