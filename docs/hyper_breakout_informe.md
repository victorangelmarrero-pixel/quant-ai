# Rupturas de 4 horas en Hyperliquid: informe final (25 de diciembre de 2026)

Reglas fijadas antes de probar: [prerregistro](hyper_breakout_preregistration.md). Todo es simulado: no hay llaves, billetera ni forma de
mandar una orden real.

## Respuesta corta
**No se ha demostrado una ventaja repetible.** Las reglas fijas pasaron el criterio escrito en 2020 a 2024 y en 2024 a 2025, pero en el último
año perdieron 9%. Con todos los datos reales de Hyperliquid juntos (27 meses, 305 operaciones) ganaron $2,476 con $10,000, y un
resultado así o mejor sale 25 de cada 100 veces sin ninguna ventaja. La mejor de las 2,938 versiones no pasó.

| Período | Neto | Bitcoin sin vender | Profit factor | Caída máxima | Operaciones | Aciertos | Costo / bruto |
|---|---|---|---|---|---|---|---|
| Mar 2020 a ago 2024 (Binance) | +$15,998 | +$59,027 | 1.28 | 26% | 500 | 36% | 18% |
| Oct 2024 a 23 dic 2025 (una sola vez) | +$3,579 | +$3,789 | 1.35 | 16% | 159 | 37% | 16% |
| 24 dic 2025 a 23 dic 2026 (Replay B) | -$879 | -$4,624 | 0.90 | 32% | 146 | 22% | no aplica: perdió antes de costos |

Años calendario, 2020 a ago 2024: +$1,130, +$9,398, +$2,177, +$5,994, -$2,700. Positivos 4 de 5.

## 1. Qué se hizo
Datos públicos de Hyperliquid (velas, precios en vivo, funding, libro, reglas de cada contrato); señales; 5 filtros de Bitcoin y sin filtro; 7
stops; 10 salidas; tamaño por riesgo; límite de 3 posiciones; límite diario de 3% que sobrevive reinicios; máquina de órdenes con recuperación;
exchange simulado con fallos; auditor independiente; concentración, rachas, oportunidades perdidas y comparaciones; replay de fechas libres;
precios inventados; cuenta simulada en vivo; página "Rupturas en cripto".

## 2. Archivos
- Nuevos: `src/quant_ai/hyper/` (client, data, signals, rules, engine, audit, analysis, study, wide, exchange, machine, stream, paper, synthetic,
  video, register), `src/quant_ai/api/breakout.py`, `frontend/src/pages/lab/Breakout.tsx`, `breakout.css`, `tests/test_hyper_*.py`,
  `scripts/launchd/com.quantai.cryptobreakout.plist` (sin instalar) y tres documentos `docs/hyper_breakout_*`.
- Modificados: `src/quant_ai/api/app.py` (una ruta), `frontend/src/App.tsx` (una página), `pyproject.toml` (largo de línea).
- El laboratorio tiene una fila nueva, `RUPTURAS-4H-2f2ff9`, con las 2,880 versiones. Nada anterior se borró.

## 3. Pruebas de seguridad
125 pruebas nuevas, todas pasaron: 45 del motor, 67 de fallos (las 40 pedidas y más), 6 de la cuenta en vivo y 7 de la página. La suite completa
del proyecto también pasó. Pasarlas demuestra que el programa se comporta bien, no que gane dinero.
Fallos encontrados y corregidos antes de los resultados finales: los créditos de funding no se sumaban, y una moneda retirada (LUNA) dejaba una
posición ocupando puesto para siempre. El segundo solo cambiaba la prueba de monedas desaparecidas ($7,303 pasó a $5,437).

## 4. Datos
Hyperliquid solo entrega 5,000 velas de 4 horas: desde el 13 sep 2024 (HYPE, 5 dic 2024), sin huecos. Antes, archivo público de Binance: SOL y XRP
tienen 30 velas faltantes cada una, contadas y sin rellenar. Funding real completo en el Replay B (100% en las 8 monedas).

## 5. Reglas usadas
Ruptura de 20 velas más 0.25 ATR; vela 1.5 veces lo normal; Bitcoin con promedios de 20, 50 y 200; funding en contra hasta 0.05% por 8 horas; stop a 2
ATR; stop que sigue a 3 ATR; sin meta. 1% de riesgo, 3 posiciones. Comisión 0.045%, deslizamiento 0.03% y 0.08% en stops. El video no
publica sus fórmulas: estas son supuestos.

## 6. Replay 365 contra el video
| | Video | Replay A, sin funding | Replay B, con funding |
|---|---|---|---|
| Capital final | $12,532 | $9,123 | $9,121 |
| Ganancia | +25.3% | -8.8% | -8.8% |
| Bitcoin | -44.6% | -46.2% | -46.2% |
| Operaciones / ganadoras | 80 / 24 | 147 / 33 | 146 / 32 |
| Pérdidas seguidas | 21 | 18 | 19 |
| Caída máxima | 23% | 32.7% | 32.3% |
| Límite diario | 12 | 9 | 11 |
| 5 mejores / el resto | $4,316 / -$1,784 | $3,190 / -$4,067 | $3,144 / -$4,023 |
| Mejor operación | $1,348 (XRP) | $877 | $864 (LINK) |

