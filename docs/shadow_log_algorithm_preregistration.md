# Shadow log del algoritmo: prerregistro del análisis

Escrito el 22 de diciembre de 2026, antes de programarlo y antes de ver ningún resultado de este análisis.
Victor pidió que decida el algoritmo solo, que un shadow log registre lo que hace y lo que descarta, y que
con eso se analice y se optimice. La IA no aprueba ni rechaza operaciones. La prueba con veto de Claude
(`docs/ai_shadow_preregistration.md`) queda sin arrancar.

## Lo que ya se sabía

- Las reglas actuales pierden: 33 operaciones entre el 1 de junio y el 28 de noviembre de 2026, bruto -$0.78,
  costos $10.60, neto -$11.38 (tres carteras de $100).
- El filtro de costos rechaza casi todas las señales. En la prueba en vivo, a las 18:00 UTC del 22 de
  diciembre, solo se habían descartado señales de venta, porque el bot no vende en corto.
- El costo supuesto es 2.2% ida y vuelta, y las operaciones duran como máximo 7 horas.
- Otros estudios ya miraron precios de BTC de 2015 a 2026, y conteos o resultados de estas reglas entre
  agosto y noviembre de 2026. El tramo de prueba de abajo no es virgen. El único período limpio es el futuro.

**Corrección del mismo día, antes de ver resultados:** Victor pidió apostar $1,500 por prueba. Se lee como
$1,500 ficticios por operación, con cuentas de $10,000 para mantener el 15%. Antes decía $100 por cartera. La
prueba en vivo de 28 días no cambia.

**Costos, corregido el mismo día antes de ver resultados:** Victor pidió usar el costo promedio de un exchange
más barato en vez del de Robinhood.

- **Costo principal, definitivo:** Binance.US, 0.24% ida y vuelta. Por lado son 2 puntos básicos de comisión
  (leída en su página oficial) más 5 de medio spread y 5 de deslizamiento (supuestos). Fuente: sección
  "Costos" de `docs/bot_costs_study_preregistration.md`. Se usa en el filtro de costos, en el resultado y en la
  comparación de la versión actual con la nueva. No se cambia después.
- **Referencias que no deciden:** promedio de tres exchanges, 1.55%, y Robinhood, 2.20%. Se reportan al lado.
- **Riesgo conocido:** las monedas pequeñas pueden costar más. En una lectura del 22 de diciembre, comprar y
  vender $1,500 de LTC/USD costó 1.04%. Por eso se reporta también el resultado de la elegida sin LTC, y el costo
  máximo con el que dejaría de ganar.

## Períodos

| Tramo | Fechas (UTC) | Uso |
|---|---|---|
| Diseño | inicio del historial a 2024-06-30 | Analizar el shadow log y elegir cambios, sin límite de miradas |
| Prueba | 2024-07-01 a 2026-11-28 | Una sola evaluación de la versión elegida contra la actual |
| Futuro | desde 2026-11-29 | No se usa para diseñar. Solo prueba en papel hacia adelante |

## Qué registra el shadow log

- Mismo motor, señales y filtros que `crypto-multi`, con el costo principal de arriba: 8 monedas, velas de 1 hora de Coinbase, $10,000
  ficticios por cartera, 15% por operación ($1,500), solo compras, sin apalancamiento. Versiones `trend_following-1-fixed`,
  `mean_reversion-1-fixed` y `momentum-1-fixed`.
- El historial se recorre en bloques seguidos de 28 días con cartera nueva, igual que la prueba en vivo. Una
  moneda entra a un bloque solo si tiene datos desde el calentamiento.
- Una fila por cada señal de compra con la cartera libre en esa moneda: hora, moneda, familia, precio, stop,
  objetivo, volatilidad, si se operó o se descartó y todos los motivos.
- **Cómo habría terminado:** entrada en la apertura siguiente, mismo stop, mismo objetivo, misma salida por
  señal, máximo 7 horas y mismos costos. Las señales de venta solo se cuentan.
- **Sin posiciones superpuestas:** para sumar o promediar, en cada familia y moneda una señal descartada solo
  cuenta si ya terminó la operación anterior, real o simulada, que se haya contado. Las repetidas quedan en el
  registro marcadas como repetidas. Primero cuentan las operaciones reales.

## Preguntas fijadas

