# Señales de Reddit: reglas escritas antes de ver resultados (25 dic 2026)

Escrito después de mirar solo las menciones (qué tickers hay, totales, días que faltan). No se había cruzado ninguna mención con ningún precio.
Se conocía de antemano la literatura (WallStreetBets sin ventaja clara) y la historia de GameStop, así que no es una prueba ciega.

## Datos
- Menciones diarias de YoloStocks (GitHub youyanggu/yolostocks-data, licencia CC BY 4.0), 2021 a 2025. r/WallStreetBets y r/Cryptocurrency, 100 tickers por año.
- La hora de corte del día no está documentada. Por eso la mención del día D solo se usa a partir de la apertura de la bolsa posterior a D (9:30 AM Nueva York); en monedas, a las 12:00 UTC de D+1.
- Trampa: la lista de 100 de cada año se escogió con el año completo. Un ticker solo puede dar señal desde el día en que sus menciones acumuladas del año ya llegan al total anual del ticker más bajo de la lista: con eso ya estaba dentro pasara lo que pasara después.
- Días sin datos (total 0) o parciales (total menor de 30% de la mediana de los 28 días válidos anteriores) se descartan.
- Precios: Alpaca SIP diario ajustado por splits, con el símbolo que valía en la fecha (incluye acciones que ya no cotizan); Coinbase por hora; opciones de Alpaca desde feb 2024.

## Señal única
Menciones de D >= 3 veces el promedio de los 28 días válidos anteriores (mínimo 14) y al menos 50 menciones (20 en monedas).
Futuros: menciones de SPY + QQQ en r/WallStreetBets >= 1.5 veces ese promedio.

## Versiones (11 ideas contadas)
1. Acciones (4): comprar o vender en corto, salir al cierre del mismo día o al cierre del 5.º día de bolsa. Parada 10%. Fuera: fondos (ETF) y palabras que se confunden con tickers (lista en el código). Precio de cierre previo >= $2 y volumen medio de 20 días >= $10 millones.
2. Memecoins (2): comprar, salir a las 24 horas o a los 5 días. Parada 20%. DOGE, SHIB, SAFEMOON, PEPE, BONK, WIF, FLOKI, HAWK, HEGE, VINU, CUMMIES, según haya precio en Coinbase. No hay corto porque al contado no se puede.
3. Futuros (4): comprar o vender 1 contrato micro Nasdaq (MNQ), mismas dos salidas. Parada 3%. Se usa el movimiento de QQQ como sustituto del precio de MNQ (nocional = QQQ x 41 x $2). El tramo final de NQ sigue cerrado para el laboratorio y no se abre.
4. Opciones (1): la versión de acciones con mayor neto en 2021-2023, con call si compra o put si vende. Strike más cercano al precio de apertura que tenga operaciones, primer viernes a 14 días o más. Entrada: precio medio (VWAP) de los primeros 30 minutos; salida: último precio del día de salida. Parada: si un cierre diario de la opción cae 50% o más, se sale a ese cierre.
$1,500 por operación (menos en opciones: contratos enteros que quepan; si no cabe uno, se salta), máximo 6 posiciones a la vez por mercado, una por instrumento; si sobran señales entra primero el salto mayor.

## Costos ida y vuelta
Acciones: 0.20% más 2 centavos por acción; corto: además 30% anual de préstamo. Memecoins: 1.04% (también se muestra 0.24%). MNQ: $2.50 por contrato. Opciones: 4% de la prima más $0.10 por contrato. Son supuestos. Paradas: se llenan al precio de parada, o a la apertura si abre peor.

## Períodos y criterio
- Diseño 2021-2023: se corren todas las versiones. En cada mercado se elige la de mayor neto.
- Reserva 2024-2025: se abre una sola vez y solo para la elegida, y solo si en diseño tuvo neto > 0. Excepción: opciones solo tiene historia en ese tramo, y se corre una vez pase lo que pase.
- PASA si en la reserva: neto > 0, factor de ganancia >= 1.2, 30 operaciones o más, neto > 0 sin sus 5 mejores operaciones, bruto medio >= 2 veces el costo, y supera al 95% de 1,000 repeticiones con días al azar en los mismos tickers y año.
- Con menos de 30 operaciones: "no se puede saber", no "funciona".
- Nada se ajusta después de ver resultados.