Por qué difiere: faltan sus fórmulas, tres de sus monedas y su salida; aquí hay casi el doble de operaciones, así que sus filtros son más estrictos o
su salida más lenta. Bitcoin coincide de cerca, o sea que el año es el mismo. No se ajustó nada para acercarse. Esto no prueba que el video mienta;
prueba que la idea depende mucho de detalles que no enseña.

## 7. Funding
Costó $2,612 en 2020 a 2024, $499 en 2024 a 2025 y $104 en el último año. El filtro de funding ayudó poco en los dos primeros períodos
y nada en el último (-$791 sin filtro).

## 8. Concentración
Las 5 mejores son 81% de la ganancia de 2020 a 2024 y 154% de la de 2024 a 2025. Restando las 10 mejores, los tres períodos pierden. Repitiendo todo sin
esas señales: +$7,679, -$464 y -$1,801. Las ganadoras de 5 veces el riesgo aparecieron en los 5 años de desarrollo, en validación (6) y en el último año
(7): se repiten, pero en el último año no alcanzaron para pagar las pérdidas.
Compras y cortos: en 2020 a 2024 las compras dieron $13,254 y los cortos $2,880; en 2024 a 2025, +$6,185 y -$2,557. La ganancia depende sobre todo de mercados que suben.

## 9 y 10. Caídas y rachas
Último año: caída de 32%, 321 días sin recuperar y 19 pérdidas seguidas. Con ese comportamiento, en 80 operaciones hay 95% de probabilidad de 10
pérdidas seguidas y 27% de 20. Bajar el riesgo tras rachas no mejoró el resultado en 2020 a 2024.

## 11. Revisión de cuentas
Otro programa rehízo cada resultado desde las compras y ventas: diferencia menor de $0.01 en los tres períodos. Posiciones encimadas en la misma moneda: 0.
Máximo a la vez: 3. Ejemplo real: LINK, compra de 337.7 a $8.6847 el 11 ago 2026 a las 8:00 AM y salida a $11.3018 el 22 ago a las 12:00 AM (hora de Puerto
Rico). Bruto $883.80, menos $3.04 de comisión y $16.95 de funding: $863.82.

## 12. Comparaciones, último año
Efectivo $0; Bitcoin -$4,624; Ethereum -$4,856; las 8 monedas -$2,331; sin filtro de Bitcoin -$3,050; ruptura simple -$4,999; solo compras -$420; solo
cortos -$479. Contra las estrategias de cripto que ya existen no hay comparación en las mismas fechas: ese tramo está reservado para ellas.

## 13. Estadística
- Reglas fijas: pasaron las 7 condiciones escritas. Probabilidad de un resultado así o mejor sin ventaja: 3% en desarrollo, 15% en validación, 53% en
  el último año, 25% en todo Hyperliquid.
- La mejor de todas: ganó $2,634 en validación, pero PBO 0.52 (máximo 0.20), Reality Check 0.24 (menos de 0.05) y Sharpe corregido 0.94 (0.95). **No pasó.**
  En el último año perdió $1,980. Escogiendo de nuevo cada 3 meses, la ganancia fue 0.3% en total.
- Se contaron 2,938 versiones. El 99.7% ganó en 2020 a 2024: fue un período fácil para estas monedas, no una señal de calidad.
- El filtro de Bitcoin ayudó en desarrollo y en el último año, pero no en validación (+$7,612 sin él). Ninguna confirmación extra se probó fuera
  de desarrollo.

## 14. Debilidades
1. Las 8 monedas se escogieron sabiendo que sobrevivieron. Con las más negociadas de cada momento, incluidas las retiradas, 2020 a 2024 baja de
   $15,998 a $5,437, y $1,481 vienen de un solo corto en la caída de LUNA.
2. Antes de septiembre de 2024 los precios son de Binance.
3. Es rentable solo si se aguantan rachas de 12 a 19 pérdidas.
4. En cuentas de $100 funciona casi igual (+149%, +39%, -8%), pero algunas señales se pierden por el mínimo de $10.

## 15. Lo que falta o no se puede saber
- **Puerto Rico:** los términos de la página de Hyperliquid excluyen a Estados Unidos y no nombran a Puerto Rico; desde esta Mac la página muestra
  el aviso de lugar restringido. Aunque la idea ganara, hoy no se podría operar ahí.
- Sin libro de órdenes histórico: el deslizamiento es un supuesto prudente. El flujo de órdenes es aproximado y solo existe en Binance.
- El último año ya se vio. Lo único nuevo sería la prueba en vivo.

## 16. Cómo abrirlo
Página "Rupturas en cripto" en la barra del Dashboard (`#rupturas`). La prueba en vivo está lista, **desactivada y sin empezar**: necesita el sí de Victor.
Regla propuesta para esa prueba, antes de empezar: 180 días, mismas reglas, sin cambios; sirve si gana después de costos con profit factor mayor de
1.10 y al menos 50 operaciones.
