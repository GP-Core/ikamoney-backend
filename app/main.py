from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.formparsers import MultiPartParser


from app.api.routes import (actividad, alertas, auth, categorias, cuentas, deudas, cuenta, estados_cuenta, health,
                            internos, movimientos, msi, notificaciones, priorizador, proyeccion, score, simulador, tarjetas)
from app.core.config import settings
from app.core import cifrado, eventos, seguridad
from app.core.errores import registrar_manejadores

# Starlette pasa a un archivo temporal en disco las partes de más de 1 MB. El PDF de un estado de
# cuenta debe quedarse en memoria (IS-02), así que el umbral se sube por encima del máximo permitido.
cifrado.verificar_llave()   # T53b: sin llave de cifrado la API no arranca
seguridad.verificar_secreto()   # H-01: sin JWT_SECRET propio y largo la API no arranca

MultiPartParser.max_file_size = (settings.pdf_max_mb + 1) * 1024 * 1024

def _opciones_docs() -> dict:
    """H-03: /docs, /redoc y /openapi.json listan todos los endpoints y esquemas. En producción solo con
    DOCS_PUBLICOS=true (proyecto integrador: la API debe estar documentada con Swagger en la nube)."""
    if settings.es_produccion and not settings.docs_publicos:
        return {"docs_url": None, "redoc_url": None, "openapi_url": None}
    return {}


_DESCRIPCION = """
API REST de **IKAMONEY**: tarjetas, deudas, MSI, ingresos y gastos, balance y proyección, score de salud
financiera, priorizador de deudas, alertas y actividad.

**Autenticación**: `POST /api/auth/login` (o `/api/auth/google`) con el encabezado `X-Cliente: movil`
devuelve `access_token`. Pulsa **Authorize** y pégalo para probar los endpoints de `/api/v1`.
"""

app = FastAPI(title="IKAMONEY API", version="1.1.0", description=_DESCRIPCION, **_opciones_docs())
registrar_manejadores(app)  # errores con formato {codigo, mensaje, campos} (T17)

_RUTA_EXTRAER = "/api/v1/estados-cuenta/extraer"
_MARGEN_MULTIPART = 64 * 1024  # encabezados y bordes del formulario, además del archivo


@app.middleware("http")
async def limitar_subida_pdf(request: Request, call_next):
    """Rechaza por Content-Length un PDF demasiado grande antes de leer el cuerpo.

    Starlette pasa a un temporal en disco lo que excede MultiPartParser.max_file_size, y la ruta
    solo se entera después. Cortar aquí evita que un PDF de más de 11 MB toque el disco (IS-02).
    """
    if request.method == "POST" and request.url.path == _RUTA_EXTRAER:
        tope = (settings.pdf_max_mb + 1) * 1024 * 1024 + _MARGEN_MULTIPART
        declarado = request.headers.get("content-length", "")
        if declarado.isdigit() and int(declarado) > tope:
            return JSONResponse(status_code=422, content={
                "codigo": "ARCHIVO_INVALIDO",
                "mensaje": f"El PDF no puede pesar más de {settings.pdf_max_mb} MB. "
                           "Puedes capturar los datos a mano.",
                "campos": [{"campo": "archivo",
                            "mensaje": f"El PDF no puede pesar más de {settings.pdf_max_mb} MB."}]})
    return await call_next(request)


_METODOS_QUE_ESCRIBEN = {"POST", "PUT", "PATCH", "DELETE"}


@app.middleware("http")
async def verificar_origen(request: Request, call_next):
    """Segunda capa contra CSRF (la primera es SameSite=Strict en la cookie de sesión).

    Un navegador siempre manda `Origin` en las escrituras. Si viene y no es del frontend, 403. Sin `Origin`
    (el cron, curl, las pruebas) pasa: no es un navegador que otro sitio pueda manipular.
    """
    if request.method in _METODOS_QUE_ESCRIBEN:
        origen = request.headers.get("origin")
        permitidos = {*settings.cors_origins_list, settings.frontend_url.rstrip("/")}
        if origen is not None and origen.rstrip("/") not in permitidos:
            return JSONResponse(status_code=403, content={
                "codigo": "ORIGEN_NO_PERMITIDO",
                "mensaje": "La petición no viene de un origen permitido.", "campos": []})
    return await call_next(request)


@app.middleware("http")
async def publicar_eventos(request: Request, call_next):
    """Cada escritura exitosa de /api/v1 se publica en la cola de eventos (RabbitMQ). El worker la guarda en
    MongoDB y la app la muestra en "Actividad". Sin RABBITMQ_URL no hace nada; nunca frena la respuesta."""
    respuesta = await call_next(request)
    if (request.method in _METODOS_QUE_ESCRIBEN and 200 <= respuesta.status_code < 300
            and request.url.path.startswith("/api/v1/")):
        eventos.publicar_peticion(request.method, request.url.path,
                                  request.headers.get("authorization"),
                                  request.cookies.get(seguridad.nombre_cookie_sesion()))
    return respuesta


@app.middleware("http")
async def sin_cache(request: Request, call_next):
    """Las respuestas de /api llevan datos financieros y sesiones: ningún proxy ni navegador las guarda.
    Va después de verificar_origen (más afuera) para que también cubra sus rechazos."""
    respuesta = await call_next(request)
    if request.url.path.startswith("/api"):
        respuesta.headers.setdefault("Cache-Control", "no-store")
    return respuesta


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Cada módulo nuevo registra su router aquí, siempre bajo /api
app.include_router(health.router, prefix="/api")
app.include_router(internos.router, prefix="/api")  # /api/internos/*: lo llama el cron con llave secreta
app.include_router(auth.router, prefix="/api")  # /api/auth/*: el frontend ya llama a estas rutas

# T17: los módulos de negocio van bajo /api/v1
app.include_router(tarjetas.router, prefix="/api/v1")
app.include_router(deudas.router, prefix="/api/v1")
app.include_router(msi.router, prefix="/api/v1")
app.include_router(categorias.router, prefix="/api/v1")
app.include_router(movimientos.router, prefix="/api/v1")
app.include_router(proyeccion.router, prefix="/api/v1")
app.include_router(estados_cuenta.router, prefix="/api/v1")
app.include_router(score.router, prefix="/api/v1")
app.include_router(cuenta.router, prefix="/api/v1")
app.include_router(cuentas.router, prefix="/api/v1")   # cuentas (débito, efectivo…) y sus movimientos
app.include_router(simulador.router, prefix="/api/v1")
app.include_router(priorizador.router, prefix="/api/v1")
app.include_router(alertas.router, prefix="/api/v1")
app.include_router(notificaciones.router, prefix="/api/v1")
app.include_router(actividad.router, prefix="/api/v1")   # bitácora de eventos (MongoDB)
