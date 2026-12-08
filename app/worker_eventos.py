"""Worker de eventos: consume la cola de RabbitMQ y guarda cada evento en MongoDB.

Uso:  python -m app.worker_eventos      (en producción corre como servicio `worker` del Compose)

* Confirma (ack) el mensaje solo después de guardarlo: si Mongo falla, el mensaje vuelve a la cola.
* Un mensaje que no es JSON válido se descarta (no se reintenta para siempre).
* Además de guardar, el worker reacciona a algunos eventos: es el lugar para efectos "pesados" que
  no deben frenar la API (p. ej. avisar al usuario cuando registra un pago).
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone

from app.core import mongo
from app.core.config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("ikamoney.worker")

# Texto que ve el usuario en la pantalla "Actividad" de la app.
DESCRIPCIONES = {
    "cuenta.registrada": "Creaste tu cuenta",
    "sesion.iniciada": "Iniciaste sesión",
    "tarjeta.creado": "Registraste una tarjeta",
    "tarjeta.editado": "Editaste una tarjeta",
    "tarjeta.eliminado": "Eliminaste una tarjeta",
    "deuda.creado": "Registraste una deuda",
    "deuda.editado": "Editaste una deuda",
    "deuda.eliminado": "Eliminaste una deuda",
    "pago.registrado": "Registraste un pago",
    "msi.creado": "Registraste una compra a MSI",
    "msi.editado": "Editaste una compra a MSI",
    "msi.eliminado": "Eliminaste una compra a MSI",
    "movimiento.creado": "Registraste un ingreso o gasto",
    "movimiento.editado": "Editaste un ingreso o gasto",
    "movimiento.eliminado": "Eliminaste un ingreso o gasto",
    "movimiento.ocurrencia": "Marcaste un pago recurrente",
    "cuenta.creado": "Agregaste una cuenta",
    "cuenta.editado": "Editaste una cuenta",
    "cuenta.eliminado": "Eliminaste una cuenta",
    "movimiento_cuenta.creado": "Registraste un movimiento en una cuenta",
    "categoria.creado": "Creaste una categoría",
    "estado_cuenta.leido": "Leíste un estado de cuenta con IA",
    "estado_cuenta.confirmado": "Confirmaste un estado de cuenta",
    "simulacion.calculada": "Simulaste una compra",
    "alerta.leida": "Revisaste un aviso",
    "alerta.editado": "Cambiaste la configuración de avisos",
}


def documento(evento: dict) -> dict:
    """Convierte el mensaje de la cola en el documento de Mongo."""
    tipo = str(evento.get("tipo", "desconocido"))
    try:
        fecha = datetime.fromisoformat(str(evento.get("fecha")))
    except ValueError:
        fecha = datetime.now(timezone.utc)
    return {
        "tipo": tipo,
        "descripcion": DESCRIPCIONES.get(tipo, tipo.replace("_", " ").replace(".", ": ")),
        "usuario_id": evento.get("usuario_id"),
        "datos": evento.get("datos") or {},
        "fecha": fecha.isoformat(timespec="seconds"),
        "creado_en": datetime.now(timezone.utc),   # para el índice TTL
    }


def procesar(cuerpo: bytes) -> dict | None:
    try:
        evento = json.loads(cuerpo)
    except (json.JSONDecodeError, UnicodeDecodeError):
        log.warning("Mensaje descartado: no es JSON")
        return None
    if not isinstance(evento, dict):
        return None
    return documento(evento)


def main() -> None:
    import pika

    if not settings.rabbitmq_url or not settings.mongo_url:
        raise SystemExit("Faltan RABBITMQ_URL y MONGO_URL en el .env")
    mongo.crear_indices()
    coleccion = mongo.coleccion_eventos()

    def al_recibir(canal, metodo, _props, cuerpo):
        doc = procesar(cuerpo)
        if doc is None:
            canal.basic_ack(metodo.delivery_tag)
            return
        try:
            coleccion.insert_one(doc)
        except Exception as e:   # noqa: BLE001
            log.error("Mongo falló, el evento vuelve a la cola: %s", e)
            canal.basic_nack(metodo.delivery_tag, requeue=True)
            time.sleep(2)
            return
        canal.basic_ack(metodo.delivery_tag)
        log.info("Evento guardado: %s (usuario %s)", doc["tipo"], doc["usuario_id"])

    while True:   # reconecta si RabbitMQ se reinicia
        try:
            conexion = pika.BlockingConnection(pika.URLParameters(settings.rabbitmq_url))
            canal = conexion.channel()
            canal.queue_declare(queue=settings.rabbitmq_cola, durable=True)
            canal.basic_qos(prefetch_count=20)
            canal.basic_consume(queue=settings.rabbitmq_cola, on_message_callback=al_recibir)
            log.info("Escuchando la cola %s", settings.rabbitmq_cola)
            canal.start_consuming()
        except KeyboardInterrupt:
            break
        except Exception as e:   # noqa: BLE001
            log.error("Conexión con RabbitMQ perdida (%s); reintento en 5 s", e)
            time.sleep(5)


if __name__ == "__main__":
    main()
