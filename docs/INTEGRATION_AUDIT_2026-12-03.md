# Auditoría de integraciones externas (3 de diciembre de 2026)

Etapa 1 de 2. Nada se instaló todavía. Este documento dice qué existe hoy, qué es cada repositorio y qué se recomienda integrar o rechazar.

## Punto de partida verificado

- Punto de restauración: etiqueta git local `checkpoint-pre-integraciones-2026-12-03`. Guarda `main` (`4bdfdf9`) más los 25 archivos que estaban sin guardar (scripts y pruebas BTC, revisiones de velas, cambio de Terminal). La carpeta de trabajo no se tocó.
- Pruebas antes de cambiar nada: 701 pruebas recogidas, todas pasan (salida 0). Ruff limpio.
- Ya existe: datos (Yahoo, Coinbase, ccxt, Alpaca IEX solo lectura), indicadores, estrategias, detector de anomalías, motor de backtest con costos, walk-forward, simulación de apalancamiento, motor de riesgo que falla cerrado con kill switch, cartera, worker de paper cripto y acciones, diario auditado, cotizaciones Robinhood solo lectura, terminal web (React) y un módulo `intel` que ya usa Ollama local (qwen3.5 2b/4b/9b) con salida JSON validada.

## ¿Dónde están los "futuros"?

No hay código de futuros. Lo más cercano es la simulación de perpetuos cripto dentro de `backtest/leverage.py`, con financiamiento hipotético y sin datos reales de financiamiento. No hay especificaciones de contrato (multiplicador, tick, margen, vencimiento, rollover), ni datos de futuros, ni broker de futuros. El traspaso del 1 de diciembre lo deja como pendiente. Todo el trabajo real hasta hoy es BTC/cripto y acciones/ETF en paper.

## Repositorios

| Repo | ¿Auténtico? | Licencia | Actividad | Recomendación |
|---|---|---|---|---|
| TauricResearch/TradingAgents | Sí | Apache-2.0 | v1.0.1, 25 nov 2026 | Rechazar instalación. Construir el debate dentro de `intel` |
| openbq-org/OpenBB | Sí (ver nota) | Apache-2.0 | commits 29 nov 2026 | Integrar, acotado, en entorno aparte |
| goldmansachs/gs-quant | Sí | Apache-2.0 | 2.3.4, 27 nov 2026 | Rechazar integración. Uso opcional solo como verificador en pruebas |
| janestreet/agent_skills | Sí | MIT | 30 nov 2026 | Integrar adaptado como revisor de hipótesis |
| alpacahq/alpaca-mcp-server | Sí, oficial | MIT | v2.4.1, 4 nov 2026 | Rechazar el MCP para órdenes. Hacer adaptador Alpaca paper detrás del motor de riesgo |
| microsoft/qlib | Sí | MIT | v0.9.8, 8 oct 2026 | Diferir. Una sola prueba prerregistrada en entorno aparte |

### TradingAgents

El repositorio cambió. La versión 1.0 (24 nov 2026) es un asistente de investigación de terminal escrito en TypeScript. Ya no tiene el debate alcista/bajista; tiene agentes de renta variable, macro, cuantitativo y riesgo. Sus datos (precios, estados financieros, noticias) piden una clave de Tauric; no verifiqué el precio. Acepta Ollama como modelo. No coloca órdenes. El debate alcista/bajista estaba en la versión Python 0.7.1, ya reemplazada.

Razones para no instalarlo:
1. Sesgo de anticipación: un modelo de lenguaje ya "conoce" la historia hasta su fecha de entrenamiento. Un backtest de agentes sobre años pasados está contaminado. Solo una prueba hacia adelante en paper es válida.
2. Costo de máquina: diez o más agentes con qwen3.5:9b en 16 GB toman minutos por decisión.
3. El problema demostrado es el costo (2.2% ida y vuelta en Robinhood cripto). Un debate no reduce costos.
4. Duplicaría el módulo `intel`, que ya hace lo mismo localmente con validación estricta.

Alternativa: añadir a `intel` dos roles (alcista y bajista) y un juez, solo con Ollama local, un modelo a la vez, con caché. Salida estructurada: dirección, evidencia, incertidumbre, condición de invalidación, y "no operar" como respuesta por defecto. Toda propuesta pasa por el motor de riesgo. El LLM nunca calcula tamaños ni precios.

