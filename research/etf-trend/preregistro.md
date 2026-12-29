# Tendencia en otros mercados (fondos ETF): prerregistro

Escrito el 24 de diciembre de 2026, **antes de calcular ningún resultado**. Hasta aquí solo se revisó la calidad de los
precios (fechas, huecos, saltos, dividendos). Solo dinero ficticio. No autoriza dinero real.

## Datos

- Precios diarios de Yahoo Finance con dividendos y splits (`y.parquet`). Se descartó Robinhood: le faltan dividendos y
  tiene saltos falsos por splits sin ajustar. Señales y resultados usan precios ajustados por dividendos.
- 21 fondos, lista cerrada escogida por mercado y antigüedad, sin mirar rendimientos:
  oro GLD; petróleo USO; bonos TLT, IEF, LQD; acciones de EE. UU. SPY; países EWJ Japón, EWG Alemania, EWU Reino Unido,
  EWQ Francia, EWC Canadá, EWA Australia, EWH Hong Kong, EWS Singapur, EWT Taiwán, EWY Corea, EWZ Brasil, EWW México,
  EZA Sudáfrica, FXI China, INDA India. Cada uno entra cuando tiene 253 sesiones de historia.
- **Sesgo conocido:** se buscaron tres fondos cerrados (RSX y ERUS de Rusia, OIL de petróleo) y ninguna fuente gratis los
  tiene ya. Faltan perdedores, así que tanto las reglas como comprar y aguantar salen algo mejores de lo real.
- Fondo de efectivo (solo versión R2): BIL desde que tiene datos (mayo de 2007); antes, SHY (desde julio de 2002); antes, efectivo.

## Períodos

| Tramo | Fechas | Uso |
|---|---|---|
| Diseño | 1997-01-02 a 2014-12-31 | Correr las 5 versiones y escoger una |
| Reservado | 2015-01-02 a 2026-11-27 | Una sola evaluación de la escogida |

El reservado no es virgen: SPY, GLD, TLT, LQD y otros ya se miraron ahí con otras estrategias. Pasar solo da derecho a
una prueba en papel con precios nuevos.

## Dinero y costos

- $10,000 ficticios, $1,500 por operación (o 15% del capital si baja de $10,000), máximo 6 posiciones, una por fondo, sin
  apalancamiento, solo compras. Parada definitiva si cae 30% desde su máximo. Las decisiones son al cierre y se
  ejecutan en la apertura siguiente.
- Costo principal supuesto: 0.05% por lado (0.10% ida y vuelta). Referencias que no deciden: 0.03% y 0.30% ida y vuelta.
  Antes de 2005 varios fondos de países costaban probablemente más.
- Stop en cada operación: si el mínimo del día lo toca, vende al stop, o a la apertura si abrió por debajo.
- Si hay más señales que espacios, entra primero el fondo más fuerte: mayor retorno de 126 sesiones (6 meses).

## Versiones (lista cerrada; las 5 cuentan como ideas probadas)

| Versión | Entrada | Salida | Stop |
|---|---|---|---|
| F1 | Regla T4 en velas diarias: EMA20 > EMA50, cierre > EMA20, ADX14 >= 25, +DI > -DI, y cierre sobre su promedio de 200 días | 5 sesiones (los 7 días de T4) | 2 ATR14 bajo el cierre de la señal |
| F2 | igual que F1 | cierre en o bajo su promedio de 200 días | igual que F1 |
| F3 | cierre sobre su promedio de 200 días (regla de Bitcoin en vivo) | cierre en o bajo el promedio | 15% bajo la entrada; tras un stop espera a que cierre bajo el promedio |
| R1 | **Rotación** (pedida por Victor): cada última sesión de la semana ordena por fuerza los fondos que están sobre su promedio de 200 días y tiene los 6 primeros | sale en la revisión semanal si ya no está entre los 6 o perdió el promedio | 15% bajo la entrada; tras un stop espera a la próxima revisión |
| R2 | igual que R1, pero cada espacio vacío va al fondo de efectivo | igual | igual |

F1, F2 y F3 abren como máximo 3 operaciones por día, como T4.

## Contra qué se compara

- **Los mismos fondos, comprar y aguantar:** $9,000 (lo máximo que puede invertir la regla) a partes iguales entre los
  fondos disponibles, repuesto a $9,000 cada enero, con el mismo costo. Así ninguno de los dos reinvierte ganancias.
- **SPY:** lo mismo con $9,000 en SPY.

## Criterio (todo, después de costos)

1. Neto mayor que $0.
2. Neto mayor o igual que el de los mismos fondos; **o** al menos 70% de ese neto con una caída máxima de la mitad o menos.
3. Neto entre caída máxima mejor que el de SPY.
4. Al menos 30 operaciones cerradas y pérdida promedio menor que ganancia promedio.
5. Costos no mayores que la mitad de la ganancia bruta.
6. Al menos 60% de los años positivos.
7. Solo en el reservado: correlación diaria con T4 menor que 0.30, de julio de 2015 a junio de 2024 (tramo de diseño de T4;
   después no se corre T4).

**Selección:** entre las que cumplen 1 a 6 en el diseño, la de mayor neto entre caída máxima. Si ninguna cumple, el reservado
**no se abre** y se dice que perdieron. No se ajusta nada después.

## Lo que Victor cree: "nunca está todo negativo"

Se mide el porcentaje de sesiones en que ningún fondo está sobre su promedio de 200 días, las épocas y qué hicieron
los fondos en ellas. Primero solo con el diseño. El reservado se mira después de la evaluación única, o al cerrar el estudio.

## Combinar con cripto (segunda etapa, no se prueba aquí)

Será otra idea con su propio prerregistro, solo si una versión pasa: C1, sin límite fijo a cripto (lo que Victor prefiere),
y C2, cripto máximo la mitad. No supondrá traspasos instantáneos entre cuentas. Los retornos diarios de aquí quedan
guardados para eso.
