# Control experimental de chat de Twitch

El adaptador de prueba usa la suscripción oficial de lectura `channel.chat.message` mediante EventSub. El operador necesita un identificador de canal autorizado, un cliente OAuth registrado y un token de usuario con `user:read:chat`. Configura `TWITCH_CLIENT_ID` y `TWITCH_ACCESS_TOKEN` en el entorno local.

```sh
python -m pip install '.[chat]'
python -m codehunter.twitch_chat --broadcaster-id 123456 --authorized
```

El comando entrega JSON por la salida estándar, valida el token al iniciar y cada hora, y termina cuando la plataforma revoca el permiso. Los mensajes conservan la marca RFC3339 de EventSub y el ID del mensaje. La marca pertenece al evento de transporte. La relación con la captura del vídeo requiere calibración. El adaptador conserva una ventana local y acotada de IDs para deduplicar notificaciones. Una desconexión que exige suscribirse de nuevo produce un evento local de hueco. Twitch carece de reproducción de esos mensajes perdidos. [API de chat](https://dev.twitch.tv/docs/eventsub/reference/chat/) · [Protocolo de reconexión](https://dev.twitch.tv/docs/eventsub/handling-websocket-events/) · [Validación de OAuth](https://dev.twitch.tv/docs/authentication/validate-tokens/)

La prueba actual simula una sesión, mensajes durante la reconexión, duplicados y revocación. Sigue pendiente un canal autorizado con OAuth real y contrastar el reloj de chat con el origen HLS. El adaptador aún queda fuera de Workspace y de los registros persistentes.
