# Dos ideas sacadas de los bots de IA: prerregistro
Escrito el 24 de diciembre de 2026, antes de correr nada. No cambia después de ver resultados. Las 2 se reportan, ganen o pierdan, y cuentan como 2 ideas nuevas.

## Lo que ya se sabe
Los precios de QQQ de 2016 a 2026 ya se usaron para la zona de ruido, así que su resultado base se conoce. Estas 2 reglas nunca se han corrido en el proyecto. Pasar aquí solo da derecho a una prueba hacia adelante con dinero ficticio. La prueba en vivo de la zona de ruido (V2) no se toca.

## Datos y costos
QQQ por minuto, Alpaca SIP, sesión regular, 2016 a 27 nov 2026. $1,500 ficticios por operación, sin apalancamiento. Una sola posición a la vez, nada pasa la noche. Costo ida y vuelta: lo mayor entre 0.02% y 2 centavos por acción. Exigente: 0.05%.

## Idea P1: regresar a la zona de valor (viene del Volume Profile de la publicación del foro)
- Zona de valor de ayer: se reparte el volumen de cada minuto en partes iguales entre todos los niveles de 5 centavos entre su mínimo y su máximo. Desde el nivel con más volumen se añade, uno a uno, el nivel vecino (arriba o abajo) con más volumen hasta juntar 70% del volumen del día. Empate: arriba.
- Contexto: hoy abre fuera de esa zona (primer precio de la sesión).
- Entrada: dos velas seguidas de 30 minutos, contadas desde las 9:30, cierran dentro de la zona. Si abrió por debajo, compra; si abrió por encima, vende en corto. Ejecuta en la apertura del minuto siguiente. Última entrada a las 15:00. Máximo una operación por día. Si el precio de entrada ya está fuera de la zona, no se entra.
- Salida con ganancia: llega al otro borde de la zona.
- Stop: una vela de 30 minutos cierra otra vez fuera, por el borde por donde entró; o 1% en contra, revisado cada minuto. Si un minuto toca la meta y el stop de 1%, cuenta el stop. Si nada pasa, sale al cierre.

## Idea P2: zona de ruido solo con volumen alto (viene del "volumen" del bot de cTrader)
Regla V2 idéntica, con un solo cambio: para ENTRAR, el volumen acumulado desde la apertura hasta esa hora tiene que ser mayor o igual que el promedio de los 14 días válidos anteriores a la misma hora. Las salidas no cambian.

## Criterio de éxito
P1, igual que nasdaq-minuto/preregistro.md. En 2016-2020 y en 2021-2026: 100 operaciones o más, neto mayor que $0, profit factor de 1.15 o más, ganancia promedio mayor que pérdida promedio, bruto de al menos 2 veces el costo, caída máxima de $375 o menos. En total: 60% o más de años positivos, t diario de 2.24 o más, neto positivo con costo de 0.05% y neto positivo desde el 10 de mayo de 2024. Además, correlación diaria con V2 menor de 0.3.
P2 cumple lo mismo (menos la correlación) y solo reemplaza a V2 si en los mismos años y costos gana más neto total Y su caída máxima no es mayor. Si gana menos dinero pero con menos operaciones, se anota y V2 se queda.
Si no pasan, no se ajustan.
