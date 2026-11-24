"""Genera el par de llaves VAPID para las notificaciones push (T50):

    python -m app.generar_vapid

Imprime tres líneas listas para pegar. La PRIVADA va solo en el .env del servidor (VAPID_PRIVADA) y no se
sube a ningún repositorio; la PÚBLICA va en el .env del servidor (VAPID_PUBLICA) y en el del frontend
(VITE_VAPID_PUBLIC_KEY, y hay que volver a compilar). No cambies el par una vez que haya suscripciones:
los dispositivos ya registrados dejarían de recibir avisos y tendrían que volver a activarlos.
"""
import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def _b64url(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode()


def generar() -> tuple[str, str]:
    """(privada, pública) en base64url sin relleno: 32 bytes y el punto sin comprimir de 65 bytes."""
    llave = ec.generate_private_key(ec.SECP256R1())
    privada = llave.private_numbers().private_value.to_bytes(32, "big")
    publica = llave.public_key().public_bytes(serialization.Encoding.X962,
                                              serialization.PublicFormat.UncompressedPoint)
    return _b64url(privada), _b64url(publica)


if __name__ == "__main__":
    privada, publica = generar()
    print(f"VAPID_PRIVADA={privada}")
    print(f"VAPID_PUBLICA={publica}")
    print("VAPID_CONTACTO=mailto:avisos@tu-dominio.com   # cámbialo por un correo real del equipo")
