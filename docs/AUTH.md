# Acceso: `/api/auth` (T51)

Las rutas van bajo `/api/auth`, **no** bajo `/api/v1`. Errores con la forma de siempre, `{codigo, mensaje, campos}`. Código: `app/api/routes/auth.py`, `app/services/auth.py`, `app/core/seguridad.py`, `app/core/limites.py`, `app/api/cookies.py`, `app/schemas/auth.py`.

| Endpoint | Cuerpo | Respuesta |
|---|---|---|
| `POST /api/auth/registro` | `{nombre, correo, contrasena, acepta_terminos}` | 201 `{expira_en, usuario}` + cookie de sesión |
| `POST /api/auth/login` | `{correo, contrasena}` | 200, igual que registro |
| `GET /api/auth/me` | — (cookie o Bearer) | 200 `{id, nombre, correo, moneda, expira_en}` |
| `POST /api/auth/logout` | — | 204 siempre: revoca el token y borra la cookie |
| `POST /api/auth/recuperar-contrasena` | `{correo}` | 200 `{mensaje}` (+ `enlace_prueba` solo en desarrollo) |
| `POST /api/auth/restablecer-contrasena` | `{token, contrasena}` | 204 |

`expira_en` son segundos: en login y registro, la vida del token (`JWT_HORAS * 3600`); en `/me`, lo que le queda.

## Sesión: cookie HttpOnly

El token **ya no viaja en el cuerpo**: lo pone el servidor en una cookie que el JavaScript no puede leer, así un script inyectado (XSS) no puede robar la sesión.

| Atributo | Valor | Por qué |
|---|---|---|
| Nombre | `__Host-ikamoney_sesion` en producción · `ikamoney_sesion` en desarrollo | El prefijo `__Host-` obliga al navegador a exigir `Secure`, `Path=/` y ningún `Domain`: ni un subdominio ni http pueden plantarla |
| `HttpOnly` | sí | El JS no la lee |
| `Secure` | solo en producción | En desarrollo se va por http |
| `SameSite` | `Strict` | No se manda en peticiones que vienen de otro sitio (CSRF) |
| `Max-Age` / `Expires` | ninguno | Cookie de sesión del navegador. La vigencia real (24 h) la marca el `exp` del JWT |

**Requisito: mismo origen.** La cookie solo funciona si el navegador llama a `/api` en el origen de la app. En producción lo hace el *rewrite* de `ikamoney-frontend/vercel.json` (`/api/*` → la API en Azure) y en desarrollo el proxy de Vite. Con el frontend y la API en sitios distintos la cookie sería "de terceros" y Safari la bloquea; por eso el CORS **no** habilita credenciales.

`usuario_actual` acepta primero un `Authorization: Bearer` explícito (scripts, `seed_demo.py`, pruebas) y si no hay, la cookie. El navegador de la app nunca manda el Bearer.

**Transición.** `TOKEN_EN_RESPUESTA=true` devuelve además `access_token` y `token_type` en el cuerpo, para un frontend viejo o un cliente sin cookies. Por defecto es `false`; con `true` el token vuelve a estar al alcance del JavaScript.

## Revocación de sesiones (H-08)

Los JWT siguen sin estado; dos tablas pequeñas guardan solo lo que se cierra (`app/models/sesion.py`):

- `token_revocado(jti, usuario_id, expira_en)`: `logout` guarda el `jti` del token hasta que vence y borra de paso los ya vencidos.
- `sesion_corte(usuario_id, version)`: restablecer la contraseña sube la versión y los tokens con una `sv` menor dejan de servir. Cierra **todas** las sesiones abiertas.

`usuario_actual` hace dos consultas por llave primaria más (`token_revocado` y `sesion_corte`) además de la del usuario. Cambiar el correo o la contraseña desde dentro de la app aún no existe; cuando exista debe subir la misma versión.

El JWT lleva `sub`, `iat`, `exp`, `jti` y `sv`, y `jwt.decode` exige `exp`, `iat` y `sub`: un token sin `exp` ya no vale para siempre. **Los tokens emitidos antes de este cambio no traen `iat` y dejan de servir: cada usuario inicia sesión una vez.**

## Defensa contra CSRF

1. `SameSite=Strict` en la cookie.
2. Un middleware (`verificar_origen`, `app/main.py`) responde **403 `ORIGEN_NO_PERMITIDO`** a todo `POST`, `PUT`, `PATCH` o `DELETE` con `Origin` que no esté en `CORS_ORIGINS` (ni sea `FRONTEND_URL`). Sin `Origin` (el cron, curl, las pruebas) pasa.

Si se agrega un dominio al frontend (por ejemplo uno propio), va en `CORS_ORIGINS`.

## Límite de intentos (H-02)

En memoria del proceso (`app/core/limites.py`, ventana deslizante). Un reinicio de la API solo libera bloqueos. Con más de un proceso habría que moverlo a una tabla o a Redis.

| Endpoint | Clave | Límite | Al alcanzarlo |
|---|---|---|---|
| `login` | correo escrito (exista o no) | 5 fallos / 15 min | **429** `DEMASIADOS_INTENTOS` con `Retry-After`. Se revisa **antes** de verificar: el sexto intento no prueba la contraseña, ni siquiera la correcta. Un login correcto lo reinicia |
| `login` | IP | 100 fallos / 15 min | 429 |
| `recuperar-contrasena` | correo | 3 / hora | **200 igual**, pero no sale el correo (un 429 revelaría que el correo existe). Las solicitudes bloqueadas no cuentan |
| `recuperar-contrasena` | IP | 30 / hora | 429 |
| `restablecer-contrasena` | IP | 30 / 15 min | 429 |
| `registro` | IP | 20 / hora | 429 |
| `DELETE /v1/cuenta` | usuario | 5 fallos / 15 min | 429 |

