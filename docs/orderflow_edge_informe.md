# Order flow: ¿predice, cuánto dura y da tiempo? Resultado

25 de diciembre de 2026. Investigación solamente. No se envió ninguna orden, ni de práctica.

## En corto
- **Sí anticipa, muy poco.** La señal más fuerte es el desbalance en el mejor precio del NQ. Cuando el precio se mueve en los siguientes 100 ms,
  acierta 69 de cada 100 veces, y se repitió en el día guardado.
- **No alcanza para pagar el costo.** Esa señal mueve $1.69 por contrato. Entrar y salir cuesta $13.85.
- **Tampoco da tiempo.** Pierde la mitad en 86 ms, justo lo que tardaría nuestra orden. Pero ni llegando al instante ganaría.
- **El OFI explica, no anticipa.** Explica 72% de lo que el precio hizo en ese mismo segundo y 0% de lo que hace después.
- **Ninguna señal quedó aprobada.** Ninguna debe pasar a práctica ni a dinero real.

## Qué se probó
| | NQ | QQQ |
|---|---|---|
| Datos | Cada orden, 4, 5 y 6 de junio de 2024 | Mejor precio, 10 días de noviembre de 2026, una hora al día |
| Diseño / prueba / día guardado | 4 / 5 / 6 de junio | 2 al 6 / 9 al 13 / no hay |
| Señales con datos | 45 | 32 |
| Pruebas de señal por plazo | 675 | 480 |
| Versiones de operación | 720 | 512 |
| Modelos y piezas | 87 | 72 |

Se suman a las 206,597 configuraciones del laboratorio y a las 19 del estudio de HFT. La primera corrida, con dos errores de la prueba, también se
guardó (`nq-test-v1.json`, `qqq-v1.json`).

## Resultado de las 45 señales en NQ
| Resultado | Señales |
|---|---|
| No cubre los costos | 35 |
| Rechazada: ganó el día de prueba y no el guardado | 5 |
| Sobreajustada: predijo un día y no lo repitió (absorción de 10 y 60 s) | 2 |
| Sin evidencia | 2 |
| Solo explica (órdenes retiradas, 10 s) | 1 |
| Ventaja comprobada | 0 |

"No cubre los costos" quiere decir que predice algo, pero ninguna de sus versiones ganó con claridad (t > 2), ni llegando al instante. Algunas tienen un promedio
positivo con pocas operaciones, que es lo que da el azar cuando se prueban 720.

**Las que más anticipan**

| Señal | Mueve | Cuando llegamos | Cuesta | Pierde la mitad en |
|---|---|---|---|---|
| Desbalance en el mejor precio | $1.69 | $0.84 | $13.85 | 86 ms |
| Microprecio | $1.30 | $0.37 | $13.85 | 38 ms |
| Desbalance en 5 niveles | $2.90 | $2.54 | $13.85 | 3 s |
| OFI sin que el precio responda, 1 s | $4.66 | $4.49 | $13.85 | más de 5 s |

**El día guardado.** De 720 versiones, 9 ganaron con claridad el 5 de junio. El 6 de junio, 8 perdieron y 1 ganó $5.18 por operación con t de 0.49, que no
se distingue de cero. Sharpe corregido por la cantidad de intentos: 0%.

**QQQ.** El desbalance, el microprecio y el OFI de 1 segundo repiten lo mismo: anticipan y no cubren el costo. 15 señales quedan en "faltan datos": 13 porque el
archivo no trae cada orden ni 5 niveles, y 2 porque ganaron en la prueba sin un día guardado que lo confirme.

## Retraso medido
| Tramo, medido con mensajes públicos de Coinbase desde esta Mac | Normal | 1 de cada 20 veces |
|---|---|---|
| Llega el dato | 45 ms | 130 ms |
| Calcular la señal | menos de 0.01 ms | menos de 0.01 ms |
| Sale la orden (media ida y vuelta) | 44 ms | 74 ms |
| **Total, dos horas de grabación** | **88 ms** | **204 ms** |

Las simulaciones usaron 86 y 218 ms, medidos en los primeros minutos y fijados antes de abrir el día guardado. La diferencia de 2 ms no cambia nada.

El reloj de la Mac puede tener un error de hasta 37 ms. Los resultados no dependen de eso: tampoco se gana con 0 ms.

