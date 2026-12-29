# Rupturas en Hyperliquid: punto de avance
- 25 dic, 4:35 PM: código en `src/quant_ai/hyper/` (client, data, signals, rules, engine, audit), pruebas en `tests/test_hyper_*`.
  Datos en `data/hyper/`. Reglas fijadas en `docs/hyper_breakout_preregistration.md`. No se ha corrido ninguna versión todavía.
- Falta: study.py (rejilla, validación, replays), análisis, máquina de órdenes con pruebas de fallos, papel, pantalla, informe.
- Hallazgo: los términos de app.hyperliquid.xyz (15 jun 2026) excluyen a Estados Unidos, y desde Puerto Rico la página muestra el aviso de lugar restringido.
- 25 dic, 4:45 PM: listos `exchange.py`, `machine.py`, `paper.py`, `stream.py` y 117 pruebas. Corriendo `study.py grid changes base pick` (registro en `data/hyper/study.log`).
- Orden que falta: `study.py validate` (una sola vez), `study.py replay`, prueba con monedas que desaparecieron, ensayo corto del papel, API y pantalla, informe.
- 25 dic, 7:05 PM: datos completos. Validación abierta (una vez) y replays corridos; resultados en `data/hyper/results/`. La base PASA el criterio escrito (desarrollo +$15,998, validación +$3,579) y la escogida NO (PBO 0.52, Reality Check 0.24, DSR 0.94). Replay 365: A -$877, B -$879, escogida -$1,980. Supervivencia (`wide.py`): base +$7,303.
- Falta: revisar cierres de monedas retiradas en `wide`, pruebas estadísticas de la base, ensayo corto del papel, API, pantalla, informe de 16 puntos.
- 25 dic, 7:20 PM: ensayo de 4 minutos con precios en vivo sin errores (carpeta temporal). Listos `api/breakout.py`, página `#rupturas` (`frontend/src/pages/lab/Breakout.tsx`), registro en el laboratorio (`RUPTURAS-4H-2f2ff9`) y plist sin instalar. Copia del frontend anterior en `data/backups/frontend-*-antes-rupturas`.
- Falta: pruebas completas, publicar `frontend/dist` y reiniciar 8765 (avisar al coordinador), informe de 16 puntos, PROJECT_STATE, registro de estrategias, memoria.
- 25 dic, 7:20 PM: informe listo (`docs/hyper_breakout_informe.md`), 1,253 pruebas del proyecto pasan. Página compilada en `data/backups/dist-rupturas-lista`, SIN publicar.
- Falta: visto bueno del coordinador, copiar esa carpeta a `frontend/dist` y reiniciar 8765 (evitar minutos 30, 50 y 58 a 5). Servidores de ensayo en 8799 y 5199: apagarlos.
- 25 dic, 7:20 PM: visto bueno del coordinador. Página recompilada en `data/backups/dist-rupturas-lista` con el título nuevo y sin botón de empezar (`START_ALLOWED = False` en `api/breakout.py`).
- Falta: que el hilo del dashboard reinicie su proceso 8765; después copiar `dist-rupturas-lista` a `frontend/dist` y comprobar En vivo, Laboratorio, Rupturas y los bots.
- 25 dic, 7:20 PM: PUBLICADA en 8765 (`#rupturas`). En vivo, Laboratorio y Rupturas abren; los bots siguen con los mismos procesos. La prueba en vivo sigue desactivada y sin empezar.
- Falta: solo la decisión de Victor sobre la prueba en vivo.