Prueba que decide si aporta (regla 6): prerregistrar una prueba hacia adelante de 30 días en paper, la misma regla base con y sin el filtro del debate, mismos costos. El filtro solo se queda si mejora el neto después de costos y la caída máxima. Cuenta como una idea más en el registro.

### OpenBB

El enlace `openbq-org` es correcto, no un error. GitHub redirige `OpenBB-finance/OpenBB` al mismo repositorio (mismo identificador, creado en 2020), que pasó en septiembre de 2026 a la fundación OpenBQ, financiada por BrightQuery. Licencia Apache-2.0 en el archivo, aunque GitHub la muestra como "Other". Commits activos.

Qué aporta que hoy no tenemos: datos macro sin clave (Fed, OECD, IMF, SEC), posicionamiento de futuros de la CFTC (COT), curvas de futuros de CBOE y futuros/opciones cripto de Deribit. Es la pieza que más acerca la parte de "futuros".

Cómo: entorno Python separado (el paquete completo es pesado), solo proveedores gratuitos sin clave. Un adaptador en `data/providers/` con caché, sello de hora, frescura y respaldo a la fuente actual. FRED pide una clave gratuita; queda opcional.

### GS Quant

Lo valioso (precios de derivados, modelos de riesgo, datos de mercado) exige credenciales Marquee de Goldman, solo para clientes. Lo que funciona sin credenciales (`gs_quant.timeseries`: volatilidad, correlación, caídas) duplica lo que ya hacen `risk/` y `portfolio/`. Uso opcional: instalarlo solo en el entorno de pruebas para comparar nuestros cálculos contra una implementación independiente.

### Jane Street Agent Skills

Contiene una sola habilidad, `socratic-tutor`, un tutor para aprender un tema. Ya tienes instalada una habilidad de tutor socrático. Propuesta: una habilidad del proyecto, `revisor-de-hipotesis`, adaptada de esa idea (MIT, con atribución). Antes de prerregistrar una estrategia, te pregunta una cosa a la vez: qué dato la contradiría, cuánto cuesta ida y vuelta, cuántas ideas se probaron antes. No toca la ejecución.

### Alpaca MCP

Es oficial. Por defecto usa paper, pero una sola variable (`ALPACA_PAPER_TRADE=false`) lo pasa a dinero real. Además, un MCP deja que la IA mande órdenes directamente, saltándose el motor de riesgo. Eso choca con la regla central del sistema.

Alternativa: un adaptador Alpaca en Python dentro de `phase7`, fijo a `paper-api.alpaca.markets`, que rechace cualquier dirección real y solo envíe órdenes aprobadas por el motor de riesgo. Robinhood sigue como principal. Requiere que tú crees una cuenta paper gratuita de Alpaca y guardes las claves en el llavero de la Mac. Yo no puedo crear la cuenta ni escribir claves.

### Qlib

Marco de aprendizaje automático para factores, pensado para acciones chinas diarias, con rebalanceo frecuente. Hay rueda para Python 3.12 en Mac. Va en contra del hallazgo principal: la alta rotación muere por costos. Propuesta: una sola prueba prerregistrada en entorno aparte (Alpha158 + LightGBM sobre datos diarios que ya tenemos, rebalanceo semanal, costos reales, período reservado intacto), contra efectivo y comprar y mantener. Si no gana, se rechaza y queda registrada como perdedora.

## Orden propuesto (etapa 2)

1. OpenBB acotado (datos macro y futuros, caché y frescura).
2. Adaptador Alpaca paper detrás del motor de riesgo (cuando existan las claves paper).
3. Habilidad `revisor-de-hipotesis`.
4. Debate alcista/bajista en `intel` y su prueba hacia adelante prerregistrada.
5. Prueba única de Qlib.
6. Paneles del terminal solo para lo que ya funcione con datos reales: fuentes y frescura, propuestas y desacuerdos, salud de integraciones, comparación con S&P 500.

Rechazados: instalar TradingAgents, integrar GS Quant y el MCP de Alpaca para órdenes.

## Fuentes

- API pública de GitHub para cada repositorio (dueño, licencia, últimos commits, versiones).
- [OpenBQ](https://openbq.org/), [openbq-org en GitHub](https://github.com/openbq-org), [OpenBB](https://openbb.co/).
- READMEs de TradingAgents, alpaca-mcp-server y agent_skills; PyPI de openbb, gs-quant y pyqlib.
