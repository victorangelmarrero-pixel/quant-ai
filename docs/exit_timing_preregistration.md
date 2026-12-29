# Cuándo salir y si conviene entrar antes: prerregistro

Escrito el 24 de diciembre de 2026, antes de correr nada de esto. Solo historial y dinero ficticio. La prueba T4 en vivo no
cambia. Una versión mejor sería una prueba aparte y necesitaría el sí de Victor.

## Preguntas de Victor

1. ¿Vender en 7 días o menos es buena regla? 2. ¿El mejor momento de salir depende de la moneda, su volatilidad y su
liquidez? 3. ¿Ayuda entrar antes, sin esperar al promedio de 200 días?

## Datos

Los de `position_size_preregistration.md`, con $1,500 por compra y 0.24% ida y vuelta. Dos partes:

- **Escoger:** 2015-07-10 a 2019-12-31.
- **Comprobar:** 2020-01-01 a 2024-06-30, con una cuenta nueva de $10,000.

Julio de 2024 a noviembre de 2026 no se abre. Las dos partes ya se habían visto en estudios anteriores con otras versiones
(T1, L1500 y la propia T4), así que "comprobar" separa los años pero no es un período virgen.

## Parte A: descripción, no decide nada

Señales de T4, cada moneda por separado, sin límite de cartera, una posición por moneda a la vez, con el stop actual. Plazo
máximo de 1, 2, 3, 5, 7, 10, 14, 21, 30, 45, 60 y 90 días. Se reporta por parte: operaciones, neto promedio por
operación, neto total con $1,500 por compra, neto por día dentro y lo que quedó por encima de la subida promedio de esa
moneda en la misma parte. Intervalo de 95% remuestreando meses. También por moneda, por tercio de volatilidad
(desviación de los retornos de 1 hora en 30 días) y por tercio de liquidez (dólares negociados por hora, promedio de 30
días). Los cortes de los tercios salen solo de las señales de "escoger".

## Parte B: reglas, lista cerrada de 8 versiones

Mismo motor, límites y stop de T4. Cambia solo lo indicado.

| Versión | Cambio |
|---|---|
| H3, H14, H30 | aguanta hasta 3, 14 o 30 días en vez de 7 |
| HV | el plazo depende del tercio de volatilidad al comprar |
| HL | el plazo depende del tercio de liquidez al comprar |
| X100, X50 | promedio de 100 o 50 días en vez de 200 (entra antes) |
| X0 | sin promedio (entra antes) |

**Cómo salen los plazos de HV y HL:** para cada tercio, el plazo de 3, 7, 14 o 30 días con mayor neto total en la Parte A,
usando solo los años de "escoger". Lo calcula el programa y lo guarda antes de correr "comprobar". No se ajusta a mano y no
hay un número por moneda.

**Escoger una:** en 2015-2019, entre las que no se paran por caer 30% y tienen mayor ganancia anual y mayor ganancia
anual entre peor caída que T4, la de mayor división. Si ninguna, T4 queda igual.

**Comprobar:** esa versión mejora a T4 solo si en 2020-2024 cumple lo mismo contra T4, con al menos 30 operaciones, costo no
mayor que la mitad del bruto, pérdida promedio menor que ganancia promedio y neto mayor que tener el mismo dinero promedio
en las monedas. Se reportan las 8 en las dos partes, pero solo cuenta la escogida. No se escoge otra después de ver 2020-2024.

Los plazos por compra se programan subiendo el stop y bajando el objetivo hasta el último cierre cuando se cumple el plazo, para
que venda en la siguiente apertura. Se comprueba que con 7 días fijos dé casi lo mismo que T4.

## Enmienda 1: salir por lo que hace el mercado (24 de diciembre de 2026)

La pidió Victor: que la salida la decida el comportamiento del precio y los patrones que se repiten, no los días. Escrita
después de ver las tablas de la Parte A y antes de correr ninguna cartera de la Parte B. Añade 6 versiones; la lista
queda en **14**. Todas llevan la entrada y el stop de T4, sin plazo de 7 días (tope técnico de 60 días) y no compran si la señal
de salida ya está activa. Venden en la apertura siguiente al cierre que da la señal. Números redondos, sin probar otros.

| Versión | Vende cuando |
|---|---|
| R1 se rompe la tendencia | el cierre baja de su media exponencial de 200 horas |
| R2 se rompe el piso | el cierre baja del mínimo de los 7 días anteriores |
| R3 pierde fuerza | el cierre está por debajo del de hace 7 días |
| R4 salto de volatilidad en bajada | la volatilidad de 24 horas pasa 2 veces la de 30 días y el precio bajó en 24 horas |
| R5 volumen de venta | el volumen de 24 horas pasa 2 veces el promedio de 30 días y el precio bajó en 24 horas |
| R6 patrones que se repiten | situaciones parecidas del pasado terminaron, en promedio, bajando en las siguientes 24 horas |

