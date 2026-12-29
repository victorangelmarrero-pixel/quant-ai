# Informe final: laboratorio de estrategias de Quant AI

25 de diciembre de 2026. Todo es investigación con dinero simulado. Nada de esto envía órdenes ni toca los bots.

## Conclusión

**Ninguna estrategia pasó.** Se probaron 206,597 configuraciones distintas y todas las candidatas quedaron rechazadas. El sistema está
construido y funciona; lo que no apareció es una ventaja en la que se pueda confiar después de costos.

| Estrategia | Datos | Probadas | Búsqueda | Después | Por qué se rechazó |
|---|---|---|---|---|---|
| Ruptura de apertura (ORB) en NQ | NQ 1 min, 2023-24 contra 2025-26 | 100,000 | $157,409 | $46,256, PF 1.08, caída $47,296 | PBO 14.8% (se pedía menos de 5%), Sharpe corregido casi 0, PF menor de 1.10 |
| Ruptura de apertura (ORB) con 1 MNQ | NQ 1 min desde 2016 | 100,000 | $14,536, PF 1.32, 1,213 operaciones, 86% de años positivos | $2,183, PF 1.07, caída $3,334 | PBO 34.8%, Reality Check 0.149, Sharpe corregido 0 |
| Nueve familias diarias | QQQ, SPY, IWM, GLD, TLT | 813 | $1,580, PF 2.02 | $227, PF 1.26 | PBO 24.5%, Reality Check 0.198, Sharpe corregido 0.53 |
| IFVG (hueco invertido), largos | NQ 24 h desde 2016 | 2,700 | $1,248, PF 1.27, 169 operaciones | -$428, PF 0.54, 19 operaciones | Reality Check 0.9998, pierde después |
| IFVG (hueco invertido), cortos | NQ 24 h desde 2016 | 2,700 | $632, PF 1.09, 166 operaciones | -$34, PF 0.98, 33 operaciones | Reality Check 1.0, walk-forward -$3,813 |
| Subasta fallida, largos y cortos | NQ 24 h, perfil estimado | 384 | casi todas pierden | no llega | ninguna cumplió el mínimo de operaciones con la caída permitida |

«Búsqueda» es el tramo donde se eligió la configuración. «Después» es un tramo posterior que no influyó en la elección. Neto siempre es
después de comisión y deslizamiento.

## Lo más útil que salió

- **IFVG (hueco invertido) queda en cero.** Largos, una operación al día, 2016 a julio de 2022: ganó $14,731 antes de costos y pagó
  $15,207 en costos. Resultado: -$476 en 1,309 operaciones. De julio de 2022 a septiembre de 2024 dio +$3,489, pero el costo se lleva más de
  un tercio y el azar lo explica. El costo es más de la mitad del bruto, así que por nuestra regla la ventaja es frágil.
- **Ningún filtro lo arregló.** De 8 filtros en 2 direcciones, ninguno superó la prueba fijada (p menor de 0.05/16). Un modelo con 22
  variables separó ganadoras de perdedoras con nota de 0.48 a 0.52; 0.50 es lanzar una moneda.
- **No recomiendo pagar por más datos de operaciones o de libro.** La regla escrita antes decía que solo valía la pena si el IFVG solo ganaba
  algo confiable. No pasó.
- **La reserva sigue cerrada.** Nadie ha mirado el último 20% de los datos porque ninguna candidata llegó hasta ahí.

Ejemplo revisado a mano contra las velas (IFVG, 29 de marzo de 2019): el precio barrió el mínimo de Londres (7,370.50) a las 10:45, bajó a
7,356 y recuperó. Compra a las 11:05 en 7,375.75, stop 7,355.25, salida al cierre en 7,392 con 4 MNQ: $119.04 neto. En todos los registros de
operaciones hay 0 posiciones superpuestas.

## Qué quedó construido

- **Implementado y verificado:** simulador ORB, IFVG, subasta fallida y nueve familias diarias; cinco buscadores; PBO, Reality Check, Sharpe
  corregido, walk-forward, validación cruzada con purga; 10,000 simulaciones con 13 escenarios; vecinas, costos y retrasos; tipos de mercado;
  cuentas simuladas de $50,000; nota y motivos de rechazo; base de datos, exportar, repetir, pausar y reanudar; ciclo autónomo.
- **Order flow, verificado con 3 días reales (4 a 6 de junio de 2024):** footprint por forma y por color, delta y CVD, perfil de volumen,
  absorción, agotamiento, iniciativa, atrapados, subasta terminada y fallida, doble distribución, zonas de poco volumen, operaciones grandes,
  mapa de liquidez, libro, conducta de los niveles grandes, manejo de la operación, 25 variables y repetición histórica.
