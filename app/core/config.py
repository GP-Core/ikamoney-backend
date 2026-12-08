from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# El .env vive en la raíz del repo (una carpeta arriba de backend/)
ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"

# Valor de fábrica de JWT_SECRET: es público (está en el repositorio), así que seguridad.verificar_secreto()
# impide arrancar con él (H-01).
JWT_SECRET_POR_DEFECTO = "cambia_esto_en_produccion"
JWT_SECRET_MIN_CARACTERES = 32


class Settings(BaseSettings):
    database_url: str
    # "produccion" por defecto: olvidar la variable deja la opción segura (cookies Secure, sin /docs).
    # En desarrollo el Compose de desarrollo la fija en "desarrollo"; sin Docker, exporta ENTORNO=desarrollo.
    entorno: Literal["desarrollo", "produccion"] = "produccion"
    # Texto separado por comas (no lista): así CORS_ORIGINS se escribe en el .env sin formato JSON
    cors_origins: str = "http://localhost:5173,https://ikamoney-dun.vercel.app"
    ai_api_key: str = ""

    # --- Autenticación (T17: JWT, vence en 24 h) ---
    jwt_secret: str = JWT_SECRET_POR_DEFECTO
    jwt_algorithm: str = "HS256"
    jwt_horas: int = 24
    # Transición: true devuelve además el token en el cuerpo de login y registro (un frontend viejo o un
    # cliente sin cookies). Por defecto solo viaja en la cookie HttpOnly, que el JavaScript no puede leer.
    token_en_respuesta: bool = False
    # App Android: con el encabezado X-Cliente: movil, login/registro/google devuelven el token en el cuerpo
    # (una app nativa no tiene cookies de navegador). El token viaja después en Authorization: Bearer.
    cliente_movil_header: str = "movil"

    # --- Documentación Swagger (/docs) en producción. La rúbrica pide la API documentada en la nube ---
    docs_publicos: bool = False

    # --- Inicio de sesión con Google (app Android). IDs de cliente OAuth aceptados como `aud`, por comas.
    # Es el "Web client ID" de Google Cloud Console (el mismo que usa la app como serverClientId).
    google_client_ids: str = ""
    google_tokeninfo_url: str = "https://oauth2.googleapis.com/tokeninfo"
    google_timeout_s: float = 5

    # --- Eventos: cola RabbitMQ (CloudAMQP) + bitácora en MongoDB Atlas. Vacíos = desactivado ---
    rabbitmq_url: str = ""                    # amqps://usuario:clave@host/vhost
    rabbitmq_cola: str = "ikamoney.eventos"
    mongo_url: str = ""                       # mongodb+srv://usuario:clave@cluster/...
    mongo_db: str = "ikamoney"

    # --- Recuperación de contraseña (sin correo real: ver docs/AUTH.md) ---
    recuperacion_minutos: int = 30
    recuperacion_enlace_prueba: bool = False  # True solo en desarrollo: devuelve el enlace en la respuesta
    frontend_url: str = "http://localhost:5173"

    # --- Cifrado de campos sensibles (T53b): 32 bytes en base64. Sin ella la API no arranca ---
    cifrado_llave: str = ""
    # Solo durante la rotación (python -m app.rotar_llave): la llave con la que está cifrada la base hoy
    cifrado_llave_anterior: str = ""

    # --- Tareas internas (T47/T50): llave que manda el cron en X-Llave-Interna. Vacía = ruta cerrada ---
    cron_secret: str = ""

    # --- Correo de alertas (T50): API HTTP de Brevo. Sin CORREO_API_KEY no se envía nada ---
    correo_api_key: str = ""
    correo_remitente: str = ""                 # dirección verificada en el proveedor
    correo_remitente_nombre: str = "IKAMONEY"
    correo_url: str = "https://api.brevo.com/v3/smtp/email"
    correo_timeout_s: float = 5

    # --- Push de la PWA (T50, RF-69): llaves VAPID (python -m app.generar_vapid). Sin privada o sin contacto no se envía push.
    # La pública va también en el frontend (VITE_VAPID_PUBLIC_KEY). El contacto es 'mailto:correo' o una URL https.
    vapid_publica: str = ""
    vapid_privada: str = ""
    vapid_contacto: str = ""
    push_timeout_s: float = 5

    # --- Reglas de negocio ---
    zona_horaria: str = "America/Mexico_City"
    max_mensualidades: int = 60  # tope razonable para MSI (T18 solo fija el mínimo: 2)

    # --- Estados de cuenta con IA (T31; valores probados en la PoC de T08) ---
    ia_modelo: str = "gemini-3.1-flash-lite"
    ia_limite_s: float = 30       # tope de la llamada a la IA, con reintentos incluidos (IS-04)
    ia_reintentos_json: int = 3   # reintentos si la IA no responde un JSON válido
    pdf_max_mb: int = 10
    ia_extracciones_gratis: int = 5   # lecturas con IA gratis por usuario, en total (H-04)

    model_config = SettingsConfigDict(env_file=ROOT_ENV, extra="ignore")

    @property
    def es_produccion(self) -> bool:
        return self.entorno == "produccion"

    @property
    def google_client_ids_list(self) -> list[str]:
        return [c.strip() for c in self.google_client_ids.split(",") if c.strip()]

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()