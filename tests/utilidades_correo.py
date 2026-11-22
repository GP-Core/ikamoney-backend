"""Cliente de correo simulado para las pruebas: guarda lo enviado y puede fallar."""
from app.services.notificaciones import ErrorEnvio


class CorreoFalso:
    def __init__(self, falla: bool = False):
        self.enviados: list[tuple[str, str, str, str]] = []
        self.falla = falla

    def enviar(self, destinatario, asunto, texto, html):
        if self.falla:
            raise ErrorEnvio("el proveedor respondió 500")
        self.enviados.append((destinatario, asunto, texto, html))