1. ¿Las señales que el filtro de costos descarta habrían ganado más o menos que las operadas?
2. ¿Cuánto se mueve el precio a favor, antes de costos, a 1, 4, 7, 24, 72 y 168 horas de la señal? ¿Supera
   el costo principal en algún plazo? ¿Y 2.2%? Sin stop ni objetivo, y sin señales superpuestas dentro de cada plazo.
3. ¿Cambia por familia, moneda, año o volatilidad (tercios calculados en el tramo de diseño)?

Se reporta número de operaciones, bruto y neto promedio en puntos básicos, costo contra bruto, profit factor,
porcentaje de ganadoras, ganancia promedio de las ganadoras, pérdida promedio de las perdedoras, años positivos y un intervalo del 95% por remuestreo de semanas completas.

## Cómo se optimiza

1. Con el tramo de diseño se escribe una enmienda en este archivo, **antes de correr ninguna versión nueva**. La
   enmienda fija la lista cerrada de versiones, los costos y la regla para elegir una sola.
2. Todas las versiones de la lista cuentan como ideas probadas y se reportan, ganen o pierdan.
3. La elegida se compara una sola vez con la actual en el tramo de prueba. Reemplaza a la actual solo si:
   - su neto después de costos es mayor que $0 y mayor que el de la actual,
   - su caída máxima no es mayor que la de la actual, o su neto dividido entre caída máxima es mayor que 1,
   - tiene al menos 30 operaciones,
   - su pérdida promedio, después de costos, es menor que su ganancia promedio después de costos (pedido de
     Victor del 22 de diciembre),
   - su costo no supera la mitad de su ganancia bruta.
4. Si no pasa, la actual no se cambia y se dice que perdió. No se ajusta y se vuelve a probar en ese tramo.
5. **Pasar es un filtro, no la prueba final.** El tramo de prueba no está limpio: el 2 de diciembre ya se
   evaluaron ahí la regla de 200 días y el apalancamiento en BTC, y las reglas actuales ya se vieron perder $11.38
   entre junio y noviembre de 2026. No pasar descarta la versión. Pasar solo da derecho a una prueba nueva en papel
   con datos futuros, con sus reglas escritas antes, y solo esa puede confirmar la ventaja.
6. Nada de esto autoriza dinero real.

## Meta de Victor: ganar de forma consistente cada mes (22 de diciembre, antes de ver resultados)

Toda versión reporta, además del total, cuántos meses terminaron en positivo, en negativo y sin operaciones, el
peor mes y la racha más larga de meses perdedores. Si dos versiones de la lista cumplen las condiciones en el tramo
de diseño, se prefiere la que tenga mayor porcentaje de meses positivos, contando los meses sin operaciones como no
positivos. Cada versión nueva cuenta como una idea probada, aunque pierda.

## Candidatos pedidos por Victor (22 de diciembre, antes de ver resultados)

Entran en la lista cerrada de la enmienda. Cada variante cuenta como una idea probada.

- **Relación 3 a 1:** objetivo a tres veces la distancia del stop, por ejemplo arriesgar $200 para buscar $600.
  Sin apalancamiento, con $1,500 eso es -13.3% o +40%, así que necesita operaciones de días o semanas.
- **Apostar más cuando la señal es buena:** tamaño según una medida de calidad definida solo con el tramo de
  diseño. Solo tiene sentido si el shadow log muestra que esa medida separa buenas de malas señales.

- **Stop loss siempre:** toda versión nueva lleva stop, también las apalancadas. El análisis de diseño repite las
  mismas señales con el stop a 0.5, 0.75, 1, 1.5 y 2 veces la distancia actual, sin mover el objetivo. Si el precio
  abre por debajo del stop, se sale a ese precio de apertura, peor que el stop, y se cobra el costo completo.
  Es un análisis para diseñar. Si un stop distinto entra en la enmienda, cuenta como otra idea.
