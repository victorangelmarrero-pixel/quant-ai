# Day trading BTC, semana 22–29 nov 2026, con apalancamiento (2026-12-03)

Regla fijada antes (preregistro-semana.md): cruce de medias EMA9/EMA21 en velas de 5 min, solo compra, una posición a la vez, máx. 3 entradas por hora, cerrado al fin de cada día. Garantía $1,000 por operación. Costo futuros barato 0.14% ida y vuelta + financiamiento.

| Apalancamiento | Operaciones | Bruto (antes de costos) | Costos pagados | Neto | Profit factor | Caída máx. |
|---|---|---|---|---|---|---|
| 1x | 55 | -$28 | $78 | **-$106** | 0.45 | $142 |
| 2x | 55 | -$56 | $156 | **-$212** | 0.45 | $284 |
| 3x | 55 | -$84 | $234 | **-$318** | 0.45 | $425 |

Con costo spot 0.30%: -$194 (1x), -$388 (2x), -$582 (3x). Ganó solo 9 de 55 operaciones después de costos. Ninguna liquidada.

- La regla pierde aun antes de costos; el apalancamiento solo multiplica la pérdida y los costos.
- Otras semanas (misma regla, 1x, 155 semanas desde dic 2023): 11 de 155 ganaron; 0 de las últimas 12; total -$9,859.
- Verificación: ninguna operación superpuesta; nunca más de 2 entradas en una misma hora (el límite de 3 nunca se alcanzó).
- Ejemplo real 3x: entra 22-nov 07:55 a $59,057, sale 12:40 a $60,440 por cruce hacia abajo: +$70 bruto, $4.38 de costo. Peor: 23-nov 14:00 a $63,787 → 16:05 a $62,473: -$62.

Archivos: semana.py, semana_operaciones_1x.csv, semana_operaciones_3x.csv.
