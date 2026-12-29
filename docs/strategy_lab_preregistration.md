# Strategy Lab: prerregistro de los primeros experimentos

Escrito el 25 de diciembre de 2026, antes de calcular ningún resultado de estos tres experimentos. Hasta aquí solo se
importaron y validaron precios y se probó el simulador con datos inventados. No cambia después de ver resultados: todo
cambio va como enmienda con fecha. Se reportan todas las configuraciones, ganen o pierdan.

## Lo que ya se sabe (ninguno de estos datos es nuevo)
- QQQ por minuto, 2016 a 27 nov 2026, ya se usó para la zona de ruido (V1, V2, P1, P2). Una versión de ruptura de
  apertura (I4) ya perdió $79 en 2026. La familia no es nueva.
- El video muestra resultados del futuro NQ en 2023-2026, así que ese período ya se conoce.
- El conteo de ideas anteriores del proyecto pasa de 100 (reconstruido). En QQQ y SPY son 50: 10 + 2 + 2 + 36.
  Ese 50 se suma al número de intentos independientes del Sharpe corregido.
- El único período nunca visto empieza el 28 nov 2026. No se descarga ni se abre aquí. La prueba final verdadera queda
  **pendiente** de sesiones nuevas.

## Reglas comunes
- Simulador `orb-1` (`src/quant_ai/lab/orb.py`). Una operación por sesión, nada pasa la noche. Si el orden dentro de un
  minuto no se conoce, se cuenta la peor posibilidad; se reporta también la mejor para medir la diferencia.
- Sesión excluida si falta algún minuto de los primeros 100 o más de 60 en el día. Un día válido sin operación vale $0.
- QQQ: $1,500 ficticios por operación, sin apalancamiento. Costo ida y vuelta: lo mayor entre 0.02% y 2 centavos por
  acción. **QQQ no es NQ**: horario, costo, tamaño y margen son distintos.
- Dirección "a favor" y "en contra": signo del cierre del rango menos su apertura. Empate: no opera. Es un supuesto.

## Experimento A: reproducción histórica con sustituto (ORB-QQQ-A)
Pregunta: ¿el ganador de 2023-2024 conserva su puesto después? Búsqueda 2023-2024; comparación 2025 a 27 nov 2026. Se
elige por ganancia neta, empate por número de configuración. Se congela y se compara contra las 100,000. Es reproducción
con otro instrumento, no validación. No puede aprobar nada.

## Experimento B: investigación nueva (ORB-QQQ-B)
- Desarrollo: primer 60% de las sesiones. Validación: 20% siguiente. Reserva: 20% final, ya visto por otras ideas.
- Elección: mayor Sharpe diario neto en desarrollo entre las que tengan 100 operaciones o más y caída máxima de $375 o
  menos. Un solo candidato. Empate por número de configuración.
- Se congela antes de mirar validación. La validación no se usa para elegir.
- La reserva solo se abre, una vez, si pasa TODO lo anterior. Si no pasa, queda cerrada.

Criterios, todos a la vez:
1. PBO menor de 5% (16 bloques, 12,870 combinaciones, 100,000 configuraciones, Sharpe).
2. Reality Check de White, p menor de 0.05 (10,000 réplicas, bloque medio de 10 días, contra no operar). Sensibilidad: 5 y 20.
3. Sharpe corregido (DSR) de 0.95 o más. Intentos independientes según la correlación media, más 50 anteriores.
4. Validación: neto mayor que $0, profit factor de 1.10 o más, 50 operaciones o más, caída de $375 o menos.
5. Walk-forward dentro de desarrollo (12 meses de búsqueda, 1 mes de paso, sin contar dos veces un día): neto mayor que $0.
6. Ganancia bruta promedio de al menos 2 veces el costo, en desarrollo y en validación.
7. Neto mayor que $0 con el doble del costo, en desarrollo y en validación.
8. Vecinas (un paso en un parámetro): 80% o más con ganancia y Sharpe mediano de al menos la mitad del candidato.
9. Monte Carlo (10,000, bloques de 10 días, un año): probabilidad de perder más de $375 desde un máximo de 10% o menos.
10. 60% o más de los años de desarrollo positivos.
Una medida que no se pueda calcular deja el experimento **inconcluso**, no aprobado.

