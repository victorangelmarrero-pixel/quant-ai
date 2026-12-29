# Barrido de liquidez + IFVG en NQ: reglas fijadas antes de ver resultados

Fecha: 25 dic 2026. Escrito antes de calcular ninguna operación con estas reglas. Pedido de Victor de ese día.
Fuente: descripción de Victor del video. El video no da números para muchas cosas; cada número marcado (S) es un
supuesto experimental nuestro, configurable.

## Datos
Velas de 1 minuto de NQ (Databento, contratos individuales), día de operación de 18:00 a 17:00 de Nueva York.
Mismos días que `NQ-1min`. Contrato: el de más volumen el día anterior. Los niveles del día anterior se calculan con el
**mismo contrato** que se opera hoy, para que el cambio de contrato no invente barridos. Nada desde 2026-11-28.
Nivel de datos: 1 (velas). No hay lado agresor ni libro: ninguna confirmación de order flow en esta prueba.

## Regla (largos; los cortos son el espejo exacto y se prueban aparte)
1. **Liquidez**, solo niveles conocidos antes de la vela: mínimo del día anterior, de la sesión regular anterior, de Asia
   (18:00-03:00) (S), de Londres (03:00-09:30) (S); mínimos confirmados en velas de 5 minutos con 3 velas a cada lado (S);
   mínimos iguales (diferencia de 0.02% o menos) (S); línea de tendencia por 3 mínimos crecientes (desvío de 0.02% o menos)
   (S); LRLR: 3 o más mínimos crecientes seguidos sin barrer, se usa el primero (S).
2. **Barrido**: primera vez que el precio baja al menos 1 tick del nivel, desde las 09:30. Si ya se rompió antes, no cuenta.
3. **Confirmación**: dentro de 30 o 60 minutos (parámetro), una vela completa cierra sobre el nivel y sobre el borde superior
   de un FVG bajista (máximo de la vela 3 < mínimo de la vela 1), de 0.01% de ancho o más (S), formado desde 60 minutos (S)
   antes del barrido y no invertido antes. Si no ocurre, se registra como ruptura o aceptación y no se opera.
   Confirmaciones hasta las 15:00 (S).
4. **Entrada** (variantes separadas): apertura del minuto siguiente; límite en el borde superior del gap (primer retest);
   límite en la mitad; límite en el borde inferior; retest y luego vela alcista completa sobre el gap. Un límite se llena
   solo si el precio lo pasa por 1 tick. La orden vence a los 30 minutos (S) o si una vela cierra bajo el gap.
5. **Stop** (variantes): bajo el mínimo del barrido, bajo el gap, o bajo el último mínimo confirmado; más 0.01% (S).
   Nunca se aleja.
6. **Objetivo** (variantes): 1R, 1.5R, 2R, la liquidez compradora más cercana a 1R o más, o mitad en 1R y resto en esa
   liquidez. El objetivo se fija con lo conocido antes de entrar. Si no hay liquidez arriba, no se opera. Un objetivo se
   llena solo si el precio lo pasa por 1 tick. Si stop y objetivo caen en la misma vela, cuenta el stop.
7. **Riesgo**: $200 por día, cuenta de referencia de $50,000, contratos MNQ enteros, hasta 20 (S). El riesgo incluye costos.
   Con 2 operaciones por día, $100 cada una. Si 1 contrato pasa del presupuesto, no se opera. Al llegar al máximo de
   operaciones o al riesgo del día se cierra la jornada. Una sola posición u orden a la vez. Todo se cierra 15:55.
8. **Costo**: $2.74 por MNQ ida y vuelta ($1.24 comisión sin verificar + 1 tick de diferencial + 2 de deslizamiento),
   también para las órdenes límite.

## Búsqueda
Velas de 1, 3 y 5 minutos × 30/60 minutos × niveles (sesión, estructura, todos) × 5 entradas × 3 stops × 5 objetivos ×
1 o 2 operaciones por día = **2,700 configuraciones por dirección**, todas guardadas. Dos experimentos: IFVG-LARGO y
IFVG-CORTO. El Sharpe corregido suma 50 ideas anteriores del proyecto + las 2,700 de la otra dirección.
Referencia fija (lo más parecido al video): largo, velas de 5, 60 minutos, todos los niveles, entrada al confirmar, stop
bajo el barrido, objetivo 2R, 1 operación por día.