- **Apalancamiento, solo simulado:** 1x, 2x, 3x y 5x. $1,500 es el margen, así que a 3x la posición es de $4,500.
  Comisión, spread y deslizamiento se cobran sobre la posición completa. Se incluyen financiamiento y
  liquidación. El financiamiento es un supuesto: 10% anual sobre lo prestado, igual que en
  `docs/btc_trend_leverage_preregistration.md`. Binance.US no parece ofrecer margen ni futuros (fuentes de
  terceros, sin confirmar en su sitio), así que todo resultado con apalancamiento es **hipotético**: une el
  costo de un sitio con un producto que ese sitio no ofrece.
  Primero se elige la mejor versión a 1x. Los otros niveles se prueban en el tramo de diseño solo sobre esa versión,
  y cada nivel cuenta como una idea. Un nivel mayor se elige solo si gana más en neto, no empeora el neto
  dividido entre la caída máxima y no tiene liquidaciones. Si no, queda 1x. La versión 1x se reporta siempre.

## Aislamiento

El análisis lee el historial congelado `data/snapshots/coinbase-phase6d` y escribe en `data/reports/shadow-log`. No
toca la prueba de 28 días que está corriendo.

## Enmienda 1: lista cerrada de versiones (22 de diciembre de 2026)

Escrita después de ver el tramo de diseño y antes de correr ninguna versión con el motor completo ni abrir el tramo de
prueba.

**Lo que mostró el diseño** (69,967 señales, `data/reports/shadow-log/design`): las tres carteras actuales perdieron
$14,865 en 11,258 operaciones. Bruto $23,340, costos $38,205. Salir a las 7 horas corta la operación antes de que el
movimiento cubra el costo. Las señales descartadas habrían ido peor que las operadas. Un barrido exploratorio de
5 stops, 3 objetivos, 4 plazos, con y sin salida por señal, en 3 familias (**360 combinaciones, todas cuentan como miradas**)
mejora con 7 días y sin objetivo. Casi la mitad de esa ganancia viene de 2017 y parte es la subida general del mercado.

**Versiones.** Todas usan las señales, filtros y costos actuales, stop fijo, máximo 168 horas y ninguna salida por
señal. Una cartera de $10,000, $1,500 por operación, 1x.

| Versión | Señal | Stop | Objetivo | Condición extra |
|---|---|---|---|---|
| T1 | tendencia | actual | ninguno | |
| T2 | tendencia | 1.5 veces el actual | ninguno | |
| T3 | tendencia | actual | 3 veces el stop | |
| T4 | tendencia | actual | ninguno | cierre sobre su promedio de 200 días |
| M1 | impulso | actual | ninguno | |
| M2 | impulso | 1.5 veces el actual | ninguno | |
| M3 | impulso | actual | 3 veces el stop | |
| M4 | impulso | actual | ninguno | cierre sobre su promedio de 200 días |

- T4 y M4 son la forma de "apostar más cuando la señal es buena": $1,500 si es buena y $0 si no. El promedio de 200 días
  separó mejores y peores señales en el diseño. El motor no admite tamaño distinto por señal.
- Versión actual: las tres carteras de hoy con los mismos $10,000 y costos. Hay que superar a la mejor de las tres.
- Actual y nuevas corren seguidas de principio a fin de cada tramo, sin reiniciar cada 28 días, para poder comparar igual.

**Selección en el diseño:** entre las que cumplen todas las condiciones de "Cómo se optimiza", gana la de mayor porcentaje
de meses positivos. Empate: mayor neto dividido entre caída máxima. Si ninguna cumple, no se abre el tramo de prueba.
Después se prueban 2x, 3x y 5x solo sobre la elegida, con la regla ya escrita. Total: 8 versiones y 3 niveles.

**Se reporta también:** el neto sin 2017, y lo que habría ganado tener siempre el mismo dinero promedio invertido
en las monedas disponibles, a partes iguales. Si la versión no supera eso, su ganancia es del mercado y no de la señal.

**Notas técnicas antes de los resultados:**

- "Sin objetivo" se programa como un objetivo a 11 veces el precio, que nunca se alcanza en 7 días. Con 101 veces, el
  filtro de costos del motor rechazaba todas las órdenes.
- El motor conserva sus límites actuales: 4 posiciones abiertas, 3 operaciones por día y **parada definitiva al caer 30%**
  desde el máximo. En una corrida seguida, una cartera que se para no vuelve a operar. Se reporta cuál se paró.
- **Orden aceptado por Victor el 22 de diciembre:** historial, después dinero ficticio en vivo con precios nuevos, y solo si
  gana ahí se habla de dinero real. La apuesta mayor y el apalancamiento se miden en el historial, pero no se encienden
  antes de que gane la versión base a 1x.
