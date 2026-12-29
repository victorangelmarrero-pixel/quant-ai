# Oro, petróleo, SPY y VOO, miles de combinaciones: prerregistro
Escrito el 25 de diciembre de 2026 antes de calcular ningún resultado de estas combinaciones. No cambia después. Todas las combinaciones se guardan y cuentan, ganen o pierdan.

## Datos
Velas de 1 minuto de Alpaca (SIP), sesión regular 9:30 a 16:00 de Nueva York (medios días hasta su cierre), ajustadas por divisiones, 4 ene 2016 a 27 nov 2026. Desde el 28 nov 2026 no se descarga.
GLD y USO son fondos, no los futuros de oro y petróleo: no operan de noche y USO cambió su forma de invertir en abril de 2020. SPY y VOO siguen el mismo índice: son 3 mercados, no 4.
| Período | Fechas | Uso | Limpieza |
|---|---|---|---|
| Desarrollo | ene 2016 a jun 2022 | elegir | libre |
| Validación | jul 2022 a sep 2024 | comprobar una vez la elegida | ver abajo |
| Final | oct 2024 a 27 nov 2026 | una sola vez, solo si pasó todo lo anterior | ver abajo |
Limpieza: SPY ya se miró por minuto en esos años con la zona de ruido y con ideas de rango de apertura en 2026, y hay estudios publicados: no es a ciegas; VOO tampoco. GLD y USO nunca se miraron por minuto en este proyecto; sus precios diarios de 2014 a 2026 sí se usaron para tendencia. Son bastante limpios para reglas dentro del día.

## Reglas comunes
$1,500 ficticios fijos por operación, sin apalancamiento. Una posición a la vez por instrumento. Nada pasa la noche. Toda versión lleva stop.

### Familia A, ruptura del rango de apertura: 100,000
20 rangos (5 a 100 min) x 20 metas (0.5R a 10R) x 10 stops (0.2 a 2.0 rangos) x 5 salidas (11:30, 12:30, 13:30, 14:30, 16:00) x 5 filtros (ambas, solo compra, solo corto, a favor y en contra de la dirección del rango). Entrada: máximo + 1 centavo o mínimo - 1 centavo. Máximo una operación al día.
### Familia B, rebote contra la ruptura: 100,000
Los mismos valores, pero se opera al revés: en la ruptura del máximo se vende en corto y en la del mínimo se compra. El filtro se refiere al lado que se opera.
### Familia C, zona de ruido: 2,520
Días de ruido 7, 14, 21, 30, 60; multiplicador 0.5 a 2.0 cada 0.25; stop fijo 0.5%, 1%, 1.5%, 2%; decisión cada 15, 30, 60 min; ambas, solo compra, solo corto; salida con VWAP o sin VWAP. Resto igual que nasdaq-minuto/preregistro.md, versión V2.
Total: 202,520 por instrumento, 810,080 en total. Ya contaban antes 10 ideas de QQQ/SPY, la zona de ruido y las de fondos.

## Ejecución conservadora
- Si el minuto abre más allá de la entrada o del stop, se llena a esa apertura (en B la entrada no recibe la mejora).
- Si un minuto toca stop y meta, cuenta stop. En el minuto de entrada el stop cuenta siempre; en B la meta no cuenta en ese minuto.
- La meta exige pasar el precio por 1 centavo.
- Si un minuto rompe los dos lados, se toma el más cercano a la apertura y se cuenta como ambiguo.
- Salida por hora: apertura de ese minuto; al cierre, último precio.

## Costos ida y vuelta
Medidos antes en cotizaciones reales de 12 momentos por fondo: spread típico 1 centavo en SPY, GLD y USO, 3 en VOO. Costo = lo mayor entre 0.02% y (spread + 1 centavo de deslizamiento), con el precio real de cada época (USO costaba unos $12 antes de abril de 2020, así que ahí pesa cerca de 0.17%). Exigente = lo mayor entre 0.05% y el doble. Es paper: préstamo para cortos dentro del día, sin costo supuesto.

## Cómo se elige
Solo con desarrollo. En cada instrumento y familia: la combinación con la mejor mediana de Sharpe entre ella y sus vecinas (un paso en cada parámetro numérico, mismo filtro), con 200 operaciones o más. Son 12 elegidas.

## Controles contra la suerte (desarrollo)
- PBO, 16 bloques, 12,870 combinaciones, sobre la familia entera, con Sharpe.
- Reality Check de White contra no operar ($0), bootstrap estacionario, bloque medio 10 días (y 5 y 20 para ver sensibilidad), 10,000 repeticiones, por instrumento sobre sus 202,520.
- Deflated Sharpe: pruebas efectivas = componentes que explican 95% de la varianza. Se muestra también con el número completo.
- Avance por ventanas: elige el mejor Sharpe en 24 meses y opera los 3 siguientes, dentro de desarrollo.
- Los controles se prueban antes con datos inventados: ruido puro (debe fallar) y ventaja plantada (debe pasar).

## Criterio de éxito, todo a la vez
1. PBO < 5%; Reality Check p < 0.05/3; Deflated Sharpe >= 95%.
2. Desarrollo: neto > 0, profit factor >= 1.15, bruto promedio >= 2 costos, ganancia promedio > pérdida promedio, 60% de años positivos, 70% de vecinas con neto > 0.
3. Ventanas: neto > 0.
4. Monte Carlo por bloques, 10,000: caída máxima del percentil 95 <= $375.
5. Validación, una vez: 50 operaciones o más, neto > 0, profit factor >= 1.10, neto > 0 con costo exigente.
6. Final, una vez, solo si pasó 1 a 5: neto > 0 y profit factor >= 1.10.
7. Antes de correr en vivo: correlación diaria < 0.3 con lo que ya corre, y el sí de Victor.
Si nada pasa 1 a 5, el período final queda cerrado para ideas futuras. No se ajusta nada.