## Períodos y criterio
60% / 20% / 20% en orden, los mismos días que ORB-MNQ-B. Se elige por Sharpe en desarrollo con 100 operaciones o más y caída
de $2,000 o menos. Los criterios son los mismos de `strategy_lab_preregistration.md` (PBO < 5%, Reality Check p < 0.05,
DSR ≥ 95%, validación con neto > 0, profit factor ≥ 1.10 y 50 operaciones o más, walk-forward > 0, bruto/costo ≥ 2, costo
doble > 0, vecinas, 60% de años positivos). La reserva se abre una vez y solo si todo pasa. El Nasdaq de esas fechas ya se
usó en otros estudios.

## Qué se hará después
- Las variantes B a J con order flow quedan como **FALTAN DATOS** hasta tener operaciones reales.
- Se recomienda pagar por esos datos solo si alguna dirección pasa validación con neto > 0 y profit factor ≥ 1.10, o si el
  conjunto de configuraciones gana después (mediana de neto en validación > 0). Si no, no se recomienda.

---
# Enmienda 1 (25 dic 2026): comparaciones que se pueden hacer sin order flow

Escrita después de ver que IFVG-LARGO e IFVG-CORTO fueron rechazados y **antes** de calcular nada de lo que sigue.

**Perfil de volumen estimado.** Sin operaciones históricas, el volumen por precio se estima repartiendo el volumen de cada
vela de 1 minuto en su rango. Es una estimación y así se rotula. Se mide su error contra el perfil real de los 3 días que sí
tenemos (4 al 6 de junio de 2024).

**Estrategia F, subasta fallida (versión con velas).** Largo: después de estar dentro del área de valor (68% u 80%) de la
sesión regular anterior, una vela de 1 o 5 minutos cierra bajo el VAL; si dentro de 15, 30 o 60 minutos otra vela cierra de
nuevo sobre el VAL, se compra en la apertura siguiente. Excursión mínima: 0 o 10% del ancho del área. Stop: bajo el mínimo de la excursión más
0.01%. Objetivo: POC, lado opuesto del área, 1R o 2R; si el POC o el lado opuesto queda a menos de 0.5R no se opera. 1 o 2
operaciones por día. Mismo riesgo, costos, horario, períodos y criterios que el IFVG. 192 configuraciones por dirección, dos
experimentos separados. Ideas previas contadas: 50 + 5,400 + 192. Si cambió el contrato no hay perfil comparable y no se opera.

**Filtros sobre el IFVG (estrategia B y contexto entre mercados).** Sobre la configuración de referencia del video, en cada
dirección, un filtro a la vez: (1) entrada fuera del área de valor anterior a favor del regreso; (2) entrada dentro del área;
(3) valor migrando a favor (POC, VAH y VAL de la sesión anterior contra la previa, solape < 60%); (4) nodo de bajo volumen
de ayer a 0.1% o menos del gap; (5) SPY cerró ayer a favor de la operación; (6) SPY y TLT se movieron ayer en direcciones
opuestas con SPY a favor; (7) Nasdaq sobre (largo) o bajo (corto) su promedio de 200 días de ayer; (8) barrido de sesión y no
de estructura. Un filtro **aporta** solo si mejora la ganancia neta por operación en desarrollo y en validación, y su mejora
en desarrollo supera a la de quitar operaciones al azar con p < 0.05/16. También se informa qué parte de las operaciones ganadoras quita.

**Variables para IA.** Regresión logística regularizada que predice si la operación de referencia termina con neto > 0, con
grupos de variables (barrido, gap, perfil, contexto, entre mercados). Se entrena año por año hacia adelante en desarrollo y
una vez en validación. Un grupo aporta si quitarlo baja el AUC fuera de muestra en desarrollo y en validación.
Un AUC de 0.50 equivale a azar. Las variables de delta, libro y absorción se marcan como no disponibles; no se rellenan.
