# Laboratorio con monedas: miles de combinaciones. Prerregistro

Escrito el 25 de diciembre de 2026, antes de correr la cuadrícula. Solo historial, dinero ficticio. No toca ninguna prueba en vivo.

## Datos
- Velas de 1 hora de Coinbase: BTC, ETH, SOL, XRP, DOGE, ADA y LINK, las 7 de T4. XRP incluye 2019 a enero de 2021, que faltaba en el estudio del 24 de diciembre.
- **Para escoger: julio de 2015 a junio de 2024.** Ya visto por muchas pruebas anteriores, así que ganar aquí es evidencia débil.
- **Para confirmar: 1 de julio de 2024 a 27 de noviembre de 2026.** No es limpio: ya se usó con otras reglas (M2, 200 días diaria, apalancamiento). Estas reglas no se han visto ahí. Esos precios no se bajan hasta que la elegida esté escrita. Desde el 28 de noviembre de 2026 queda reservado.
- Las 7 monedas se conocen porque sobrevivieron. Por eso la elegida también se prueba en monedas que no se usaron para escoger, incluidas las retiradas.

## Reglas de ejecución
Las del motor quant-ai: compra en la apertura siguiente a la señal, stop fijo en toda operación, si el precio salta sale al precio de apertura, si stop y objetivo caen en la misma vela cuenta el stop, una posición por moneda, 4 a la vez, 3 compras al día (día de Nueva York), $1,500 por operación (máximo 15% de la cuenta y 1% del volumen de la vela) y su filtro de spread anormal. Cuenta de $10,000. Sin parada de cuenta, como pidió Victor el 24 de diciembre. Solo compras.
El simulador rápido repitió las 962 operaciones de T4 con 7 monedas, al centavo ($22,295.11, caída $2,343).

## Cuadrícula: 94,320 combinaciones
186 entradas x 4 filtros x 5 stops x 4 objetivos x 6 tiempos = 89,280, más 5,040 de rango de apertura.
- Filtros: ninguno, moneda sobre su promedio de 200 días, BTC sobre el suyo, moneda sobre su promedio de 50 días.
- Stop: 1, 2, 4, 8, 12 veces el ATR de 14 horas. Objetivo: ninguno, 1.5, 3, 6 veces el riesgo. Tiempo máximo: 12, 24, 72, 168, 336, 720 horas.

| Familia | Entradas | Por qué |
|---|---|---|
| Ruptura de máximo de 1 a 60 días, con y sin volumen | 20 | no probada con salidas de días |
| Cruce de medias, con y sin ADX | 22 | incluye la vecindad de T4 para medir si T4 fue suerte |
| Impulso ajustado por volatilidad | 24 | M2 falló con un solo valor; aquí se mide toda la zona |
| RSI bajo | 20 | nueva con espera de días |
| Caída bajo su promedio | 25 | nueva |
| Compresión y ruptura | 12 | nueva |
| Rebote tras caída fuerte | 20 | nueva |
| Día y hora de la semana | 28 | nueva |
| Moneda atrasada respecto a BTC | 15 | nueva |
| Rango de apertura, día UTC | 21 x 240 | D1 falló en BTC con un solo valor; Victor pide esta familia |

No se incluyen porque ya fallaron: ventas en corto, stop que sube, monedas más fuertes, más monedas, apuestas mayores.

## Costos
Decide 0.24% ida y vuelta (Binance.US). Se informan 1.55% y 2.20%.

## Cómo se escoge
- Nota de cada combinación: ganancia semanal neta promedio entre su variación, anualizada (Sharpe).
- **Nota suavizada:** la mediana entre la combinación y sus vecinas a un paso. Evita escoger un pico aislado.
- Elegibles: 100 operaciones o más, pérdida promedio menor que la ganancia promedio, costos no mayores que la mitad del bruto, neto mayor que $0 sin su mejor moneda.
- **Candidata A:** la mejor nota suavizada. **Candidata B:** la mejor con correlación semanal menor de 0.5 con T4 (regla 4 del proyecto). Pueden ser la misma.

## Controles contra trampa, solo con datos hasta junio de 2024
Obligatorios:
1. **Caminar hacia adelante:** cada año de 2018 a junio de 2024 se opera la mejor nota suavizada calculada solo con el pasado (30 operaciones o más, costos hasta la mitad del bruto). La suma debe ser positiva, mayor que tener el mismo dinero promedio en las monedas, y ganar al menos 4 de los 7 tramos.
2. **PBO** (16 bloques, 12,870 repartos) de 0.20 o menos.
3. **Precios barajados:** la misma búsqueda completa en mercados con los días revueltos, que conservan cuánto subió cada moneda pero no el orden. La mejor nota real debe superar al 95% de los barajados. No vale para rango de apertura, que vive dentro del día; esa familia queda fuera de este control y su candidata no podría aprobarlo.
4. **Vecinas:** al menos 70% con neto positivo.
Informados, y necesarios para decir "demostrada": Reality Check de White contra tener el mismo dinero promedio en las monedas (p menor de 0.05) y Deflated Sharpe con todas las pruebas (0.95 o más).

## Confirmación, una sola vez
- Solo B, y solo si se cumplen los 4 obligatorios y B pasa el 4. Si A tiene correlación de 0.5 o más con T4 se considera prima de T4 y **no** se corre en 2024 a 2026, porque T4 no puede verse ahí.
- Pasa si, neto a 0.24%: gana más de $0, más que tener el mismo dinero promedio en las monedas, 30 operaciones o más, pérdida promedio menor que ganancia promedio y costos hasta la mitad del bruto.
- Pasar solo da derecho a proponerle a Victor una prueba en vivo con dinero ficticio. T4 no se cambia salvo que la nueva la supere en neto y en neto entre caída en los mismos años.

## Conteo
Estas 94,320 cuentan todas, más unas 500 anteriores del proyecto (reconstruido: 360 combinaciones, 36 del Nasdaq, 20 de monedas, 24 de tamaños y salidas, y el resto).
