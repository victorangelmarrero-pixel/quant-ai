# Order flow: ¿predice, cuánto dura y da tiempo? Reglas escritas antes de correr

Escrito el 25 de diciembre de 2026, 7:45 PM (Puerto Rico), antes de calcular ninguna relación entre señales y precios futuros. Hasta aquí solo
se contaron mensajes y se comprobó que el libro se reconstruye bien. Investigación solamente: sin órdenes, ni de práctica.

Las cifras de los videos y artículos (por ejemplo, que el OFI "explica 65% del precio") son hipótesis. No se usan como probabilidad ni como meta.

## Datos y lo que permiten
| Datos | Qué hay | Para qué sirve | Para qué no |
|---|---|---|---|
| NQ, cada orden (Databento MBO) | 4, 5 y 6 de junio de 2024, 9:30 a 16:00 | Medir si predice y cuánto dura | Demostrar que gana |
| Monedas (BTC, ETH, SOL), libro público | Grabación de unas 2 horas en esta Mac, 25 dic 2026, día feriado | Medir retraso real y repetir la medida | Declarar ganadora |
| QQQ, cotizaciones y operaciones | 10 días de noviembre de 2026, si llegan del estudio de HFT | Repetir en otro mercado y otros días | Repetir sus 5 versiones |

El 4 de junio es **diseño** (se ajusta todo ahí), el 5 es **prueba** y el 6 es **reserva**: se abre una sola vez, con la lista ya cerrada.
Estos días ya se usaron para comprobar que los detectores del laboratorio funcionan, no para escoger señales por dinero. Nada desde el 28 de
noviembre de 2026 se abre de NQ ni de QQQ. La grabación de monedas de hoy es medición y no se usará para aprobar nada.

## Señales (todas se cuentan)
Definición exacta en `lab/flow/edge/features.py`. Signo positivo quiere decir "debería subir". Solo usan lo ocurrido hasta el momento de decidir.
- Con ventana de 1, 10 y 60 segundos: OFI, OFI normalizado, OFI entre profundidad, OFI de 5 niveles, desbalance de operaciones, aceleración del
  OFI, persistencia del OFI, divergencia OFI-precio, retiros, órdenes nuevas, reposición, absorción, agotamiento y el movimiento reciente del
  precio (control: no es order flow). 14 × 3 = 42.
- Del momento: desbalance de la mejor oferta, desbalance de 5 niveles y microprecio. 3.
- Total: 45 señales. Además, combinaciones lineales: mínimos cuadrados, ridge, lasso y logística.
- Control: las mismas 45 señales corridas en el tiempo al azar.

## Horizontes
10, 50, 100, 250 y 500 ms; 1, 2, 5, 10 y 30 s; 1, 5, 10, 15 y 30 min; y 1, 2, 5 y 10 cambios siguientes del precio medio.
Se decide cada 100 ms. **Un horizonte se declara "faltan datos" si el día de prueba tiene menos de 100 tramos que no se pisan** (con un día, de 5
minutos en adelante). En monedas de Coinbase (mensajes cada 50 ms), menos de 100 ms no se mide.

## Medidas
- **Explica:** R² contra el movimiento de la misma ventana. **Predice:** R² fuera de muestra (ajustado el día 4, medido el 5), correlación de rangos
  (IC), acierto de dirección, información mutua y movimiento promedio cuando la señal está en su 10% más fuerte. Explicar nunca suma como predecir.
- Incertidumbre: tramos de 5 minutos como unidad (78 por día), y 2,000 remuestreos por bloques.
- Muchas pruebas: Benjamini-Hochberg al 5% sobre todas las señales por todos los horizontes con datos. También se informa Bonferroni.
- Duración: retraso con el que la ganancia bruta cae a la mitad, horizonte de mayor fuerza, y mayor retraso con ganancia neta.

