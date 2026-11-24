# Notificaciones fuera de la app · T50

Cómo salen las alertas (T47) al correo del usuario, y cómo se dispara la revisión diaria. Contrato de las alertas: [ALERTAS.md](ALERTAS.md).

## Estado (22-nov-2026): código listo para producción, **nada probado con un proveedor real**

| Pieza | Estado | Qué falta |
|---|---|---|
| Correo de alertas | Hecho y probado con un proveedor simulado. El formato de la llamada se contrastó con la documentación de Brevo el 22-nov (URL, `api-key`, `sender`/`to`/`subject`/`htmlContent`/`textContent`, éxito = 201) | La prueba real: llave de Brevo y remitente verificado (ver abajo) |
| Cron diario | Workflow en `.github/workflows/revision-diaria.yml`; el `.gitignore` ya no ignora `.github/` | Cargar los dos secretos y llevar el archivo a `main` |
| Push (VAPID, suscripciones, service worker) | Hecho y probado con un cliente simulado (`tests/api/test_push.py`) | Generar las llaves VAPID, crear la tabla y probar en un Android y un iPhone reales |

## Reglas que cumple

- **Sin saldos (IC-07).** El asunto es fijo ("IKAMONEY: tienes un aviso nuevo") y el cuerpo usa el texto de la alerta, que nombra la tarjeta, el mes o la fecha, pero nunca montos. Una prueba arma un perfil con cifras reconocibles y comprueba que ninguna aparece en asunto, texto ni HTML.
- **Se respeta la configuración.** Con `canales.correo` en falso no sale nada. Al volver a prenderlo no se manda nada al instante: lo pendiente (de las últimas 48 h) sale en la siguiente revisión diaria.
- **Un aviso por alerta.** `alerta.notificada_en` marca lo enviado. Las alertas reactivadas dentro del enfriamiento (24 h) no se avisan otra vez.
- **Un solo correo por revisión**, con todas las alertas nuevas.
- **Un fallo de correo nunca rompe nada.** Si el proveedor no responde, la escritura del usuario termina bien, la alerta queda sin avisar y la revisión diaria lo reintenta durante 48 h.
- **Sin llave del proveedor no se envía nada**, y la app funciona igual.

## Cuándo se envía

1. Justo después de una escritura que **genera** alertas nuevas (`comunes.confirmar`, ya con el commit hecho). La llamada al proveedor tiene tope de 5 s (`CORREO_TIMEOUT_S`).
2. En la revisión diaria, para los pendientes y los que fallaron.

## Poner a funcionar el correo

