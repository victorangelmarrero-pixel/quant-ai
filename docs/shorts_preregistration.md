# Shorts con dinero ficticio: prerregistro

Escrito el 22 de diciembre de 2026, antes de correr nada con precios reales y antes de ver ningún resultado de esta
prueba. Victor preguntó si Quant AI puede ganar también cuando detecta una bajada. Todo es simulación con historial:
sin órdenes, sin cuentas, sin credenciales y sin tocar las pruebas que corren.

## Lo que ya se sabía

- Las reglas actuales ya detectan bajadas. En el tramo de diseño hubo 119,919 avisos de venta, sin contar cuánto
  habrían ganado (`data/reports/shadow-log/design/manifest.json`). Muchos son el mismo aviso repetido cada hora.
- El bot actual, solo compra, perdió $14,865 en 11,258 operaciones en ese tramo (tres carteras, 0.24%).
- Una estrategia distinta con shorts en BTC (H-AR3-LS, `STRATEGY_REGISTRY.md`) falló: acertó 48% de los shorts antes
  de costos. Esa prueba miró BTC en 2022-2026, así que el tramo final de abajo no está limpio.

## Producto simulado

Un short no se puede hacer con compra simple. Se simula un **futuro perpetuo**, con las reglas `perp` que el proyecto ya
tenía en `src/quant_ai/config.py`. Los precios son los de compra simple de Coinbase, porque no hay historial propio de
perpetuos: es una aproximación. Que un residente de Puerto Rico pueda abrir esa cuenta está **sin confirmar**.

## Dinero

- Cuenta ficticia de $10,000, posición de $1,500, que baja si la cuenta pierde (15% de lo que quede).
- En perpetuos se dejan $750 de garantía por cada posición de $1,500, porque el motor exige al menos 2x. La
  posición no se agranda: sube o baja lo mismo que una compra de $1,500.
- Cuenta nueva cada año calendario, para que el freno del 30% de un año no apague los siguientes.

## Reglas

Mismo motor, señales, filtros y límites que la prueba en vivo `crypto-1500`: 7 monedas (BTC, ETH, SOL, XRP, DOGE, ADA,
LINK), velas de 1 hora, máximo 4 posiciones, 3 entradas por día, 20% de reserva y freno al caer 30%. La señal se
conoce al cierre de la vela y se entra en la apertura siguiente. **Una sola posición por moneda**: no hay compra y
short a la vez, y no se voltea una posición; primero se cierra. Todo short lleva stop por encima del precio.

| Base | Señal | Salida |
|---|---|---|
| B1 | tendencia | la actual: stop, objetivo, señal o 7 horas |
| B2 | reversión a la media | la actual |
| B3 | impulso | la actual |
| B4 | tendencia | stop actual, sin objetivo ni salida por señal, máximo 7 días |
| B5 | impulso | stop actual, sin objetivo ni salida por señal, máximo 7 días |

B4 y B5 copian T1 y M1 de la enmienda 1 del shadow log. "Sin objetivo" en un short es una bajada del 90%.

Cada base se corre de cuatro formas:

- **A, control:** el bot de hoy, solo compra, compra simple.
- **B, control:** solo compra, pero en perpetuos. Separa el efecto de cambiar de producto del efecto de los shorts.
- **C, la propuesta:** compra cuando ve subida y short cuando ve bajada, en perpetuos.
- **D, diagnóstico:** solo shorts.

Cuentan como ideas probadas las 5 C y las 5 D: **10 ideas**. Se reportan todas, ganen o pierdan.

## Costos

| | Compra simple | Perpetuo |
|---|---|---|
| Comisión por lado | 0.02% | 0.10% |
| Medio spread + deslizamiento por lado (supuestos) | 0.10% | 0.10% |
| Ida y vuelta | 0.24% | **0.40%** |
| Financiación | no hay | 0.01% cada 8 horas, **siempre en contra**, en compra y en short |
| Liquidación | no hay | mantenimiento 4.5%, multa 0.50% |

En la realidad la financiación a veces le paga al short. Aquí nunca se cuenta esa ganancia, porque no hay historial para
saber cuándo pasó. El costo principal no se cambia después. Con las mismas operaciones se recalcula, sin que decida:

1. **Comisión publicada por Robinhood** (0.005% de comisión y 0.005% de la plaza por lado): 0.22% ida y vuelta.
2. **Lo anterior más el cargo de NFA de $0.01 "por contrato" por lado**, si un contrato fuera una moneda. No está claro.
   En DOGE o ADA eso sería carísimo, así que hay que confirmarlo.
