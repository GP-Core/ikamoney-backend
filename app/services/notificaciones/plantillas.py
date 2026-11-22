"""Texto del correo de alertas. IC-07: nada de saldos, límites ni montos, ni en el asunto (se ve en la
bandeja) ni en el cuerpo. Las alertas ya se guardan sin cifras; aquí solo se arma el mensaje."""
from html import escape

ASUNTO_UNO = "IKAMONEY: tienes un aviso nuevo"
ASUNTO_VARIOS = "IKAMONEY: tienes avisos nuevos"
ASUNTO_RECUPERACION = "IKAMONEY: restablece tu contraseña"
ASUNTO_CAMBIO = "IKAMONEY: tu contraseña cambió"


def armar(nombre: str, alertas: list, enlace: str) -> tuple[str, str, str]:
    """(asunto, texto, html) para una o varias alertas con `titulo`, `mensaje` y `accion`."""
    asunto = ASUNTO_UNO if len(alertas) == 1 else ASUNTO_VARIOS
    saludo = f"Hola {nombre}," if nombre else "Hola,"
    cierre = "Entra a IKAMONEY para ver el detalle:"
    pie = "Puedes cambiar o apagar estos avisos en la configuración de alertas de la app."

    texto = [saludo, ""]
    for a in alertas:
        texto += [f"- {a.titulo}", f"  {a.mensaje}", f"  {a.accion}", ""]
    texto += [cierre, enlace, "", pie]

    items = "".join(
        f"<li style=\"margin-bottom:12px\"><strong>{escape(a.titulo)}</strong><br>"
        f"{escape(a.mensaje)}<br><em>{escape(a.accion)}</em></li>" for a in alertas)
    html = (f"<p>{escape(saludo)}</p><ul style=\"padding-left:18px\">{items}</ul>"
            f"<p>{cierre} <a href=\"{escape(enlace, quote=True)}\">abrir mis alertas</a></p>"
            f"<p style=\"color:#666;font-size:13px\">{pie}</p>")
    return asunto, "\n".join(texto), html


def _html_simple(saludo: str, parrafos: list[str], etiqueta: str, enlace: str | None, pie: str) -> str:
    cuerpo = "".join(f"<p>{escape(x)}</p>" for x in parrafos)
    boton = f'<p><a href="{escape(enlace, quote=True)}">{escape(etiqueta)}</a></p>' if enlace else ""
    return f'<p>{escape(saludo)}</p>{cuerpo}{boton}<p style="color:#666;font-size:13px">{escape(pie)}</p>'


def armar_recuperacion(nombre: str, enlace: str, minutos: int) -> tuple[str, str, str]:
    """(asunto, texto, html) del correo con el enlace para crear una contraseña nueva (RF-04)."""
    saludo = f"Hola {nombre}," if nombre else "Hola,"
    parrafo = (f"Recibimos una solicitud para restablecer la contraseña de tu cuenta de IKAMONEY. "
               f"El enlace vence en {minutos} minutos y solo funciona una vez.")
    pie = "Si no fuiste tú, ignora este correo: tu contraseña no cambia mientras no uses el enlace."
    texto = "\n".join([saludo, "", parrafo, "", "Crear una contraseña nueva:", enlace, "", pie])
    html = _html_simple(saludo, [parrafo], "Crear una contraseña nueva", enlace, pie)
    return ASUNTO_RECUPERACION, texto, html


def armar_cambio_contrasena(nombre: str) -> tuple[str, str, str]:
    """(asunto, texto, html) del aviso de que la contraseña acaba de cambiar."""
    saludo = f"Hola {nombre}," if nombre else "Hola,"
    parrafo = "La contraseña de tu cuenta de IKAMONEY se acaba de cambiar y se cerraron tus sesiones abiertas."
    pie = ("Si no fuiste tú, solicita un enlace de recuperación desde la pantalla de inicio de sesión "
           "para recuperar el control de tu cuenta.")
    texto = "\n".join([saludo, "", parrafo, "", pie])
    return ASUNTO_CAMBIO, texto, _html_simple(saludo, [parrafo], "", None, pie)