1. Crear una cuenta en [Brevo](https://www.brevo.com) y, en *Senders*, verificar la dirección que será el remitente. Un remitente de Gmail suele caer en spam; si hay un dominio propio, conviene verificarlo con SPF y DKIM.
2. Crear una llave de API (*SMTP & API > API Keys*).
3. En el `.env` del servidor:

```
CORREO_API_KEY=xkeysib-...
CORREO_REMITENTE=avisos@tu-dominio.com
CORREO_REMITENTE_NOMBRE=IKAMONEY
```

4. Probar: bajar el umbral a 10 con `PUT /api/v1/alertas/configuracion`, tener una tarjeta con saldo, y revisar la bandeja del correo de la cuenta.

> El formato de la llamada (`POST https://api.brevo.com/v3/smtp/email`, encabezado `api-key`, cuerpo `sender` / `to` / `subject` / `htmlContent` / `textContent`, éxito con 201) se contrastó con la documentación de Brevo el 22-nov-2026 y coincide. Lo que sigue sin verse es qué responde Brevo con un remitente sin verificar: la documentación no lo dice, así que en la primera prueba real hay que revisar la bandeja y el panel de Brevo. Si Brevo no sirve, otro proveedor es una clase nueva en `app/services/notificaciones/` que cumpla `ClienteCorreo`.

## El cron

Una llamada diaria a `POST /api/internos/revision-diaria` con la llave secreta. La ruta revisa a todos los usuarios, guarda el score del mes, crea y resuelve alertas (por ejemplo AL-03, que aparece con solo pasar los días) y envía los correos pendientes.

**Formato de la llamada** (lo que hay que acordar entre backend y cron):

```
POST {API_URL}/api/internos/revision-diaria
X-Llave-Interna: {CRON_SECRET}
```

Sin cuerpo. Responde 200 con `{usuarios_revisados, alertas_nuevas, alertas_resueltas, avisos_enviados, errores}`; 401 si la llave no coincide; 503 si el servidor no tiene `CRON_SECRET` (la ruta queda cerrada).

**Para dejarlo corriendo:**

1. Generar una llave larga: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
2. Ponerla como `CRON_SECRET` en el `.env` del servidor y reiniciar la API.
3. En GitHub, *Settings > Secrets and variables > Actions*: `CRON_SECRET` (la misma) y `API_URL` (sin barra final).
4. **Llevar `.github/workflows/revision-diaria.yml` a `main`**: GitHub solo ejecuta los `schedule` de la rama por defecto.
5. Probarlo: pestaña *Actions > Revisión diaria de alertas > Run workflow*. Debe terminar en verde y mostrar el conteo.

**Alternativa sin GitHub Actions** (si el repositorio no tiene actividad 60 días GitHub apaga los programados): una línea de `crontab` en la VM de Azure, a las 14:00 UTC (08:00 de México), con la misma llamada. Pon la llave en un archivo que solo lea el usuario que corre el cron, no en la línea:

```
0 14 * * * curl -fsS --retry 3 --max-time 120 -X POST -H "X-Llave-Interna: $(cat /etc/ikamoney/cron_secret)" https://TU-DOMINIO/api/internos/revision-diaria >> /var/log/ikamoney-revision.log 2>&1
```

Notas: GitHub puede retrasar un cron programado varios minutos en horas de mucha carga, y desactiva los programados de un repositorio sin actividad durante 60 días. Alternativa si estorba: una línea de `crontab` en la VM de Azure con el mismo `curl`.

## Push

Notificaciones en el celular o la computadora con Web Push (VAPID). **El correo sigue siendo el canal obligatorio**; el push es adicional y solo sale si el usuario lo activó (`canales.push`) y tiene al menos un dispositivo suscrito.

### Cómo funciona

1. El usuario enciende "Notificaciones en tu dispositivo" en `/alertas/configuracion`. El navegador pide permiso, el frontend crea la suscripción con la llave pública (`VITE_VAPID_PUBLIC_KEY`) y la manda a `POST /api/v1/notificaciones/suscripcion`.
2. Cuando una alerta nueva queda sin avisar, `enviar_pendientes` manda el correo (si está activo) y un push a **cada dispositivo** del usuario. Se marca como avisada si salió por **al menos un canal**; un canal que falla no impide el otro.
3. El mensaje es **siempre el mismo texto fijo**, sin nombre de tarjeta, mes ni montos (IC-07): se lee con la pantalla bloqueada. `{"titulo": "IkaMoney", "cuerpo": "Tienes un aviso nuevo en IkaMoney.", "url": "/alertas"}` (o "Tienes N avisos nuevos…"). El service worker lo muestra y, al tocarlo, abre `/alertas`.
4. Si el servicio de push responde 404 o 410, esa suscripción ya no existe y se borra sola. Un dispositivo apagado recibe el aviso al encender si no pasó un día (`TTL` de 24 h).

### Endpoints (`/api/v1/notificaciones/suscripcion`, con token)

| Método | Cuerpo | Respuesta |
|---|---|---|
| `POST` | `PushSubscription.toJSON()`: `{ "endpoint": "https://…", "keys": { "p256dh": "…", "auth": "…" } }` | 204. Si el `endpoint` ya existía, pasa a ser de este usuario y se actualizan sus llaves |
| `DELETE` | `{ "endpoint": "https://…" }` | 204 siempre, aunque no existiera. Solo borra suscripciones propias |

- **Solo se aceptan direcciones de servicios de push de navegadores** (`fcm.googleapis.com`, `*.push.services.mozilla.com`, `*.notify.windows.com`, `web.push.apple.com` y `*.push.apple.com`), en https y puerto 443. Sin esa lista, un usuario podría hacer que el servidor mande peticiones a cualquier dirección (SSRF). Si un navegador nuevo usa otro servicio, se agrega en `HOSTS_PUSH` de `app/schemas/notificaciones.py`.
- Máximo 10 dispositivos por usuario: al registrar el 11.º se descartan los más viejos.
- La tabla `push_suscripcion` se borra con la cuenta (RNF-22). En una base existente: `docker compose exec api python -m app.crear_tablas`.

### Dejarlo funcionando en producción

1. **Generar las llaves** (una sola vez): `docker compose exec api python -m app.generar_vapid`. Imprime `VAPID_PRIVADA`, `VAPID_PUBLICA` y `VAPID_CONTACTO`.
2. En el `.env` del servidor: las tres. `VAPID_CONTACTO` es un `mailto:` real del equipo (los servicios de push lo usan para avisar de abusos). Sin `VAPID_PRIVADA` y `VAPID_CONTACTO` no se envía push y la app funciona igual.
3. En el frontend (Vercel): `VITE_VAPID_PUBLIC_KEY` con la **pública** y volver a desplegar (se incrusta al compilar). Sin ella, la opción aparece como "Disponible próximamente".
4. `pywebpush` ya está en `requirements.txt`: reconstruir la imagen (`docker compose -f docker-compose-prod.yml up -d --build`).
5. **No cambies el par de llaves** cuando ya haya suscripciones: los dispositivos registrados dejan de recibir avisos hasta que vuelvan a activarlos.
6. La privada va solo en el servidor. No se sube a ningún repositorio.

### Lo que falta probar (nada de esto se probó con un servicio real)

- Un push de verdad en un **Android con la app instalada** (Chrome) y en un **iPhone con la app agregada a la pantalla de inicio**: Safari solo permite push a las PWA instaladas (iOS 16.4 o posterior).
- Que el formato que acepta `pywebpush==2.0.3` con la llave generada sea el que esperan FCM y Apple. Con un cliente simulado se probó el contrato, no el viaje real.
- El `build` real del service worker (`src/sw.ts`) en `npm run preview`.