3. **Subida brusca:** 0.50% adicional en cada short que sale por stop.
4. **Financiación cinco veces mayor.**

## Riesgos que se miden

- Si el precio abre por encima del stop, el short sale a esa apertura, peor que el stop.
- Si en la misma vela se tocan stop y objetivo, cuenta el stop.
- La liquidación se revisa cada hora con el máximo de la vela. Se reporta cuántas hubo y la peor operación.

## Datos y períodos

Copia congelada `data/snapshots/coinbase-phase6d`. Se quita una vela solo si su apertura es menos de la mitad o más
del doble tanto del cierre anterior como de la apertura siguiente (la regla de `docs/bot_costs_study_preregistration.md`).

| Tramo | Fechas (UTC) | Uso |
|---|---|---|
| Diseño | inicio del historial a 2024-06-30 | elegir una versión |
| Prueba fuera de muestra | 2024-07-01 a 2026-11-28 | una sola evaluación, solo si una versión pasa el diseño |
| Reservado | desde 2026-11-29 | no se carga |

La prueba fuera de muestra **no está limpia**: otras reglas ya se miraron ahí. No pasar descarta la idea; pasar solo da
derecho a una prueba nueva con dinero ficticio y precios futuros.

## Criterio de éxito

Una versión C pasa un tramo solo si cumple todo, después de costos y financiación:

1. Neto mayor que $0, mayor que A y mayor que B de su misma base.
2. Su versión D gana por sí sola: neto mayor que $0 y profit factor mayor que 1.
3. Al menos 30 shorts cerrados en C.
4. Profit factor de C mayor que 1 y más de la mitad de los años en positivo.
5. Pérdida promedio menor que ganancia promedio.
6. Caída máxima no mayor que la de A, o neto dividido entre caída máxima mayor que 1.
7. Costos más financiación no superan la mitad de la ganancia bruta.
8. Ninguna liquidación.
9. Retornos diarios de D y A con correlación menor que 0.5.

El neto usa el valor de la cuenta al final de cada año, con lo que quede abierto a precio de mercado. Las medidas por
operación usan las cerradas. Los años sin operaciones cuentan como no positivos.

Si pasan varias en el diseño, se elige la de mayor porcentaje de meses positivos; empate, mayor neto dividido entre caída
máxima. Se anota aquí como `Elegida: <base>` antes de abrir la prueba fuera de muestra. **Si no pasa ninguna, esa
prueba no se abre** y la conclusión es que estos shorts no ayudan al bot. No se ajusta y se repite.

## Ensayo permitido antes de la corrida completa

Datos inventados para comprobar las cuentas, y un bloque real fijo de 28 días, del 1 al 28 de enero de 2022, con B1. De ese
bloque solo se miran duración, número de operaciones, comprobaciones y una operación de ejemplo (el primer short
cerrado). No se imprime si el bloque ganó o perdió.

## Verificación

Antes de reportar, en todos los registros: ninguna operación empieza antes de cerrar la anterior de esa moneda, nunca más de
4 abiertas, todo short tiene el stop arriba, bruto menos costos menos financiación da el neto. Además, la forma A debe
dar operación por operación lo mismo que `phase7.engine._portfolio`, el código de la prueba en vivo.

## Qué se podrá concluir

- Si falla: estas señales de bajada, con estas salidas y costos, no sirven. No dice nada de otras señales.
- Si pasa: vale la pena una prueba con dinero ficticio y precios futuros. No demuestra ganancias futuras.
- En ningún caso autoriza dinero real, apalancamiento mayor ni abrir cuentas.

## Enmienda 1: cortes del exchange (23 de diciembre de 2026)

Escrita después de que la corrida se detuviera en la parte 13 de 200 y **antes de mirar ningún resultado**, ni siquiera de las
12 partes terminadas. El motor se detiene si toca cobrar financiación y falta el precio de esa hora, porque Coinbase
tuvo cortes. Desde ahora se cobra sobre el último precio conocido. No se inventan velas: la posición sigue abierta y sale en la
primera apertura que exista, como ya hacía el motor.

El cambio vive en una copia privada dentro de `scripts/research_shorts.py`; el motor compartido no se toca. Señales, costos, períodos y
criterio de éxito siguen iguales. Las 12 partes anteriores se descartan sin leerlas y se repite todo desde cero.
