"""Eventos de dominio: la API los publica en una cola de RabbitMQ y un worker los guarda en MongoDB.

Flujo:  API (este módulo) --publica--> RabbitMQ (cola `ikamoney.eventos`) --consume--> worker_eventos.py
        --> MongoDB (colección `eventos`)  <--lee-- GET /api/v1/actividad (pantalla "Actividad" de la app)

Diseño:
* Nunca frena ni rompe una petición: la publicación va en un hilo aparte y cualquier error se registra
  en el log y se ignora. Sin RABBITMQ_URL todo esto es un no-op (pruebas, desarrollo sin cola).
* El evento no lleva montos ni datos sensibles: solo tipo, usuario, recurso y fecha. Los montos van
  cifrados en MySQL (T53b) y no deben copiarse a otra base.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

import jwt

from app.core.config import settings

log = logging.getLogger("ikamoney.eventos")

_ejecutor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="eventos")
_candado = threading.Lock()
_conexion = None
_canal = None

# Ruta de /api/v1 (método + patrón) -> tipo de evento. Lo que no está aquí se publica como "<recurso>.<accion>".
_ACCIONES = {"POST": "creado", "PUT": "editado", "PATCH": "editado", "DELETE": "eliminado"}
_ESPECIALES = [
    (re.compile(r"^/api/v1/(tarjetas|deudas)/\d+/pagos$"), "pago.registrado"),
    (re.compile(r"^/api/v1/movimientos/[^/]+/ocurrencias(/.*)?$"), "movimiento.ocurrencia"),
    (re.compile(r"^/api/v1/estados-cuenta/extraer$"), "estado_cuenta.leido"),
    (re.compile(r"^/api/v1/estados-cuenta/confirmar$"), "estado_cuenta.confirmado"),
    (re.compile(r"^/api/v1/simulador/calcular$"), "simulacion.calculada"),
    (re.compile(r"^/api/v1/alertas/\d+$"), "alerta.leida"),
]
_SINGULAR = {"tarjetas": "tarjeta", "deudas": "deuda", "msi": "msi", "movimientos": "movimiento",
             "cuentas": "cuenta", "categorias": "categoria", "alertas": "alerta", "cuenta": "usuario",
             "notificaciones": "notificaciones"}


def activo() -> bool:
    return bool(settings.rabbitmq_url)


def tipo_de_ruta(metodo: str, ruta: str) -> str:
    for patron, tipo in _ESPECIALES:
        if patron.match(ruta):
            return tipo
    partes = ruta.removeprefix("/api/v1/").split("/")
    recurso = _SINGULAR.get(partes[0], partes[0])
    if len(partes) >= 3 and partes[2] == "movimientos":
        recurso = "movimiento_cuenta"
    return f"{recurso}.{_ACCIONES.get(metodo, metodo.lower())}"


def _usuario_del_token(authorization: str | None, cookie: str | None) -> int | None:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif cookie:
        token = cookie
    if not token:
        return None
    try:
        # Ya lo validó la ruta (respondió 2xx); aquí solo se lee el usuario.
        return int(jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])["sub"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        return None


def construir(tipo: str, usuario_id: int | None, datos: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"tipo": tipo, "usuario_id": usuario_id, "datos": datos or {},
            "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def _canal_abierto():
    """Conexión perezosa y reutilizada a RabbitMQ. Se reabre si se cayó."""
    global _conexion, _canal
    import pika   # solo se importa si hay cola configurada

    if _conexion is None or _conexion.is_closed or _canal is None or _canal.is_closed:
        parametros = pika.URLParameters(settings.rabbitmq_url)
        parametros.socket_timeout = 5
        parametros.blocked_connection_timeout = 5
        _conexion = pika.BlockingConnection(parametros)
        _canal = _conexion.channel()
        _canal.queue_declare(queue=settings.rabbitmq_cola, durable=True)
    return _canal


def _enviar(evento: dict[str, Any]) -> None:
    import pika

    cuerpo = json.dumps(evento, ensure_ascii=False).encode()
    with _candado:   # pika no es seguro entre hilos: una publicación a la vez
        for intento in range(2):
            try:
                _canal_abierto().basic_publish(
                    exchange="", routing_key=settings.rabbitmq_cola, body=cuerpo,
                    properties=pika.BasicProperties(content_type="application/json", delivery_mode=2))
                return
            except Exception as e:   # noqa: BLE001 - una cola caída nunca debe tumbar la API
                global _conexion, _canal
                _conexion = _canal = None
                if intento == 1:
                    log.warning("No se pudo publicar el evento %s: %s", evento.get("tipo"), e)


def publicar(tipo: str, usuario_id: int | None, datos: dict[str, Any] | None = None) -> None:
    """Publica un evento en segundo plano. No-op sin RABBITMQ_URL."""
    if not activo():
        return
    _ejecutor.submit(_enviar, construir(tipo, usuario_id, datos))


def publicar_peticion(metodo: str, ruta: str, authorization: str | None, cookie: str | None) -> None:
    """Lo llama el middleware de main.py tras cada escritura exitosa de /api/v1."""
    if not activo():
        return
    partes = ruta.removeprefix("/api/v1/").split("/")
    datos: dict[str, Any] = {"metodo": metodo, "ruta": ruta}
    if len(partes) >= 2 and partes[1]:
        datos["recurso_id"] = partes[1]
    publicar(tipo_de_ruta(metodo, ruta), _usuario_del_token(authorization, cookie), datos)
