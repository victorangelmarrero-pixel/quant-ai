# Strategy Lab: cómo funciona y cómo usarlo

> **Desde el 25 de diciembre de 2026, 4:17 PM:** `#lab` (botón "Laboratorio") es una sola página corta: resultados, mapa 3D y Monte Carlo
> (`frontend/src/pages/lab/Lab.tsx`). Todo lo que describe esta guía, incluido order flow, sigue en `#lab-completo`, que no sale en ningún menú.

Laboratorio de investigación. No envía órdenes, no usa llaves de trading y no puede aprobar dinero real. Reglas fijadas antes de ver
resultados: [ORB y familias](strategy_lab_preregistration.md), [IFVG, subasta y order flow](ifvg_preregistration.md). Resultados y
límites: [informe](strategy_lab_informe.md).

## Partes

| Parte | Archivos | Qué hace |
|---|---|---|
| Datos | `lab/data.py`, `daily.py`, `ifvg.py` (`Days`), `flow/mbo.py` | Velas de 1 minuto en sesión, día completo de 24 h, fondos diarios, libro de órdenes. Cada conjunto lleva su huella SHA-256 |
| Estrategias | `orb.py` (100,000), `families.py` + `daily.py` (9 familias), `ifvg.py` (2,700 por lado), `auction.py` (192 por lado) | Interfaz común `Family`: matriz rápida, libro de operaciones, vecinos, identidad |
| Búsqueda | `optimize.py` | Exhaustiva, al azar, bayesiana (TPE), genética y NSGA-II con el mismo presupuesto |
| Estadística | `metrics.py`, `overfit.py`, `montecarlo.py`, `robustness.py`, `regimes.py`, `score.py` | PBO, Reality Check, Sharpe corregido, 10,000 simulaciones, vecinas, costos, tipos de mercado, nota |
| Separación | `splits.py`, `vault.py` | 60/20/20, walk-forward, validación cruzada con purga, reserva cerrada con registro de aperturas |
| Order flow | `lab/flow/` | Barras, footprint, perfil, 9 detectores, libro, manejo de la operación, 25 variables, estrategias A a J |
| Filtros | `confluence.py`, `studies.py` | 8 filtros y ablación del modelo sobre el IFVG |
| Ejecución | `runner.py`, `guard.py`, `store.py` | Cola, pausas, reanudación, SQLite, exportar, ciclo autónomo |
| Pantalla | `api/lab.py`, `api/flow.py`, `frontend/src/pages/lab/` | 14 pestañas de experimentos y 13 de order flow |

Los datos y resultados viven en `data/lab/` (fuera de git). Cada experimento guarda `manifest.json`, `configs.parquet` con **todas** las
configuraciones, `trades.parquet` y un JSON por prueba. Repetir un experimento crea `-r2`; nunca pisa el anterior.

## Comandos

```bash
.venv/bin/python -m quant_ai.lab datasets                       # qué hay importado
.venv/bin/python -m quant_ai.lab queue ORB-MNQ-B                # presets: ORB-NQ-A, ORB-MNQ-B, FAMILIAS-C, IFVG-LARGO, IFVG-CORTO, SUBASTA-LARGO, SUBASTA-CORTO
.venv/bin/python -m quant_ai.lab run                            # trabaja la cola (descansa del minuto 58 al 5)
.venv/bin/python -m quant_ai.lab pause ID                       # también resume, cancel, rerun, archive
.venv/bin/python -m quant_ai.lab auto --max-experiments 5 --max-hours 2
.venv/bin/python -m quant_ai.lab export ID csv salida.csv
.venv/bin/python -m quant_ai.lab report --output informe.md
```

## Importar datos

```bash
# velas de un minuto (Databento ohlcv-1m, CSV o Parquet)
.venv/bin/python -m quant_ai.lab import NQ-1min archivo.csv.zst --tick 0.25 --symbol NQ --source "Databento GLBX.MDP3 ohlcv-1m"
# día completo, para niveles de Asia, Londres y noche; usa los mismos días y contratos del conjunto regular
.venv/bin/python -m quant_ai.lab import-24h NQ-24h archivo.csv.zst --regular NQ-1min
# una sesión del libro de órdenes completo (unos 15 segundos por día)
.venv/bin/python -m quant_ai.lab import-mbo glbx-mdp3-20240604.mbo.dbn.zst --day 2024-06-04
```

Un día nuevo de libro aparece solo en las secciones de order flow. QQQ no es NQ: solo se usa como comprobación.

## Order flow: ¿anticipa y da tiempo?

```bash
# grabar libro público y medir el retraso de esta Mac (segundos)
.venv/bin/python -m quant_ai.lab.flow.edge.collect 7200
# retraso, prueba en NQ, QQQ y monedas; el día guardado (nq-reserve) solo se abre una vez
.venv/bin/python -m quant_ai.lab.flow.edge.run latency
```

Resultado en `docs/orderflow_edge_informe.md` y en la página `#flujo`.

## Garantías que se prueban solas

- Todo detector declara la barra en que se conoce (`known`). Cortar los datos en la barra n da los mismos eventos conocidos hasta n.
- Una sola posición a la vez: el libro de operaciones se revisa y el experimento falla si hay dos superpuestas.
- El motor rápido coincide con un simulador lento escrito aparte.
- La reserva se abre una vez, solo si un candidato pasó todo lo anterior, y queda registrado.
- Los umbrales que las reglas originales no daban están en `Assumptions` (`ifvg.py`) y `Thresholds` (`flow/detect.py`) como supuestos configurables.

`.venv/bin/pytest tests/test_lab_*.py` corre solo estas pruebas.
