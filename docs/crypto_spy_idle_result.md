# SPY con stop loss cuando cripto no tiene señal: revisión histórica

24 de diciembre de 2026. Reglas: `crypto_spy_idle_preregistration.md`, escritas antes. Una sola corrida, del 10 de julio de 2015 al 28 de junio de 2024,
con las operaciones guardadas de T4 sin LTC. Programa: `scripts/research_spy_idle.py`. **S1, la que decide, no pasó.** Ideas 9 y 10 de esta familia.

| | Neto | Caída máxima | Ganancia de SPY | Compras de SPY | Operaciones de T4 perdidas |
|---|---|---|---|---|---|
| T4 sola | $22,105 | $1,924 | | | |
| **S1**, mover $9,000 | $21,336 | $3,342 | $660 | 12 | 38 |
| S2, $4,000 apartados (referencia) | $22,739 | $2,233 | $634 | 14 | 0 |

- S1 falló la condición 1: ganó $769 menos que T4 sola, porque perdió 38 operaciones con el dinero fuera. Las otras tres condiciones se cumplieron.
- S2 sumó $634 en nueve años, cerca de $70 por año, con una caída mayor.
- La peor compra de S1 fue del 22 de abril al 14 de junio de 2022: tocó el stop y perdió $1,358. SPY cayó junto con cripto.
- En 2015 T4 aún no tenía 200 días de historia; el programa lo trata como "sin señal" y S1 perdió $925 en la compra de esos meses.
- Costos de S1: $108 contra $768 brutos (14%).
- Revisión: una sola posición en SPY a la vez, todas con stop. El neto de T4 sin LTC coincide con el ya documentado ($22,105).
- SPY subió en 75% de los tramos de 123 sesiones (unos 180 días) de julio de 2014 a junio de 2024. Por eso, que la parte de SPY gane en 180 días diría poco.
- T4 y SPY se escogieron mirando estos años: el resultado es optimista, y aun así S1 no pasó.

**Estado:** programa y pruebas listos, apagado, sin instalar. Encenderlo necesita el sí de Victor.
