# Propuesta: que el bot guarde cada decisión

22 de diciembre de 2026. **No está aplicada.** Ninguna prueba en marcha se toca.

## Problema

Las pruebas por hora guardan cuántas señales rechazó cada cuenta y por qué motivo, pero no la hora ni la moneda.
El dashboard las reconstruye con las mismas reglas y precios, y confirma que los totales coinciden. Eso tarda más
según avanza la prueba, y deja de funcionar si alguien cambia las reglas del programa.

## Cambio propuesto

- Al cerrar cada hora, escribir un archivo aparte `decisions/<hora>.json` con las decisiones de esa hora: moneda,
  estrategia, versión, tipo (señal, compra, venta o rechazo), motivo, stop, meta y los números de cada condición.
- Los datos ya existen en memoria: `result.audit` en `src/quant_ai/phase7/engine.py`. Solo falta escribirlos.
- No cambia `state.json`, el journal, las reglas, los costos ni la huella de configuración.
- Se escribe después de guardar la hora. Si falla, la prueba sigue y el dashboard marca esa hora como reconstruida.
- Solo se usaría en pruebas **nuevas**, con su propia carpeta. Las actuales terminan como empezaron.

## Pruebas necesarias antes de usarlo

1. Correr la misma ventana con y sin el cambio: `state.json` y el journal deben salir idénticos.
2. Sumar los rechazos guardados por motivo y cuenta: deben dar los mismos totales que `rejections`.
3. Comparar cada decisión guardada con la reconstruida por `api/live_replay.py`: cero diferencias.
4. Apagar el programa a mitad de una hora y reanudarlo: sin horas perdidas ni repetidas.
5. Simular disco lleno o carpeta sin permiso: la hora se guarda igual.
6. Medir el tiempo de cierre de cada hora y el espacio de 28 días con 65 cuentas.
7. Revisar en el registro que nunca hay dos posiciones abiertas de la misma moneda en una cuenta.

## Estado

Victor pidió construirla en una copia aislada. Está hecha y probada en `~/Desktop/Quant AI/Registro-decisiones`
(ver `LEEME.md`), sin los números de cada condición. No está instalada aquí. Victor decide si se instala.
