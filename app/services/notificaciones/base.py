"""Contrato del cliente de correo (T50): cambiar de proveedor es escribir otra clase que cumpla
`ClienteCorreo` y devolverla en `cliente_correo()`, sin tocar el envío de alertas."""
from typing import Protocol


class ErrorEnvio(Exception):
    """El proveedor no aceptó el correo, no respondió a tiempo o no está configurado.

    El mensaje describe la causa técnica (estado HTTP, tipo de error); nunca trae el contenido
    del correo ni la llave del proveedor.
    """


class ClienteCorreo(Protocol):
    def enviar(self, destinatario: str, asunto: str, texto: str, html: str) -> None:
        """Envía un correo; lanza ErrorEnvio si no salió."""
        ...


class ErrorPush(Exception):
    """El servicio de push no aceptó el mensaje, no respondió a tiempo o no está configurado.

    Igual que `ErrorEnvio`: el mensaje describe la causa técnica y nunca trae el contenido ni las llaves.
    """


class SuscripcionVencida(ErrorPush):
    """El servicio de push dice que esa suscripción ya no existe (404 o 410): hay que borrarla."""


class ClientePush(Protocol):
    def enviar(self, endpoint: str, p256dh: str, auth: str, carga: dict) -> None:
        """Envía una notificación a un dispositivo; lanza SuscripcionVencida o ErrorPush si no salió."""
        ...