- **Pantalla:** Strategy Lab con 14 pestañas y Order flow con 13 secciones. La página anterior sigue disponible desde Historial.

### Estado de las estrategias A a J

| Estrategia | Estado |
|---|---|
| A, IFVG original | Probada, rechazada |
| B, IFVG + perfil · F, subasta fallida | Probadas con perfil estimado a partir de velas |
| C, D, E, G, H, I, J | Construidas. FALTAN DATOS: 3 días no alcanzan para decir si ganan |

## Comprobaciones de los datos

- El precio negociado coincidió con la mejor oferta del libro en 38,193 de 38,203 casos.
- Lo ejecutado en el libro explica del 99.2% al 99.9% del volumen negociado.
- Las velas reconstruidas desde las operaciones coinciden con las compradas en 99.5% a 100% de los minutos.
- El perfil estimado con velas acertó la forma los 3 días. El precio con más volumen falló por 69 puntos en uno de ellos, así que B y F son
  aproximadas.

## Errores que encontré y corregí

1. El gráfico «Resultado por operación» del IFVG y la subasta salía mal, y también su porcentaje de aciertos cuando había dos operaciones en un
   día. Repetí los 4 experimentos: mismas candidatas, mismo dinero y los 4 siguen rechazados
2. El libro de órdenes se quedaba vacío si los mensajes terminaban antes del cierre.
3. La aceptación fuera de valor se repetía cada 10 barras.
4. La absorción pedía un umbral que casi nunca se cumplía. Lo bajé antes de mirar ningún resultado de dinero.
5. Los niveles de arriba aparecían en pantalla con nombre de mínimos.

## Velocidad y memoria (esta Mac, M2 con 16 GB)

| | Simulador lento de referencia | Motor rápido |
|---|---|---|
| Una configuración ORB, 2,739 sesiones | 103 ms | 0.63 ms (165 veces más rápido) |
| 100,000 configuraciones | unas 2.9 horas, estimado | 63 segundos, estimado; el experimento completo tardó 88 |
| Memoria máxima | | 1.9 GB en el experimento completo |

Un día del libro de órdenes se procesa en 11 a 16 segundos. Las secciones de order flow responden en menos de 2 segundos.

## Pruebas automáticas

1,119 pruebas de todo el proyecto, todas pasaron, y la revisión de código salió limpia. Cubren cálculos, ejecución, estadística, no usar el
futuro, reserva cerrada, reanudar tras una interrupción, base de datos, memoria, API y cada detector. Las 13 secciones y las 14 pestañas se
abrieron en un navegador. En el dashboard en vivo, las 4 pruebas de la página En vivo mostraron lo mismo antes y después de publicar.

## Límites que hay que saber

- La prueba definitiva, con precios que nadie ha visto, está pendiente: son los de después del 28 de noviembre de 2026.
- Con velas de un minuto no se sabe qué pasó primero dentro del minuto. Cuando el stop y el objetivo caen en la misma vela se cuenta el stop.
- Las pruebas con MNQ usan precios de NQ con el tamaño y los costos de MNQ.
- Los fondos diarios no incluyen dividendos ni costo de prestar acciones para cortos.
- No tenemos ES ni bonos minuto a minuto: la comparación entre mercados dentro del día está construida pero sin probar.
- Las reglas de manejo con order flow no se pueden evaluar con 3 días.
- Varias reglas venían sin todos sus números. Los que faltaban son supuestos míos, escritos en el código y configurables.
- PBO menor de 5% y Sharpe corregido de 95% son exigentes a propósito. Una estrategia real pero débil también podría fallarlos.

## Prueba concreta que cambiaría la conclusión

Congelar hoy IFVG (hueco invertido) en largos y la candidata ORB con MNQ, y correrlas en papel sin cambiarlas durante al menos 150 operaciones.
Para contar como ventaja: neto mayor de cero, PF de 1.10 o más, y costo menor de la mitad del bruto.

## Archivos y comandos

Guía: [STRATEGY_LAB.md](STRATEGY_LAB.md). Reglas previas: [laboratorio](strategy_lab_preregistration.md) e [IFVG](ifvg_preregistration.md).

- **Nuevos:** `src/quant_ai/lab/` (con `flow/`), `src/quant_ai/api/lab.py`, `src/quant_ai/api/flow.py`, `frontend/src/pages/lab/`,
  `tests/test_lab_*.py` (9 archivos) y los 4 documentos del laboratorio.
- **Modificados:** `src/quant_ai/api/app.py`, `src/quant_ai/dashboard/sources.py`, `frontend/src/App.tsx`,
  `frontend/src/components/Plot.tsx`, `frontend/vite.config.ts` y `pyproject.toml`.
- **Dependencias nuevas:** ninguna.
