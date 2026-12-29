# Notas de la prueba de tendencia de 200 días

Notas al lado de `docs/btc_trend200_live_preregistration.md`. No cambian la regla, los costos ni el criterio.

## 22 de diciembre de 2026, antes de empezar: riesgo de la vela de 23:00 UTC

- Si Coinbase no publica la vela de 23:00 UTC de un día, ese día no tiene cierre y el promedio de 200 días queda
  incompleto. La regla no decide hasta 200 días después y se queda como estaba: comprada o en efectivo. La versión
  con stop conserva su stop durante ese tiempo.
- Pasó 2 veces en el historial de julio de 2015 al 29 de noviembre de 2026: 2017-02-28 y 2020-09-04. Coinbase
  sigue sin tener esas velas, ni de 1 hora ni de 1 minuto. Los 201 días previos al inicio están completos.
- Si la vela solo llega tarde, el programa reintenta una hora después. Si entonces todavía falta, acepta el hueco.
- Se decidió dejar la regla como está. Si falta una vela, la fecha aparece en `missing_daily_closes` de
  `data/paper/btc-trend200/health.json`, y se informa junto al resultado.

## 24 de diciembre de 2026: detenida por decisión de Victor

- Victor pidió que la prueba de 200 días con siete monedas (`crypto-trend-week`, T4) la reemplace. No se detuvo por su
  resultado. No se evaluó, así que no cuenta como aprobada ni como fallida.
- Se detuvo a las 23:01 UTC. Últimos datos guardados: 2026-12-24 12:00 UTC. Las dos cuentas quedaron en efectivo, con
  $10,000 cada una, sin posiciones abiertas y sin operaciones. Tomaron una decisión, la del cierre del 23 de diciembre:
  efectivo, con BTC en $47,002.85 y su promedio de 200 días en $68,580.10.
- El trabajo `com.quantai.btctrend200` quedó descargado y deshabilitado, y no vuelve al reiniciar la Mac. Su archivo en
  `~/Library/LaunchAgents` y todo `data/paper/btc-trend200` siguen ahí, sin cambios.
- Para volver a encenderla: `launchctl enable gui/$(id -u)/com.quantai.btctrend200` y luego
  `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.quantai.btctrend200.plist`. Recuperaría los días que falten
  con las velas de Coinbase; habría que anotar el tiempo que estuvo detenida.