- **Financiamiento corregido antes de correr ningún nivel:** el motor solo admite apalancamiento en cripto con sus propias
  reglas de futuros perpetuos, así que el 10% anual sobre lo prestado no se podía usar. Se usan las del motor, también
  supuestas: 0.01% de la posición completa cada 8 horas (cerca de 11% al año), margen de mantenimiento de 4.5% y 0.50%
  de cargo si hay liquidación. Sigue siendo hipotético.

## Resultado del diseño a 1x (22 de diciembre de 2026, 4:23 PM)

Datos en `data/reports/shadow-log/design/candidates.json`. Las tres carteras actuales se pararon por caer 30%. T3 no cumple
(caída y costo). T1, T2, T4, M1, M2, M3 y M4 cumplen todas las condiciones. Por la regla escrita, la mejor a 1x es **M2**:
61.1% de meses positivos, neto $35,039, caída máxima $8,103, 1,749 operaciones. Sin 2017, el neto es $16,821. Tener el mismo
dinero promedio en el mercado habría dado $29,134 antes de costos.

Falta correr M2 a 2x, 3x y 5x en el diseño. **El tramo de prueba sigue sin abrir.**

**Nota técnica antes de ver ningún nivel (6:30 PM):** el motor exige un precio en cada hora de financiamiento y al historial le
faltan horas, sobre todo antes de 2023. Para 2x, 3x y 5x las horas que faltan repiten el último cierre con volumen cero, y con
volumen cero no se puede entrar. M2 a 1x se repite con esos mismos datos y los niveles se comparan contra esa corrida.
La versión 1x del tramo de prueba usa los datos originales.

## Enmienda 2: versión elegida (22 de diciembre de 2026, antes de abrir el tramo de prueba)

| M2 en el diseño | 1x (mismos datos) | 2x | 3x | 5x |
|---|---|---|---|---|
| Neto | $35,674 | $45,195 | $53,637 | $32,625 |
| Caída máxima | $8,103 | $21,135 | $28,915 | $18,556 |
| Neto entre caída máxima | 4.40 | 2.14 | 1.86 | 1.76 |
| Liquidaciones | 0 | 1 | 0 | 2 |
| Se paró por caer 30% | no | no | sí | sí |

Ningún nivel cumple la regla: todos empeoran el neto dividido entre la caída máxima. Queda 1x.

**Elegida: M2 a 1x.** Impulso, stop 1.5 veces el actual, sin objetivo, máximo 168 horas, sin salida por señal. Se corre una sola
vez, junto con las tres carteras actuales, del 1 de julio de 2024 al 28 de noviembre de 2026. Las condiciones son las de "Cómo se
optimiza", sin cambios. Ideas contadas: 8 versiones, 3 niveles y 360 combinaciones exploradas.

## Resultado de la prueba única (22 de diciembre de 2026, 6:43 PM): M2 NO PASA

1 de julio de 2024 a 28 de noviembre de 2026. Datos en `data/reports/shadow-log/test/M2-x1.json`. Sin posiciones encimadas.

| | M2 | Mejor actual (reversión) |
|---|---|---|
| Operaciones | 204 | 410 |
| Bruto / costos / neto | $2,821 / $733 / **$2,088** | $462 / $1,395 / -$933 |
| Profit factor | 1.19 | 0.81 |
| Caída máxima | **$5,107** | $1,050 |
| Neto entre caída máxima | **0.41** | -0.89 |
| Años positivos | 1 de 3 | 0 de 3 |
| Meses positivos | 6 de 29 | 10 de 29 |

- Condición fallada: caída. Es mayor que la de la actual y el neto entre caída máxima no supera 1. Las demás se cumplen.
- M2 se paró en abril de 2025 por caer 30% y pasó 19 meses sin operar. Noviembre de 2024 dio $3,896: sin ese mes habría perdido.
- Intervalo del 95% del neto, por semanas: -$5,240 a $10,412. No se distingue de cero.
- Mismo dinero promedio en el mercado: $416 antes de costos. Con costos de 1.55%: -$1,903. Con Robinhood: -$3,899.
- La versión actual no se cambia y M2 no se ajusta ni se vuelve a probar en este tramo. El tramo ya se usó.
