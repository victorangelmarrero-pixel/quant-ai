# Monedas más fuertes y regla de 200 días con más monedas: prerregistro

Escrito el 24 de diciembre de 2026, antes de programar las reglas y antes de ver ningún resultado. Solo dinero ficticio e
historial. Antes de escribirlo solo se revisó la calidad de los datos: fechas, huecos, saltos raros y cuántas monedas hay.

## Datos

- Coin Metrics, archivo público `coinmetrics/data` (licencia CC BY-NC 4.0), versión f1a36afb: precio de cierre diario (00:00 UTC) y
  volumen diario reportado. **Nada posterior al 30 de junio de 2024 se carga.**
- Quedan 92 series tras quitar dólares digitales, copias de otra moneda y oro digital, y tras unir los símbolos repetidos.
  Incluye fracasadas: FTT, SRM, HT, ICX, NAS, WTC, SWRV, PPT, DRGN, AION, REN, OMG, entre otras.
- **Huecos conocidos:** no hay precio de LUNA (se fue a cero en 2022), SOL, ATOM ni NEAR. Coin Metrics escogió qué monedas
  publicar, así que el sesgo a favor de las que sobrevivieron baja, pero no desaparece.
- Un precio que sube más de 2.5 veces en un día y al siguiente cae más de 40% (o lo contrario: cae más de 60% y al siguiente
  sube más de 1.67 veces) se borra como dato malo. Si una serie termina con la moneda comprada, se pierde el 100%.
- **Moneda elegible en una fecha:** mediana del volumen de los últimos 30 días de al menos $5 millones y al menos 90 días de
  precio. Solo usa datos de esa fecha hacia atrás.

## Reglas comunes

- $10,000 ficticios, $1,500 fijos por operación, sin apalancamiento, solo compras, una posición por moneda.
- Límites del bot: 4 posiciones, 3 compras nuevas por día, parada definitiva si la cuenta cae 30% desde su máximo.
- La señal usa el cierre y la orden se llena a ese mismo precio más costos: en cripto la vela siguiente abre ahí. Se repite todo con
  un día de atraso como prueba de resistencia.
- **Stop loss** fijo bajo el precio de entrada. Solo hay cierres diarios, así que se revisa una vez al día y vende al cierre, que
  puede ser bastante peor que el stop. No se ven los toques dentro del día: limitación.
- **Costo principal, ida y vuelta:** 0.24% para BTC, ETH, XRP, DOGE, ADA y LINK; 1.04% para todas las demás, que es lo medido en
  LTC en Binance.US el 22 de diciembre. Al lado: 0.24%, 1.55% y 2.20% para todas.
- Si ninguna moneda cumple, se queda en efectivo dentro de cripto. Victor pidió que ese dinero vaya a otros mercados que suban:
  eso se prueba en otro hilo. Aquí se guarda la ganancia diaria para combinarlas después.

## Idea 1: las más fuertes cada semana (6 versiones, todas cuentan)

Cada domingo al cierre se ordenan las monedas elegibles por su cambio en los últimos L días y se compran las K primeras, solo si ese
cambio es positivo. Se vende la que ya no esté entre las K. La que sigue no se toca. Stop de 20%. Tras un stop, esa moneda puede
volver a comprarse desde el domingo siguiente. Requiere al menos 8 monedas elegibles ese domingo.

| Versión | L | K | Condición extra |
|---|---|---|---|
| F1 | 28 | 3 | |
| F2 | 28 | 2 | |
| F3 | 90 | 3 | |
| F4 | 90 | 2 | |
| F5 | 28 | 3 | cierre sobre su promedio de 200 días |
| F6 | 90 | 3 | cierre sobre su promedio de 200 días |

## Idea 3: regla diaria de 200 días con más monedas (3 versiones, todas cuentan)

La regla de `btc-trend200` con stop de 15%, moneda por moneda: compra si el cierre está sobre el promedio de sus últimos 200 cierres,
vende si queda en el promedio o debajo. Tras un stop espera a que cierre debajo antes de volver a comprar. Si hay más candidatas que
espacios, entra la de mayor volumen. **No es T4**, que decide cada hora: ampliar T4 necesita velas de 1 hora de las
fracasadas, que aquí no hay.

| Versión | Monedas |
|---|---|
| D7 | las de hoy con datos: BTC, ETH, XRP, DOGE, ADA, LINK (control; SOL no tiene precio) |
| D15 | las 15 elegibles con más volumen en cada fecha |
| D30 | las 30 elegibles con más volumen en cada fecha |

Una moneda comprada que sale de esa lista se conserva hasta que su regla diga vender.

## Períodos

- **A, para elegir:** desde que haya datos hasta el 31 de diciembre de 2020.
- **B, para confirmar una sola vez:** del 1 de enero de 2021 al 30 de junio de 2024, empezando sin posiciones.
- De julio de 2024 a noviembre de 2026 no se usa: ya se gastó en otras pruebas de cripto.
- B no se ha mirado con estas reglas, pero T4 se diseñó mirando esos años y todos sabemos qué le pasó a cripto. Es una
  confirmación parcial. La verdadera sería en vivo, con dinero ficticio y precios nuevos.

## Cómo se decide

Condiciones, después del costo principal:

1. Neto mayor que $0 y al menos 30 operaciones cerradas.
2. Neto mayor que la caída máxima.
3. Pérdida promedio menor que la ganancia promedio.
4. Costos no mayores que la mitad de la ganancia bruta.
5. Neto mayor que tener el mismo dinero promedio en Bitcoin, y mayor que tenerlo repartido entre las monedas elegibles.
6. Neto mayor que $0 sin su mejor moneda.
7. Para D15 y D30, además: neto y neto entre caída máxima mayores que los de D7.

En A, de cada idea se elige la que cumpla todo y tenga mayor neto entre caída máxima. Si ninguna cumple, la idea falla y B no se
abre. La elegida se corre una vez en B (con D7 al lado en la idea 3) y pasa solo si vuelve a cumplir todo. Nada se ajusta después.

Se reporta también: años positivos, profit factor, correlación diaria con T4 y entre las dos ideas (más de 0.7 = se considera la
misma apuesta), resultado con un día de atraso, e intervalo del 95% por semanas. Pasar solo da derecho a proponer una prueba en vivo con
dinero ficticio. No autoriza dinero real.