**R6:** cada hora con precio sobre su promedio de 200 días se clasifica en 27 situaciones: tercio del movimiento de 7 días, de la
volatilidad de 24 horas entre la de 30 días y del volumen de 24 horas entre el de 30 días. Cortes y promedios salen solo de
2015-2019, todas las monedas juntas. Para que no se califique con sus propios datos, cada año de 2015-2019 usa los promedios
de los otros años. En 2020-2024 usa los de 2015-2019 completos. Una situación con menos de 200 horas no vende.

El stop que sube ya se probó (`entry_exit_preregistration.md`) y cuenta como probado. La forma de escoger una entre las 14 y
de comprobarla no cambia.

## Corrección de datos (24 de diciembre de 2026)

Se detectó con las tablas de la Parte A vistas y antes de ver ninguna cartera de la Parte B. Una vela de BTC del 15 de abril de 2017, 23:00 UTC, abre a $0.06, un precio que no existió. Les cobró una pérdida
total falsa a las versiones que tenían BTC en ese momento. Se quita con la regla ya escrita en `bot_costs_study_preregistration.md`
(apertura menor que la mitad o mayor que el doble de los dos precios vecinos) y se corre todo de nuevo, también la base. La
caída máxima ahora usa todas las marcas de la hora, no solo la última. Las definiciones y los números de las versiones no
cambian. Resultados con la vela mala guardados en `data/reports/exit-timing-study-bad-candle/`.

Aclaración: además de caer 30%, el motor se detiene para siempre si la cuenta pierde 20% en un día.

## Resultado (24 de diciembre de 2026)

**0 de 14 confirmadas; T4 queda igual.** En 2015-2019 la regla escogió X0 (entrar sin promedio). En 2020-2024 ganó más
($13,347 contra $10,942) pero con peor caída ($5,048 contra $3,064) y peor división (1.04 contra 1.20), así que no pasa.

Neto / peor caída / ganancia anual entre peor caída %:

| Versión | Escoger 2015-2019 | Comprobar 2020-2024 |
|---|---|---|
| T4 | $17,144 / $1,824 / 2.20 | $10,942 / $3,064 / 1.20 |
| H3 | $11,533 / $1,631 / 2.46 | $3,324 / $4,132 / 0.27 |
| H14 | $18,282 / $4,153 / 1.72 | $12,567 / $3,708 / 1.21 |
| H30 | $21,003 / $3,291 / 2.11 | $14,167 / $6,318 / 0.85 |
| HV | $20,995 / $3,291 / 2.11 | $14,157 / $6,320 / 0.85 |
| HL | $20,702 / $2,731 / 2.09 | $13,324 / $3,793 / 1.14 |
| X100 | $17,231 / $1,824 / 2.21 | $8,831 / $3,921 / 0.76 |
| X50 | $15,908 / $2,363 / 2.16 | $15,664 / $3,037 / 1.86 |
| X0 (escogida) | $18,407 / $2,636 / 2.44 | $13,347 / $5,048 / 1.04 |
| R1 | $15,669 / $1,830 / 2.19 | $10,920 / $3,626 / 1.05 |
| R2 | $18,004 / $9,092 / 0.94 | $18,037 / $4,049 / 1.34 |
| R3 | $18,411 / $2,481 / 1.94 | $9,159 / $3,221 / 0.94 |
| R4 | $12,960 / $4,130 / 1.26 | $12,128 / $5,391 / 0.89 |
| R5 | $13,222 / $2,976 / 1.69 | $5,787 / $5,730 / 0.38 |
| R6 | $15,982 / $2,432 / 1.68 | $9,554 / $4,127 / 0.82 |

X50 y R2 salieron mejor que T4 en 2020-2024, pero en 2015-2019 no la superaron. Escogerlas ahora sería escoger mirando la
respuesta. Con los años corregidos, HV escogió 30 días para los tres tercios: la volatilidad no separó plazos. HL escogió 30, 30
y 7 (7 para las más líquidas) y no superó a T4 en 2020-2024.

R6 falló al arrancar por un error de programa (KeyError) y se corrió después de corregirlo, sin cambiar su regla. La prueba con 7
días fijos dio casi lo mismo que T4 ($17,130 y $10,917). 24,793 operaciones revisadas entre los dos estudios, 0 superpuestas.