## Costos y retraso
- Se compra al precio de venta y se vende al de compra **que haya cuando la orden llegue**. Eso ya incluye diferencial y deslizamiento.
- Comisión ida y vuelta: NQ $4.50, MNQ $1.22 (los mismos del laboratorio sin su deslizamiento supuesto). MNQ usa precios de NQ, que lo favorece.
- Un contrato. Con más, se camina el libro mostrado y lo que no cabe queda sin llenar.
- Retraso: se mide en esta Mac con mensajes públicos (llegada, ida y vuelta, cálculo). Lo que solo se mide mandando órdenes (acuse y llenado del
  broker) queda "no disponible" y se cuenta como **cero**, a favor de la señal. Así, si algo falla, falla también en la realidad.
- Retraso realista = mediana medida de llegada + cálculo + media ida y vuelta. Pesimista = percentil 95. Se informan además 0, 1, 5, 10, 25, 50,
  100, 250, 500 ms, 1, 2 y 5 s como diagnóstico.

## Simulación de operaciones
Una posición a la vez. Entra cuando la señal pasa su percentil 90 o 99 del día de diseño (o el inverso para vender), sale a los 1, 10, 60 o 300
segundos. 45 señales × 2 umbrales × 4 salidas = 360 versiones a mercado, y las mismas 360 entrando con orden límite: al final de la cola mostrada,
se llena solo si se negocia todo lo que había delante o si el precio la atraviesa, y se cancela a los 10 segundos. Total: **720**, más las
combinaciones lineales. Se verifica que no haya posiciones superpuestas.

## Contexto
Definido con números en `context.py`: tendencia o rango, volatilidad, liquidez, hora, VWAP, máximo y mínimo de ayer, ruptura o rechazo, volumen
relativo y diferencial. Los cortes salen del día de diseño. Noticias, tasas, macro, geopolítica y otros mercados: faltan datos (3 días, un solo mercado).

## Quitar piezas
Modelo ridge en el mismo período: A solo precio reciente, B operaciones, C order flow completo, D contexto, E order flow y contexto, F quitar una
pieza a la vez, G señales al azar. Para las estrategias existentes: con 3 días hay unas 3 operaciones de cada una, así que se marca "faltan datos".

## Criterio y etiquetas (en este orden)
1. **FALTAN DATOS**: ningún horizonte con datos suficientes.
2. **PREDICE** si en algún horizonte: pasa Benjamini-Hochberg el día 5, mismo signo el día 4, R² fuera de muestra > 0, y el día 6 repite signo con
   p < 0.05. Si no predice: **SOLO EXPLICA** si su R² del mismo momento es ≥ 5%; **SOBREAJUSTADA** si era significativa el día 4 y falla el 5 o el 6;
   si no, **SIN EVIDENCIA**.
3. Si predice: **VENTAJA EJECUTABLE** exige, con el retraso realista, neto promedio > 0 con t por bloques > 2 los días 5 y 6, costo menor de la mitad
   del bruto, PBO < 5%, Sharpe corregido ≥ 95% y al menos 60 días de datos. Con 3 días lo máximo posible es "candidata, faltan datos".
4. **MUY RÁPIDA**: gana neto con 0 ms pero no con el retraso realista. **NEGATIVA DESPUÉS DE COSTOS**: no gana ni con 0 ms.
   **DEPENDE DEL CONTEXTO**: solo predice en un contexto y repite el día 6. **SE ESTÁ GASTANDO**: exige al menos 30 días de datos. **RECHAZADA**: el resto.

## Freno
Si ninguna versión tiene neto promedio > 0 el día 5 con el retraso realista, **no se entrenan** árboles, XGBoost, LightGBM ni redes: más complejidad añade
retraso y no puede arreglar un movimiento más pequeño que el costo. Se marcan "no se justifica" y se dice qué dato lo cambiaría.
No se compran datos.

## Ideas ya probadas que se suman a la cuenta
206,597 configuraciones del laboratorio y 5 versiones de QQQ (más 14 de monedas) del estudio de HFT.

---
# Enmienda 1 (25 dic 2026, 8:00 PM, antes de calcular ninguna relación con precios futuros)
- **Reloj.** La llegada se corrige con la hora de Apple (NTP), no con la de la casa de cambio, y la ida y vuelta se mide con una conexión ya abierta
  y fuera del filtro de seguridad de las herramientas, que añadía unos 40 ms. Las dos grabaciones anteriores (unos minutos) no se usan.
