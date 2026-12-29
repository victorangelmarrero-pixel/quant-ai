# Estudio del bot con y sin costos: resultado (22 de diciembre de 2026)

Reglas fijadas antes: [prerregistro](bot_costs_study_preregistration.md). Programa: `scripts/research_bot_costs.py`.
Datos: `data/reports/bot-costs-study/`. Dinero ficticio. Mide el bot tal como estaba; no lo cambia.

## Respuesta

Pagando costos el bot pierde. Con costos de Robinhood, del promedio de exchanges y de Binance.US perdieron las
12 versiones que operan (la número 13, `validated`, nunca opera). Sin costos hay una ventaja muy pequeña.

Cuentas de $10,000 nuevas cada año, de julio de 2015 a noviembre de 2026, hasta $1,500 por operación (promedio
real $1,254 a $1,410, porque baja cuando la cuenta pierde). Los totales suman 12 cuentas anuales, sin reinvertir.

| Costo (ida y vuelta) | Operaciones | Aciertos | Ganancia prom. | Pérdida prom. | Neto por operación | Versiones que cumplen | Total por versión |
|---|---|---|---|---|---|---|---|
| Robinhood 2.20% | 8,066 | 25.1% | $52.89 | $51.40 | -$25.25 | 0 de 12 | -$28,476 a -$530 |
| Las mismas, sin cobrar costo | 8,066 | 45.0% | $51.66 | $37.65 | +$2.56 | (no es criterio) | -$1,042 a +$5,414 |
| Promedio de exchanges 1.55% | 14,755 | 28.4% | $39.59 | $38.88 | -$16.63 | 0 de 12 | -$30,478 a -$3,038 |
| Binance.US 0.24% | 59,318 | 39.0% | $25.98 | $19.66 | -$1.86 | 0 de 12 | -$15,988 a -$3,978 |
| Bot corrido con costo cero | 63,074 | 44.8% | $26.80 | $19.37 | +$1.36 | 11 de 12 | +$96 a +$17,875 |

Los conteos suman las 12 versiones, que se parecen entre sí y repiten muchas operaciones; no son independientes.
Tabla completa por versión, con profit factor, caída máxima y años positivos: `summary.csv`.

## Por qué

- Una operación con Robinhood deja en promedio $2.56 brutos y paga $27.80. En Binance.US deja $1.36 y paga $3.22.
  En las 12 versiones y los tres costos, el costo supera la mitad del bruto: ventaja frágil según la regla.
- La versión con mejor bruto a costo cero, `momentum-1-fixed`, ganó 0.17% por operación. Necesitaría un costo total
  ida y vuelta menor que ese.
- Con Robinhood, 42 de 144 cuentas anuales cayeron 30% y el freno las apagó.
- La cuenta de $100 da casi lo mismo en porcentaje. El tamaño no arregla el problema. Con $1,500, el límite de 1% del
  volumen de la hora recortó 439 de 8,066 entradas.

## Cuidado con estos números

- De los 0.24% de Binance.US, 0.20% son spread y deslizamiento supuestos. En una lectura del libro, BTC, ETH, SOL y XRP
  costaban bastante menos. Eso podría mejorar el resultado de esas monedas.
- Revisión hecha después de ver resultados, no es criterio: desde 2021, con costo cero, la ventaja bruta fue de -0.004%
  a 0.075% por operación. Casi toda la ganancia sin costos viene de antes, sobre todo de 2017. Por eso un exchange más
  barato probablemente no basta.
- Los precios son de Coinbase, no de Robinhood ni de Binance.US. Las monedas se eligieron hoy, porque sobrevivieron.
- El control de spread anormal usó la referencia de Robinhood en todos los escenarios, como dice el prerregistro.

## Verificación

- 0 operaciones encimadas de la misma moneda en la misma cuenta, máximo 4 abiertas a la vez, ninguna de más de 7 velas.
  Bruto menos costos da el neto en todas.
- Se quitó una vela imposible: BTC, 15 de abril de 2017, 23:00 UTC, a $0.06.
- La corrida se cortó con 4 de 7 partes listas. Las 3 restantes se corrieron con el código compartido ya modificado a las
  14:19. Seis tramos repetidos con ese código salieron idénticos (1,272 operaciones).
- Ejemplo real (`momentum-1-fixed`, Robinhood): BTC, 6 de febrero de 2026, 17:00 UTC, compra a $69,915.99 y salida 7 horas
  después a $70,521.08. Subió 0.87%: ganó $12.87, pagó $32.85 y perdió $19.98.

## Prueba en vivo

Hasta las 7:00 p. m. del 22 de diciembre llevaba 8 horas (empezó a las 11:00 a. m.), sin ninguna operación y sin
ganancia ni pérdida.

## Qué probaría lo contrario

Medir cada hora el libro real de Binance.US por varias semanas y, en papel hacia adelante, comprobar que el bruto por
operación supera el doble del costo medido.
