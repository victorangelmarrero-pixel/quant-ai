# Invertir más por operación en T4: prerregistro

Escrito el 24 de diciembre de 2026, antes de correr ninguna de estas versiones. Solo historial y dinero ficticio. No cambia
ni enciende ninguna prueba en vivo. T4 (`crypto_trend_week_preregistration.md`) queda como está pase lo que pase aquí.

## Qué pidió Victor (24 de diciembre)

Invertir más por operación, menos en las monedas con mucha volatilidad, y bastante más si la posición va a durar más de
50 días.

## Datos, costos y límites

Los de `entry_exit_preregistration.md`: 2015-07-10 a 2024-06-30, cuenta de $10,000, 0.24% ida y vuelta, sin
apalancamiento, una posición por moneda, stop siempre, 4 posiciones, 3 compras al día y parada definitiva al caer 30%.
Siempre queda 20% de la cuenta en efectivo y ninguna compra usa dinero que no hay. Una compra tampoco pasa de 1% del
volumen de la hora. El tramo de julio de 2024 a noviembre de 2026 ya se gastó y no se abre.

## Lista cerrada: 10 versiones

Todas usan la señal de T4. Cambia solo lo que dice la tabla.

| Versión | Tamaño de cada compra | Aguanta hasta | Stop |
|---|---|---|---|
| T4 (base) | $1,500, tope 15% de la cuenta | 7 días | actual |
| F2000 | $2,000, tope 20% | 7 días | actual |
| F3000 | $3,000, tope 30% | 7 días | actual |
| E15 | 15% de la cuenta, crece con ella | 7 días | actual |
| E30 | 30% de la cuenta, crece con ella | 7 días | actual |
| V05 | la que pierda 0.5% de la cuenta si toca el stop, tope 30% | 7 días | actual |
| V10 | la que pierda 1% de la cuenta si toca el stop, tope 30% | 7 días | actual |
| L1500 | $1,500, tope 15% | 60 días | actual |
| L3000 | $3,000, tope 30% | 60 días | actual |
| LW1500 | $1,500, tope 15% | 60 días | 4 veces el actual |
| LW3000 | $3,000, tope 30% | 60 días | 4 veces el actual |

V05 y V10 son el tamaño según volatilidad: el stop está a 2 ATR, así que una moneda que se mueve el doble recibe la mitad.
E15 y E30 separan el efecto de reinvertir. L1500 y LW1500 separan el efecto de aguantar del efecto de invertir más.
El bot no puede saber al comprar si durará más de 50 días; solo puede tener permiso para aguantar.

## Cómo se separa una mejora de solo arriesgar más

Medida principal: **ganancia anual compuesta entre la peor caída en porcentaje**. Invertir el doble sube las dos; solo una
mejora real sube la división. Una versión **mejora** a T4 si cumple todo:

1. No se para por caer 30%.
2. Ganancia anual mayor que la de T4.
3. Ganancia anual entre peor caída mayor que la de T4 en todo el tramo.
4. Lo mismo por separado hasta 2019-12-31 y desde 2020-01-01.
5. Al menos 30 operaciones, costo no mayor que la mitad del bruto y pérdida promedio menor que ganancia promedio.
6. Neto mayor que tener siempre el mismo dinero promedio en las monedas, a partes iguales y antes de costos.

Si cumple 1, 2, 5 y 6 pero no 3 o 4, se reporta como **"gana más solo porque arriesga más"**. Se reportan todas. También
se reporta tener los $10,000 enteros en las monedas a partes iguales, reajustadas cada hora y sin costos, con su peor caída.

Ganar aquí es evidencia débil: este tramo ya se miró muchas veces. Además el deslizamiento supuesto no sube con el tamaño, y
con compras más grandes el costo real puede ser mayor.

## Corrección de datos (24 de diciembre de 2026)

Se detectó **después de ver** la primera corrida completa de las 10 versiones. Una vela de BTC del 15 de abril de 2017, 23:00 UTC, abre a $0.06, un precio que no existió. Les cobró una pérdida
total falsa a las versiones que tenían BTC en ese momento. Se quita con la regla ya escrita en `bot_costs_study_preregistration.md`
(apertura menor que la mitad o mayor que el doble de los dos precios vecinos) y se corre todo de nuevo, también la base. La
caída máxima ahora usa todas las marcas de la hora, no solo la última. Las definiciones y los números de las versiones no
cambian. Resultados con la vela mala guardados en `data/reports/position-size-study-bad-candle/`.

Aclaración: además de caer 30%, el motor se detiene para siempre si la cuenta pierde 20% en un día.

## Resultado (24 de diciembre de 2026, datos corregidos)

**0 de 10 mejoran a T4.** Seis ganan más solo porque arriesgan más; cuatro se paran (E30, V10, L3000, LW3000).

| Versión | Neto | Peor caída | Ganancia anual / peor caída % | Veredicto |
|---|---|---|---|---|
| T4 ($1,500) | $28,088 | $3,064 | 1.42 | base |
| F2000 | $36,901 | $4,043 | 1.34 | solo más riesgo |
| F3000 | $53,313 | $5,938 | 1.22 | solo más riesgo |
| E15 | $86,617 | $26,613 | 1.12 | solo más riesgo |
| E30 | $5,262 | $3,417 | 0.24 | se para |
| V05 | $122,001 | $36,579 | 1.31 | solo más riesgo |
| V10 | $142,287 | $60,909 | 1.18 | se para |
| L1500 | $45,669 | $9,202 | 0.84 | solo más riesgo |
| L3000 | $35,883 | $18,405 | 0.54 | se para |
| LW1500 | $42,436 | $8,868 | 0.79 | solo más riesgo |
| LW3000 | $41,429 | $17,737 | 0.62 | se para |

Tener los $10,000 enteros en las monedas: 1.09, con una caída de 89%. Sin posiciones superpuestas ni efectivo negativo.
