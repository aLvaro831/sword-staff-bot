# Sword × Staff: bot de Discord y web de la guild

Bot de Discord y página web para gestionar una guild del juego Sword × Staff. Los miembros consultan y actualizan sus estadísticas, se apuntan al boss y montan equipos para los torneos 4v4, desde Discord o desde el navegador.

![Pantalla de acceso de la web](capturas/login.png)

## Qué hace

- **Estadísticas**: panel en Discord con botones y formularios, ranking e historial de poder con gráfica.
- **Boss**: inscripción por horarios y recordatorio automático antes de empezar.
- **Torneos 4v4**: equipos creados por los jugadores, invitaciones y reparto automático equilibrado por poder.
- **Moderación**: cola de solicitudes, silencios temporales, bienvenida y limpieza de quien deja la guild.
- **Web**: perfil, guías con imágenes, hall of fame y zona para oficiales.

## Cómo está montado

```
Discord ⇄ bot (discord.py + API aiohttp, :8080) ⇄ web (Flask, :8000) ⇄ navegador
              ├─ datos propios en /data/*.json
              └─ estadísticas en una API externa
```

- El bot es el único que habla con Discord y el que decide los permisos. La web solo reenvía peticiones.
- El acceso a la web es con Discord (OAuth2, solo `identify`) y exige estar en el servidor.
- La clave entre la web y el bot se queda en el servidor y nunca llega al navegador.

**Tecnologías:** Python, discord.py, aiohttp, Flask, JavaScript, Chart.js y Docker.

## Configuración

Copia `.env.example` como `.env` en la raíz y `web/.env.example` como `web/.env`, y rellena los valores. El bot necesita su propia aplicación de Discord y acceso a la API de estadísticas, que es externa y no está incluida aquí.

```
docker build -t sword-bot .
docker run --env-file .env -v sword-data:/data -p 8080:8080 sword-bot

docker build -t sword-web web
docker run --env-file web/.env -p 8000:8000 sword-web
```

Si ejecutas los dos en contenedores, ponlos en la misma red de Docker y usa el nombre del contenedor del bot en `BOT_API_URL`.

## Sobre este repositorio

Es la versión pública del proyecto. El bot se despliega desde un repositorio privado. La web estuvo publicada para la guild hasta diciembre de 2026; ahora no está en línea, pero su código completo está en `web/`.
