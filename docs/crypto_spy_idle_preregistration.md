# SPY con stop loss cuando cripto no tiene señal: prerregistro

Escrito el 24 de diciembre de 2026, antes de programarla y antes de ver ningún resultado de esta combinación. **Está apagada**: solo se
enciende si Victor dice que sí. Solo dinero ficticio; el programa no puede poner órdenes. No cambia T4: solo lee sus archivos.

## De dónde sale

La rotación de fondos y su mezcla con cripto no pasaron (8 ideas). SPY fue lo que mejor salió de 2014 a 2026, pero se escogió **después
de ver ese resultado**. Son dos ideas más, la 9 y la 10. Solo los precios nuevos pueden confirmarlas.

## Reglas

Cuenta ficticia de $10,000. La parte de cripto son las operaciones de T4 (`docs/crypto_trend_week_preregistration.md`), con su costo de 0.24%.

- **"Cripto no tiene señal"** quiere decir que ninguna de las 7 monedas de T4 cierra sobre su promedio de 200 días (4,800 velas de 1 hora). En ese caso T4 no
  puede comprar. Se mide al cierre de la bolsa, con las velas que guardó T4.
- **Ir a SPY:** se revisa en la última sesión de cada semana. Si cripto no tiene señal y T4 no tiene nada abierto, el dinero va a SPY.
- **Volver a cripto:** se revisa en cada cierre de la bolsa. Si una moneda vuelve a estar sobre su promedio, SPY se vende en la apertura siguiente.
- **Stop loss:** 15% por debajo del precio de compra, fijo. Si el mínimo del día lo toca, vende al stop, o a la apertura si abrió por debajo. Después de un
  stop espera a una revisión semanal con SPY sobre su promedio de 200 sesiones.
- Una sola posición en SPY, sin apalancamiento. Los dividendos se suman en efectivo.
- **Costo de SPY, supuesto:** 0.05% por lado, 0.10% ida y vuelta. Mover dinero no se cobra.

| Versión | Dinero en SPY | Traspaso |
|---|---|---|
| **S1, mover el dinero (decide)** | $9,000 (90% del capital si hay menos de $10,000) | 5 sesiones en cada dirección. Mientras tanto no está en ningún lado y T4 pierde las compras que haga |
| S2, dinero apartado (referencia) | $4,000, lo que T4 nunca usa, porque como máximo invierte $6,000 | Ninguno. T4 no pierde ninguna operación |

Cinco sesiones es un supuesto prudente, no medido con un banco. S1 rompe la costumbre de $1,500 por operación: con $1,500 casi todo el dinero seguiría
quieto, que es lo que se quiere evitar. Con el stop, S1 arriesga cerca de $1,350 por compra y S2 cerca de $600, o más si el precio abre por debajo.

## Cuándo y cómo se decide

Empieza en la hora que quede en `schedule.json` y termina con T4 (180 días desde el 24 de diciembre de 2026, 4 PM). Se evalúa **una sola vez, al final**. S1 se compara
con T4 sola desde la misma hora; las operaciones que T4 abrió antes no cuentan para ninguna. S1 pasa si cumple todo:

1. Gana más que T4 sola, después de costos.
2. La parte de SPY gana más de $0 después de costos.
3. Su caída máxima no es mayor que la de T4 sola, o su neto entre caída máxima es mayor que 1.
4. Los costos de SPY no superan la mitad de su ganancia bruta.

Con menos de 30 sesiones dentro de SPY, el resultado es "no concluyente". S2 se informa y no reemplaza a S1.

**Pasar sería evidencia débil.** Serán pocas compras de SPY, quizá una, y la bolsa sube en la mayoría de los semestres. No autoriza dinero real.

## Revisión histórica, una sola vez, antes de decidir si se enciende

Del 10 de julio de 2015 al 28 de junio de 2024, con las operaciones guardadas de T4 sin LTC, el mismo programa y los mismos criterios. Se informa a Victor y **no
cambia ninguna regla**. T4 y SPY se escogieron mirando esos años, así que saldrá optimista. T4 no se corre después de junio de 2024.