No se conoce el tiempo de acuse, llenado y revisión del bróker: solo se sabe enviando órdenes. Se contó como cero, a favor de las señales.

## Monedas
Libro público de Coinbase, 25 de diciembre de 2026, 100 minutos útiles: la primera mitad para aprender y la segunda para medir. Es solo una medida: un
rato de un día feriado no puede aprobar nada, y no se simularon operaciones.

| Moneda | Señales que anticipan, de 36 | Mayor movimiento | Costo de entrar y salir que usa el bot |
|---|---|---|---|
| BTC | 32 | 0.005% | 0.24% |
| ETH | 21 | 0.001% | 0.24% |
| SOL | 13 | 0.002% | 0.24% |

El desbalance se repite en las tres (acierta 79%, 63% y 85% cuando el precio se mueve). Dura más que en NQ, de 0.4 a 2 segundos, así que ahí sí daría tiempo.
Pero el costo es unas 50 veces mayor que el mejor movimiento. Con tan pocos minutos, el control al azar pasa de 1% a 6% de las veces, más de lo
normal, así que el número de señales que anticipan está inflado. En una primera corrida el programa usó solo uno de los tres tramos; se corrigió y se guardó.

## Contexto, piezas y modelos
- El desbalance funciona casi igual con tendencia o rango, volatilidad alta o baja y cualquier hora. Con el diferencial abierto pierde fuerza. Ninguna
  señal funcionó solo en un contexto.
- El order flow anticipa más que las señales al azar, pero ninguna pieza (precio, operaciones, order flow, contexto o todo junto) ganó después de costos a 1 y 10 s.
  A 60 s solo "precio reciente" salió positivo ($7.77), con un solo día, y eso no es order flow.
- Árboles reforzados, bosque aleatorio y una red pequeña **no superaron** a ridge, que es una fórmula sencilla. XGBoost y LightGBM no están instalados; se usó
  el mismo método escrito dentro del laboratorio.

## Errores que encontré y corregí antes de abrir el día guardado
1. El 5 de junio a las 10:00:00 el mercado se pausó por un dato económico y el libro quedó cruzado 2.8 segundos. La simulación llenaba órdenes ahí. Lo delató
   una versión con costo casi de cero.
2. En QQQ, las señales de 5 niveles repetían las de un nivel. Ahora dicen "faltan datos".
3. En QQQ, el VWAP y la hora estaban mal calculados.

Después de abrirlo corregí una etiqueta: 5 señales que perdieron en el día guardado decían "faltan datos". Por la regla escrita son rechazadas. No cambió ningún número.

## Comprobaciones
- El libro reconstruido coincide con el lector independiente del laboratorio en 99.97% o más de los segundos, los tres días.
- Sin posiciones superpuestas en ninguna versión. Ejemplo real, 5 de junio: decide comprar a las 12:48:49.200, entra a las 12:48:49.286 a 18,993.00, sale a las
  12:48:59.286 a 18,990.25. Resultado: -$59.50.
- Con las señales corridas en el tiempo al azar pasa 0.08% de las pruebas. En ruido puro inventado, casi ninguna.

## Lo que falta
| Qué | Por qué |
|---|---|
| Plazos de 5 a 30 minutos | Un día no da 100 tramos separados |
| Aprobar cualquier señal | Hacen falta 60 días de libro completo y hay 3 |
| Desgaste en 7, 30 y 90 días | Hacen falta de 14 a 180 días |
| Order flow sobre las estrategias que ya existen | En 3 días hacen unas 3 operaciones cada una |
| Noticias, tasas, macro y otros mercados | 3 días de un solo mercado |
| Redes temporales y de libro profundo | Solo hay un día para entrenar |

**Qué prueba demostraría lo contrario.** Con 60 días de libro completo del NQ, la misma regla y estos mismos costos: alguna señal tendría que mover más de
$28 por contrato, el doble del costo, con t > 2. Hoy la que más se acerca de las cuatro principales mueve $4.66. Por eso no recomiendo pagar por esos datos ahora.

## Dónde está
Reglas: `docs/orderflow_edge_preregistration.md`. Código: `src/quant_ai/lab/flow/edge/`. Pruebas: `tests/test_lab_edge.py`. Resultados:
`data/lab/edge/results/`. Pantalla: `#flujo`.