Restablecer la contraseña limpia el bloqueo del login de esa cuenta. Los bloqueos **no** afectan a la recuperación: quien está bloqueado puede recuperar su cuenta.

**Limitación conocida: la IP.** Con el proxy de Vercel, la API ve la IP del servidor de Vercel y no la del usuario (Caddy no puede confiar en su `X-Forwarded-For` sin una lista de IP de Vercel). Por eso los topes por IP son holgados: son un freno general y **la defensa real es la del correo**. Un atacante que pase de 100 fallos por IP bloquearía el login para todos durante 15 minutos; si eso ocurre, hay que ajustar los topes o pasar la IP real. `uvicorn` corre con `--proxy-headers` en producción para leer lo que ponga Caddy.

Además, un `BoundedSemaphore(4)` limita los hashes Argon2 simultáneos (cada uno reserva 64 MiB) y, tras un login correcto, un hash hecho con parámetros más débiles se vuelve a calcular con los vigentes.

## Reglas

- `nombre` de 2 a 100 caracteres. `contrasena` de 8 a 64, con una letra y un número (igual que `utils/validation.ts`). La contraseña no se recorta. `correo` de hasta 255 caracteres.
- `correo` se guarda en minúsculas y es único.
- Sin `acepta_terminos: true` no se crea la cuenta (RNF-20).
- Contraseña con Argon2id (`hash_contrasena`). El registro confirma con `db.commit()`, no con `confirmar()`, para no guardar un score de un usuario sin datos.

## Códigos de error

| Estado | Código | Cuándo |
|---|---|---|
| 401 | `NO_AUTENTICADO` / `TOKEN_INVALIDO` | Sin sesión, o token vencido, inválido, revocado o de recuperación |
| 401 | `CREDENCIALES_INVALIDAS` | Login fallido; **mismo cuerpo** exista o no el correo (REQ-CU-04) |
| 403 | `ORIGEN_NO_PERMITIDO` | Escritura con un `Origin` que no es del frontend |
| 409 | `CORREO_YA_REGISTRADO` | Registro con un correo existente (también con otras mayúsculas) |
| 422 | `TERMINOS_NO_ACEPTADOS` | `acepta_terminos` falso |
| 422 | `DATOS_INVALIDOS` | Nombre, correo o contraseña fuera de las reglas |
| 400 | `ENLACE_INVALIDO` | Token de recuperación inválido, vencido, ya usado o de sesión |
| 429 | `DEMASIADOS_INTENTOS` | Ver la tabla de límites; trae `Retry-After` en segundos |

## Recuperar contraseña (RF-04)

`recuperar-contrasena` responde siempre el mismo mensaje y manda el correo **después de responder** (tarea en segundo plano), así tarda igual exista o no la cuenta. El correo sale por `app/services/notificaciones/` (Brevo, el mismo cliente de las alertas): hacen falta `CORREO_API_KEY` y `CORREO_REMITENTE` (ver [NOTIFICACIONES.md](NOTIFICACIONES.md)). **Sin ellos la API arranca, avisa en el log y nadie recibe el enlace.** El texto no lleva datos financieros ni el token en el asunto.

El enlace es `{FRONTEND_URL}/restablecer-contrasena#token=…`. El token va en el **fragmento**: no llega a ningún servidor, así que no queda en registros de acceso ni sale en el encabezado `Referer`. El frontend lo lee y lo quita de la barra de direcciones.

El token es un JWT de `RECUPERACION_MINUTOS` (30) con `uso: "recuperacion"` y una `huella` del hash de contraseña vigente. Al cambiar la contraseña la huella deja de coincidir, así que el enlace sirve una sola vez sin tabla. `usuario_actual` rechaza cualquier token con `uso`. Al restablecer también se manda un aviso "tu contraseña cambió" y se cierran las demás sesiones.

Con `RECUPERACION_ENLACE_PRUEBA=true` (solo con `ENTORNO=desarrollo`) la respuesta agrega `enlace_prueba`. La API **no arranca** con eso activo en producción.

## Entorno y arranque

- `ENTORNO` = `desarrollo` o `produccion`; si falta, vale `produccion`. En producción las cookies son `Secure` con prefijo `__Host-` y no se publican `/docs`, `/redoc` ni `/openapi.json` (H-03). El Compose de desarrollo lo fija en `desarrollo`; el de producción, en `produccion`. Sin Docker: `ENTORNO=desarrollo`.
- `JWT_SECRET` es **obligatoria**: la API no arranca si falta, es la de fábrica o tiene menos de 32 caracteres (H-01). Genérala con `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Usa una distinta en desarrollo y en producción.
- Las respuestas de `/api` llevan `Cache-Control: no-store`.

## Limitaciones conocidas

- La revocación es por token (`logout`) o por usuario al restablecer la contraseña. Un token robado sigue sirviendo hasta que su dueño cierre sesión o restablezca la contraseña, o hasta que venza (24 h).
- El límite de intentos vive en un proceso: no se comparte si se escala la API a varios.
- El 409 del registro revela si un correo ya tiene cuenta (costo aceptado por la usabilidad; lo frena el límite por IP).
