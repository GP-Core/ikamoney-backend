# Backend para la app Android (proyecto integrador)

Cambios para que la app nativa (`ikamoney-android`) use esta misma API. La PWA sigue igual.

## 1. Swagger en la nube

`DOCS_PUBLICOS=true` en el `.env` del servidor abre `/docs`, `/redoc` y `/openapi.json` también en producción (antes solo en desarrollo, H-03). Para probar endpoints protegidos: `POST /api/auth/login` con el encabezado `X-Cliente: movil` → copia `access_token` → botón **Authorize**.

## 2. Token para la app (`X-Cliente: movil`)

La PWA recibe el JWT en una cookie HttpOnly. Una app nativa no tiene cookies de navegador, así que con `X-Cliente: movil` las rutas `login`, `registro` y `google` devuelven `access_token` en el cuerpo y **no** ponen la cookie. Después la app manda `Authorization: Bearer <token>` (que `token_de_la_peticion` ya aceptaba). La app no manda `Origin`, así que `verificar_origen` la deja pasar como a cualquier cliente que no es navegador.

## 3. `POST /api/auth/google`

```json
{ "id_token": "<ID token de Google>", "acepta_terminos": true }
```

Valida el token con `https://oauth2.googleapis.com/tokeninfo` (firma y vigencia), y además `aud ∈ GOOGLE_CLIENT_IDS`, `iss` de Google y `email_verified`. Si el correo ya existe, inicia sesión en esa cuenta; si no, la crea con una contraseña aleatoria (después puede fijar una con *Olvidé mi contraseña*). Errores: 401 `GOOGLE_TOKEN_INVALIDO`, 503 `GOOGLE_NO_CONFIGURADO` / `GOOGLE_NO_DISPONIBLE`.

## 4. Eventos: RabbitMQ → worker → MongoDB

```
API ──publica──▶ RabbitMQ (cola ikamoney.eventos) ──consume──▶ worker_eventos ──▶ MongoDB (eventos)
                                                                                     ▲
                                              GET /api/v1/actividad (pantalla "Actividad") ──lee──┘
```

- El middleware `publicar_eventos` (main.py) publica cada **escritura exitosa** (POST/PUT/PATCH/DELETE 2xx) de `/api/v1`, más `sesion.iniciada` y `cuenta.registrada` desde `/auth`.
- La publicación va en un hilo aparte: nunca frena ni rompe la respuesta. Sin `RABBITMQ_URL` es un no-op (pruebas y desarrollo siguen igual).
- El evento lleva tipo, usuario, ruta e id del recurso. **Nunca montos**: esos van cifrados en MySQL (T53b).
- El worker hace `ack` solo después de guardar en Mongo; si Mongo falla, el mensaje vuelve a la cola. Índice TTL: los eventos se borran solos a los 180 días.

### Servicios gratis

| Servicio | Plan | Variable |
|---|---|---|
| CloudAMQP (RabbitMQ) | Little Lemur | `RABBITMQ_URL=amqps://usuario:clave@host/vhost` |
| MongoDB Atlas | M0 | `MONGO_URL=mongodb+srv://usuario:clave@cluster.mongodb.net/` |

En Atlas → *Network Access* agrega la IP pública de la VM.

### Levantar en el servidor

```sh
git pull
docker compose -f docker-compose-prod.yml up -d --build   # crea también el servicio "worker"
docker compose -f docker-compose-prod.yml logs -f worker  # "Escuchando la cola ikamoney.eventos"
```

## 5. Pruebas

`tests/api/test_movil.py` (25 pruebas): token en el cuerpo solo para móvil, Google (cuenta nueva, vinculación por correo, `aud`/`iss`/correo no verificado, Google caído, sin configurar), tipos de evento por ruta, que una lectura o un 422 no publiquen, que el evento no lleve montos, el worker y `/actividad` filtrando por usuario.

```sh
docker compose exec api pytest -q
```