En la reserva, si se abre: neto mayor que $0, profit factor de 1.10 o más, bruto de 2 veces el costo o más y caída de $375
o menos. Pasar solo permite dinero ficticio con precios nuevos.

## Experimento C: otras familias en velas diarias (FAMILIAS-C)
Fondos QQQ, SPY, IWM, GLD y TLT (instantánea de Yahoo del 29 nov 2026) desde el 3 ene 2005 hasta el 27 nov 2026. Las
familias y sus valores están en `src/quant_ai/lab/families.py` y no cambian. Señal al cierre, ejecución en la apertura
siguiente, $1,500 por operación (dos lados de $750 en pares), una posición a la vez, todas con stop. Mismo costo.
Dividendos y préstamo de acciones no se cuentan. Divisiones 60/20/20, elección, criterios y reserva iguales al
experimento B, con caída máxima de $750 porque las posiciones duran días, 30 operaciones o más en desarrollo y 10 o más en
validación. Todas las familias compiten juntas y cuentan en las mismas pruebas.

## Optimizadores
Comparación con 1,000 evaluaciones por método y 20 semillas sobre el desarrollo de B, contra la búsqueda completa. Es una
comparación de métodos, no elige otro candidato.

---

# Enmienda 1 (25 dic 2026, 14:45 AST, antes de calcular ningún resultado con precios reales)

**Por qué:** Victor consiguió los precios reales del futuro NQ (Databento, contratos individuales, por minuto, 2016 a 27
nov 2026). Antes solo había QQQ. No se ha calculado todavía ninguna estrategia con precios reales, ni en NQ ni en QQQ.

**Calidad:** 4,855,123 velas sin duplicados ni inválidas, 2,739 sesiones válidas. Excluidas: 9, 12 y 16 mar 2020 (la
bolsa se detuvo). Contrato: el de más volumen el día anterior, sin volver atrás, precios sin ajustar; como nada pasa la
noche, el cambio de contrato no crea ganancias falsas. Coincidencia con QQQ: correlación por minuto de 0.993 en 2,738 días.
El 23 nov 2026 la única diferencia es el primer precio del día en QQQ ($655.98 contra unos $652.5 que implica NQ); NQ se
ve normal. Las otras diferencias grandes caen en marzo de 2020.

## Cambios
- **A pasa a NQ real (ORB-NQ-A).** 1 contrato NQ, $14.50 ida y vuelta (supuesto del video). Búsqueda 2023-2024,
  comparación 2025 a 27 nov 2026. Se reporta también la configuración de referencia (30 min, stop 2.0, objetivo 2.5, 14:30,
  ambas). El resto igual: elección por ganancia neta, no puede aprobar nada. No se ajusta nada para acercarse a la cifra
  del video.
- **B pasa a precios de NQ con tamaño de 1 MNQ (ORB-MNQ-B).** Es el tamaño que Victor pidió para la cuenta simulada. Costo
  detallado ida y vuelta: comisión y tarifas $1.24, spread 1 tick ($0.50), deslizamiento 2 ticks ($1.00) = **$2.74**.
  Supuestos: comisión sin verificar con un bróker; MNQ existe desde mayo de 2019 y antes se usa el precio de NQ.
- Límite de caída de B: **$2,000** en vez de $375 (el máximo de pérdida de la cuenta que Victor describió), en la elección
  y en los criterios 4 y 9 y en la reserva. Los demás criterios y divisiones no cambian.
- **QQQ deja de tener búsqueda propia.** La única configuración elegida en B se mide en QQQ (desarrollo y validación,
  $1,500, costo original) como comprobación en otro instrumento. No decide nada, y así no hay dos oportunidades de ganar.
- Optimizadores: sobre el desarrollo de B en MNQ.
- Cuenta simulada: candidato de B y configuración de referencia, 1 MNQ, $2.74. Una cuenta nueva por mes; las ventanas se
  superponen y se dice. Desarrollo y validación por separado.
- C no cambia.
