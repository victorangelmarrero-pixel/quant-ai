# Prueba hacia adelante de la zona de ruido en Nasdaq (dinero ficticio)
Escrito el 24 de diciembre de 2026, antes de ver ningún precio del periodo que se va a medir.

- **Regla:** V2 de preregistro.md, sin cambios (QQQ, stop fijo de 1%, $1,500 por operación, 1x, costo principal del prerregistro). V1 y V2 empataron exactamente en caída máxima, así que la regla escrita no decidía; se elige V2 porque Victor pide que toda versión lleve stop loss, aunque V1 ganó $55 más.
- **Periodo:** sesiones del 28 de diciembre de 2026 al 25 de junio de 2027. Las del 29 de noviembre al 24 de diciembre solo sirven para medir el ruido; sus operaciones no se calculan como resultado ni se miran.
- **Cómo:** cada semana se bajan los precios nuevos de Alpaca (SIP) y se aplica la regla. Es una simulación con precios nuevos: no envía órdenes, ni siquiera a la cuenta de práctica. No mide a qué precio se llenaría una orden real.
- **Evaluación única al final:** sigue adelante si hay 50 operaciones o más, el neto es mayor que $0, el profit factor es 1.10 o más y la ganancia promedio supera la pérdida promedio.
- **Caídas:** no hay freno de cuenta (Victor lo pidió para el dinero ficticio). Se anota la caída máxima y, si pasa de $330 (el doble de la peor del historial), se avisa. El stop de 1% por operación sigue igual. Cambio hecho el 24 de diciembre de 2026, antes de medir la primera sesión.
- No se cambia nada a mitad de camino. Seis meses no prueban la ventaja por sí solos; sirven para detectar si se dañó.