- **QQQ.** Llegaron los 10 días de noviembre (una hora por día, solo mejor precio). Diseño: 2 al 6. Prueba: 9 al 13. Estos días ya se usaron en el
  estudio de HFT con el desbalance, así que solo sirven como repetición, no como datos nuevos. Quién inició cada operación no viene: se deduce
  comparando con la cotización y se marca "deducido". Octubre no se abre.
- **QQQ no aporta** las señales de 5 niveles ni las de cada orden (retiros, órdenes nuevas, reposición): faltan datos.
- **Ideas de HFT contadas:** 19 versiones, 0 pasaron.
- **Costo de QQQ:** cargo SEC de $20.60 por millón y TAF de $0.000195 por acción vendida, como en ese estudio.

# Enmienda 2 (25 dic 2026, 7:48 PM, antes de calcular ninguna relación con precios futuros)
- **Retraso congelado.** Las simulaciones de NQ y QQQ usan el retraso medido con los primeros minutos de la grabación buena, que queda fijo en
  `latency.json`. Al terminar la grabación completa se vuelve a medir y se informa al lado; si cambiara una conclusión, se dice.
- **Reserva con candado.** El programa guarda la lista cerrada del 5 de junio y se niega a abrir el 6 dos veces.
- **Depende del contexto.** Benjamini-Hochberg sobre todas las señales que no predicen en general por todos los contextos, mismo signo en diseño y
  p < 0.05 con el mismo signo en la reserva.
- **Monedas:** primera mitad de la grabación contra la segunda, solo medida de predicción, sin simular operaciones.

# Enmienda 3 (25 dic 2026, 7:52 PM, DESPUÉS de ver el día de prueba y ANTES de abrir la reserva)
La primera corrida del 5 de junio se guarda en `nq-test-v1.json` y se cuenta. Se repite por errores de la prueba, no para mejorar un resultado:
- **Pausa del mercado.** Una versión mostraba un costo casi de cero, algo imposible. Causa: el 5 de junio a las 10:00:00 (dato económico) el libro
  estuvo cruzado 2.8 segundos, con el precio de compra hasta 227 ticks por encima del de venta. El mercado no estaba negociando y la simulación llenaba
  órdenes ahí. Ahora esos estados no son precios, y una orden que llega durante la pausa se llena con el primer precio válido al reabrir.
- **QQQ sin 5 niveles.** Las dos señales de 5 niveles salían repetidas del primer nivel. Ahora quedan "faltan datos", como decía la enmienda 1.
- **El freno no se activó al pie de la letra:** hubo versiones con neto promedio > 0 el día 5 (con salida a 5 minutos y pocas operaciones). Por eso sí
  se comparan modelos más complejos, escritos en numpy dentro del laboratorio y sin instalar nada: árboles reforzados (el mismo método de XGBoost y LightGBM),
  bosque aleatorio y una red pequeña. Se ajustan solo con el 4 de junio (80% ajuste, 20% final para decidir cuándo parar, con separación).
  **Solo reemplazan a ridge si** su R² del 5 de junio lo supera por 0.002 o más, su correlación por bloques lo supera con t > 2, y su neto con
  el retraso realista es > 0 con t > 2. Si no, no se abre la reserva para ellos. Redes temporales y de libro profundo: con un solo día para
  ajustar, faltan datos.
- **Lista para la reserva:** toda señal que pasa el día 5 y toda versión con neto > 0 y t > 2 ese día con el retraso realista. Nada se añade después.

## Nota 4 (25 dic 2026, 9:50 PM, después de ver una primera corrida de monedas)
La primera corrida usó solo el tramo más largo de la grabación y dejó 20 minutos de prueba. La grabación tiene tres tramos (100 minutos útiles) por las dos
pausas de los bots, y la regla dice primera mitad contra segunda mitad. Se corrige para usar los tres tramos. La primera corrida se guarda
(`coin-*-v1.json`). Sigue siendo solo una medida: no aprueba nada.
