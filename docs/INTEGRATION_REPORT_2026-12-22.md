# Reporte final: integración de repositorios externos

Fecha: 22 de diciembre de 2026. Auditoría previa: [INTEGRATION_AUDIT_2026-12-03.md](INTEGRATION_AUDIT_2026-12-03.md). Punto de restauración previo a todo: etiqueta git `checkpoint-pre-integraciones-2026-12-03`.

## Versiones instaladas

| Componente | Versión | Dónde |
|---|---|---|
| OpenBB (núcleo y proveedores gratis) | openbb-core 2.0.1, proveedores 2.0.0 | `.venv-openbb`, fijado en `integrations/openbb/requirements.lock` |
| Microsoft Qlib + LightGBM | pyqlib 0.9.7, lightgbm 4.7.0 (requiere `libomp` de Homebrew) | `.venv-qlib`, fijado en `integrations/qlib.requirements.lock` |
| Jane Street agent_skills | idea del `socratic-tutor` (MIT), reescrita | `.claude/skills/revisor-de-hipotesis/` |
| TradingAgents, GS Quant, Alpaca MCP | no instalados | ver rechazos |

## Integrado y verificado

1. **OpenBB, solo fuentes gratis** (`src/quant_ai/data/external.py`, `integrations/openbb/bridge.py`). Tasa de fondos federales (Fed), IPC de EE. UU. (OECD), posiciones COT del futuro de Bitcoin de CME (CFTC) y curvas de futuros BTC y ETH (Deribit). Caché con vencimiento, respaldo a la última copia buena, registro de errores y carga "en el tiempo": cada dato solo aparece desde que de verdad se publicó. Corrección de Claude: la tasa del viernes ya no aparecía el sábado (anticipación en fines de semana y feriados). Prueba real: 5 de 6 fuentes descargaron; CBOE responde 403 y queda marcado como no confiable.
2. **Debate alcista/bajista** (`src/quant_ai/intel/debate.py`), sobre los modelos locales de Ollama que ya existían. Analistas técnico, de noticias y fundamental; alcista, bajista, réplica y juez. Solo puede **vetar** una propuesta que ya generó la regla determinista; si apoya, la misma propuesta exacta pasa al motor de riesgo, que decide. Sin propuesta, no hay operación. Su prueba con y sin IA la lleva el hilo "Probar si la IA mejora el bot".
3. **Revisor de hipótesis** (habilidad del proyecto). Interroga una idea antes de prerregistrarla. No toca ejecución.
4. **Terminal**: sección "Integrations & AI research" en la página System, con datos reales: frescura de cada fuente, errores reales, modelos de Ollama y por qué no pueden correr, debates registrados, veredicto de Qlib y habilidades. Verificada en el navegador.

## Probado y rechazado

- **Qlib (prueba prerregistrada, idea 1 de su familia): FALLA.** Ver [qlib_etf_weekly_result.md](qlib_etf_weekly_result.md). En cada uno de los 12 reentrenamientos anuales el modelo se detuvo en la ronda 1: predijo el mismo número para las 19 ETF. No encontró señal en los datos. La cartera terminó siendo SPY, QQQ e IWM por el orden de desempate, comprados una vez y mantenidos. En la prueba final ganó 84.6% contra 102.9% de SPY, con caída máxima de 28.7% contra 24.1%. Qlib no se integra al flujo.
- **TradingAgents:** la versión 1.0 es otra herramienta (TypeScript, sin debate, datos con cuenta Tauric). El debate se construyó dentro del sistema.
- **GS Quant:** lo útil requiere credenciales de cliente de Goldman; lo gratis repite `risk/` y `portfolio/`.
- **Alpaca MCP:** deja que la IA envíe órdenes sin pasar por el motor de riesgo y pasa a dinero real cambiando una variable. Alpaca paper queda pendiente como conector propio cuando existan claves paper.

## Pruebas

- Antes: 701 pruebas, todas pasan. Después: 764 pasan, 2 en vivo excluidas a propósito, Ruff limpio.
- Nuevas: OpenBB (11), debate (20), terminal (6), reglas semanales de Qlib, y la regresión de anticipación en fines de semana.

## Rendimiento contra la versión anterior

No hay mejora de rentabilidad demostrada. Lo nuevo es acceso a datos de futuros y macro sin anticipación, y un debate que solo puede quitar operaciones. Ninguna estrategia nueva pasó.

## Bloqueos pendientes

- **Memoria:** con 16 GB y las apps abiertas, la Mac tenía 0.08 GB "estrictamente libres". El planificador exige 3 GB libres más el modelo, así que el debate se niega a correr. Falla de forma segura, pero no corre hasta que haya memoria.
- **Futuros:** sigue sin haber reglas de contrato (multiplicador, tick, margen, vencimiento) ni broker de futuros. Lo nuevo son solo datos.
- **Alpaca paper:** requiere que Victor cree una cuenta paper gratis y guarde las claves en el llavero.
- **CBOE:** bloquea la descarga automática (403).

## Comandos para reiniciar

```bash
cd /Users/victor/Projects/quant-ai
.venv/bin/python -m quant_ai.data external refresh
.venv/bin/python -m quant_ai.data external status
.venv/bin/python -m quant_ai.intel debate --features-json RUTA.json --dry-run
.venv-qlib/bin/python -I scripts/research_qlib_etf_weekly.py
scripts/run_terminal.sh
.venv/bin/pytest
```

Para rehacer los entornos aislados: `python3.12 -m venv .venv-openbb && .venv-openbb/bin/pip install -r integrations/openbb/requirements.lock` (igual con `.venv-qlib` e `integrations/qlib.requirements.lock`, más `brew install libomp`).
