# Prueba del bot cripto con y sin IA (shadow log): prerregistro

Escrito el 22 de diciembre de 2026, antes de programar la prueba y antes de ver ningún resultado.
La huella SHA-256 de este archivo queda en el primer registro del diario de la prueba. Después de
arrancar no se cambia nada de aquí. Corregido el mismo día, todavía sin arrancar ni ver resultados: la
prueba corre en un servidor y la IA pasa de local a la API de Claude, para no depender de la Mac.

Cuenta como **una idea más** en `STRATEGY_REGISTRY.md`, gane o pierda.

## Pregunta

¿El debate de IA (alcista contra bajista, con un juez) mejora las operaciones que encuentran
las reglas, o solo estorba? La IA únicamente puede decir "no" a una operación. No crea operaciones,
precios ni tamaños.

## Lo que se sabía al escribir esto

- En los 28 días anteriores al 22 de diciembre ninguna versión del bot ganó (repetición con costos
  supuestos, hecha en otro hilo).
- Conteo de actividad sobre cuatro ventanas de 28 días del historial guardado (5 sep, 3 oct, 31 oct y
  28 nov de 2026 como fechas finales): las dos primeras tuvieron actividad (de 0 a 10 entradas por
  versión) y **las dos últimas tuvieron cero entradas**. El filtro de costos rechaza casi todas las señales.
  Por eso 28 días fijos podrían terminar sin ninguna operación que comparar.
- Ensayo técnico del programa sobre los 180 días del 1 de junio al 28 de noviembre de 2026, sin IA: las tres
  carteras juntas hicieron 33 operaciones, bruto -$0.78, costos $10.60 y neto -$11.38. `mean_reversion` no
  hizo ninguna. Con ese ritmo la prueba apenas llegaría a 30 decisiones en 180 días. No se cambió ningún
  criterio por este dato.
- Como las reglas pierden, una IA que diga "no" a todo parecería ganar. Los criterios de abajo lo impiden.

## Reglas base (iguales con y sin IA)

- Motor, señales, filtro de costos y motor de riesgo de `crypto-multi`, sin cambios.
- Monedas: BTC, ETH, SOL, XRP, DOGE, ADA, LINK y LTC contra USD, velas de 1 hora de Coinbase.
- Tres carteras ficticias separadas de $100, una por familia, con la primera configuración y salida
  fija de cada una: `trend_following-1-fixed`, `mean_reversion-1-fixed`, `momentum-1-fixed`. Se
  eligieron por ser la primera de cada familia, no por resultados.
- 15% por operación, máximo 7 horas, solo compras, sin apalancamiento, una posición por moneda en cada
  cartera.
- Costos supuestos: 95 puntos básicos de medio spread más 15 de deslizamiento por lado (2.2% ida y
  vuelta). No se usan cotizaciones de la otra prueba, para que ambas sean independientes.

## Qué es una decisión

Cada entrada que las reglas ejecutan en su cartera (familia, moneda, hora). Todas se simulan hasta su
salida, las apruebe la IA o no. Ese es el shadow log.

- **Sin IA:** todas las operaciones.
- **Con IA:** las mismas operaciones menos las que el juez rechazó (`no_trade`). Una rechazada vale $0.
- Si la IA falla o no responde en 24 horas, no hay veredicto y la operación se toma, igual que en el
  contrato de `docs/LOCAL_INTELLIGENCE.md`. No cuenta para el mínimo de decisiones.
- Se comparan las mismas decisiones. No se simulan entradas nuevas que habrían sido posibles por tener
  libre el dinero de una operación rechazada.

## Qué ve la IA

- Modelo `claude-opus-5-6` por la API de Claude, esfuerzo `medium`, para todos los papeles. El mismo modelo
  de principio a fin: si deja de estar disponible, no se cambia por otro y esas decisiones quedan sin
  veredicto. No se le envían datos personales ni de cuentas, solo números de mercado y titulares públicos.
- Tope de gasto: $10 por mes calendario, medido con el uso que informa la API. Al llegar al tope no se
  consulta más ese mes y las decisiones que venzan quedan sin veredicto.
- Números calculados por código con velas cerradas **hasta la hora de la entrada**: retorno de 24 h,
  momento de 20 velas, volatilidad de 24 h, volumen contra las últimas 50 velas, ADX de 14, caída desde
  el máximo de 48 h, retorno de 24 h de BTC y spread supuesto.
- Hasta 8 titulares públicos de las 48 h anteriores (RSS gratis de CoinDesk y Cointelegraph), primero
  los de la moneda y luego los generales de cripto. Solo cuentan los que ya estaban descargados antes de
  la entrada. Si no hay, el debate sigue sin noticias y queda anotado.
- La consulta se hace en la corrida siguiente, unos 72 minutos después de la entrada, pero la IA recibe
  solo lo disponible a la hora de entrada. El retraso queda escrito en cada registro.

Solo vale hacia adelante. No se evalúa sobre el pasado porque el modelo puede conocerlo.

## Cuándo se evalúa

Una sola vez, en la primera corrida que cumpla: al menos **28 días** y al menos **30 decisiones cerradas
con veredicto**. Límite: **180 días**. Si llega al límite sin 30, el resultado es "datos insuficientes"
y la IA no se adopta. Entran las decisiones cerradas en ese momento. El conteo se puede mirar antes;
los resultados parciales no cambian ninguna regla ni adelantan la evaluación.

## Criterio de éxito (tienen que cumplirse todos)

1. La IA aprobó al menos 10 y rechazó al menos 10 de las decisiones con veredicto.
2. Como máximo 20% de las decisiones cerradas quedaron sin veredicto.
3. El neto con IA es mayor que el neto sin IA.
4. El neto con IA es mayor que $0. Si no, no operar era mejor.
5. La caída máxima con IA no es mayor que sin IA (ganancia realizada acumulada, por hora de salida).
6. No parece suerte: se ordenan las decisiones por hora de entrada y se desplaza en círculo la lista de
   veredictos (todas las posiciones posibles, incluida la real). El neto con IA real debe estar entre el
   5% mejor: fracción de desplazamientos con neto igual o mayor ≤ 0.05. Se calcula sobre las decisiones
   con veredicto.

Si falla uno, el filtro no se adopta. Si pasa, solo justifica otra prueba con dinero ficticio, no dinero
real.

## Qué se reporta

Para cada lado: operaciones, ganancia bruta, costos, neto, profit factor, caída máxima, costo contra
bruto promedio (frágil si supera la mitad), meses positivos y resultado por familia. También el valor de
lo que la IA rechazó, los fallos de la IA, la revisión de posiciones superpuestas y un ejemplo real. Una
prueba hacia adelante de meses no permite contar años positivos.

## Aislamiento

Carpeta propia `data/paper/phase7-ai-shadow`, con su propio historial de precios, y proceso propio una
vez por hora a los 12 minutos, desde el primer día en el mismo servidor. No escribe en `phase7-multi` ni
en el diario de otra prueba, no coloca órdenes y no usa el broker. El costo de la IA y del servidor se
reporta aparte y no se resta del neto de las operaciones ficticias.
