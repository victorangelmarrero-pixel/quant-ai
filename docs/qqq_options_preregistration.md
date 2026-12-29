# QQQ y opciones sobre QQQ: prerregistro

Escrito el 22 de diciembre de 2026, antes de programar la prueba y antes de ver ningún resultado de ella.
Victor pidió probar el algoritmo en el Nasdaq con las dos formas: comprar QQQ y comprar opciones sobre QQQ.
Todo es ficticio. No se optimiza ni se elige una versión. Solo se mide.

## Lo que ya se había visto

- Estudios anteriores (fases 6 y 6D, 29 de noviembre) ya usaron estas familias en una cesta de ETF y acciones que
  incluye QQQ, sobre la misma copia de datos. Estos datos **no son vírgenes**. El único período limpio es el futuro.
- La prueba en papel de acciones y ETF (30 de noviembre al 4 de diciembre) terminó con 0 operaciones.
- El período reservado empieza el 29 de noviembre de 2026. No se carga. La copia usada termina el 27 de noviembre.

## Tamaño

Cuenta ficticia de $10,000 y $1,500 por operación (15%), sin apalancamiento, solo compras. Una cuenta nueva por año
calendario; el total es la suma de los años, sin reinvertir.

## Parte A: QQQ, el algoritmo tal como está

El mismo código del bot de acciones (`phase7.engine._portfolio`), con QQQ como único instrumento: velas de 1 hora, 12
versiones, máximo 7 velas, cierra todo al cierre de la bolsa, una posición a la vez. Datos: Yahoo, 30 de diciembre de
2024 al 27 de noviembre de 2026. Es todo el historial por hora que hay gratis, unos dos años.

## Parte B: QQQ con velas de un día

Dos años no bastan (regla 2 de Victor), así que las mismas 12 versiones se corren con velas diarias desde 2000: señal al
cierre, entrada en la apertura siguiente, máximo 7 días de bolsa, sin cierre forzado cada tarde. **Son 12 ideas
nuevas**, no el algoritmo actual.

## Parte C: opciones de compra (calls) sobre QQQ

Solo con las señales de `trend_following-1-fixed`, `mean_reversion-1-fixed` y `momentum-1-fixed`, de las partes A y B
con el costo principal. Dos salidas, o sea 3 x 2 x 2 = 12 ideas:

- **Espejo:** la opción se compra y se vende cuando el algoritmo compra y vende QQQ.
- **3 a 1:** se vende si la prima pagada baja 13.33% ($200 de $1,500) o sube 40% ($600), o al llegar al límite de tiempo (cierre
  del día en A, 7 días en B). Si en una vela se tocan los dos, cuenta la pérdida. Si la opción abre ya pasada la
  pérdida, se vende a ese precio peor. Mientras haya una opción abierta no se abre otra.

**Contrato:** vencimiento mensual (tercer viernes) más cercano a 30 días, con mínimo 14. Strike entero más cercano al precio;
si un contrato cuesta más de $1,500, se sube el strike de $1 en $1 hasta que quepa. Contratos enteros, los que quepan en $1,500.

**Precios.** No hay historial gratis largo de precios de opciones por hora. Se hace así:

1. **Estimado, todo el historial:** fórmula de Black-Scholes con la volatilidad del Nasdaq (índice VXN, cierre del día anterior),
   la tasa ^IRX del día anterior y 0.6% de dividendo. Sin VXN no se opera, así que empieza en 2001.
2. **Precio real, tramo corto:** para las mismas operaciones, precios de 30 minutos de Robinhood, solo consulta, desde donde
   existan sin relleno. Se compara el resultado real contra el estimado. Una vela marcada como rellenada no se usa.

## Costos

| | Por lado | Ida y vuelta |
|---|---|---|
| QQQ principal | 1.5 puntos básicos | 0.03% |
| QQQ actual del sistema (referencia) | 8 puntos básicos | 0.16% |
| QQQ cero (referencia) | 0 | 0% |
| Opciones principal | 1% de la prima + $0.04 por contrato | cerca de 2% |
| Opciones caro (referencia) | 2% de la prima + $0.04 por contrato | cerca de 4% |

Lectura del 22 de diciembre, 18:18 UTC: QQQ 665.71 / 665.73, 0.3 puntos básicos entre compra y venta. Calls al precio:
4.05 / 4.08, 8.51 / 8.57 y 14.97 / 15.03, entre 0.4% y 0.7%. Es un solo momento, por eso los supuestos son mayores. Robinhood
no cobra comisión por QQQ. El control de spread anormal conserva la referencia actual del sistema (3 puntos básicos
por lado), como en `docs/bot_costs_study_preregistration.md`.

## Criterio, fijado antes

Una versión **pasa** solo si, con el costo principal, cumple todo:

1. neto mayor que $0 y profit factor mayor que 1,
2. al menos 30 operaciones,
3. más de la mitad de los años con operaciones en positivo,
4. pérdida promedio menor que ganancia promedio, después de costos (pedido de Victor),
5. el costo no supera la mitad del bruto promedio por operación,
6. **le gana a solo tener QQQ:** su bruto promedio por operación supera lo que QQQ subió en promedio en lapsos de la misma
   duración, y el intervalo del 95% de esa diferencia (remuestreo por meses, 10,000 veces, semilla 20261222) queda por encima
   de cero. En opciones se compara contra comprar la misma clase de opción en momentos al azar: 200 repeticiones, y debe superar al 95%.

Las opciones además necesitan que el tramo con precio real no dé pérdida. Se cuentan 36 ideas; con tantas, una que pase
sola por poco es evidencia débil. Si algo pasa, el siguiente paso es papel con datos futuros, nunca dinero real.

## Verificación antes de reportar

Sin posiciones superpuestas, duración dentro del límite, bruto menos costos igual al neto, y un ejemplo real mostrado.
Se reporta también cuánto habría ganado tener $1,500 en QQQ sin vender.

## Enmienda 1, el mismo día, antes de correr nada

Al revisar los datos, los precios de opciones de 30 minutos no llegan más atrás que unos meses, pero los de 1 hora son
reales desde el 6 de enero de 2026. El tramo con precio real usa entonces velas de 1 hora, que empiezan en la hora en punto:

- A la media hora se usa el promedio entre apertura y cierre de la vela que la contiene. A las 9:30 de Nueva York, la
  apertura de la vela de las 10:00. Al cierre de la bolsa, el cierre de la última vela.
- En la salida 3 a 1 se miran los máximos y mínimos de las velas que empiezan después de la entrada, y manda la pérdida.
- Una operación sin los dos precios reales se excluye y se cuenta aparte.

El punto 6 se calcula así: en QQQ, el promedio de todos los lapsos de igual número de velas en todo el historial de esa
parte (en A, dentro del mismo día). En opciones, momentos al azar del mismo año, con las mismas duraciones.
