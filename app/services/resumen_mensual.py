"""Foto mensual de las cifras del usuario (T33, tabla resumen_mensual de T18).

Usa los mismos datos que Balance (`proyeccion.preparar` y el mes 1 de la proyección), así que las cifras
coinciden con lo que ve el usuario. Se llama desde `recalcular()` (cada escritura) y desde la revisión
diaria: el mes en curso queda al día y los meses anteriores no se vuelven a tocar.
"""
from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ResumenMensual, Usuario
from app.services import fechas, formulas, proyeccion

_CIEN = Decimal("100")
_TOPE_UTILIZACION = Decimal("999.99")   # DECIMAL(5,2)


def guardar_mes(db: Session, usuario: Usuario) -> Optional[ResumenMensual]:
    """Crea o actualiza la fila del mes en curso. Sin ningún dato del usuario no guarda nada."""
    prep = proyeccion.preparar(db, usuario, formulas.HORIZONTE_MIN)
    if prep.entrada is None:
        return None
    mes1 = formulas.proyectar(prep.entrada, formulas.HORIZONTE_MIN).meses[0]
    saldo_tarjetas = sum((t.saldo_actual for t in prep.tarjetas), formulas.CERO)
    limite = sum((t.limite_credito for t in prep.tarjetas), formulas.CERO)
    utilizacion = min(saldo_tarjetas / limite * _CIEN, _TOPE_UTILIZACION) if limite > 0 else formulas.CERO
    valores = dict(
        total_ingresos=fechas.a_centavos(mes1.ingresos),
        total_gastos=fechas.a_centavos(mes1.gastos_fijos + mes1.gastos_variables),
        total_mensualidades_msi=fechas.a_centavos(mes1.mensualidades_msi),
        total_deuda=fechas.a_centavos(saldo_tarjetas + sum((d.saldo_actual for d in prep.deudas), formulas.CERO)),
        utilizacion_credito=fechas.a_centavos(utilizacion))

    periodo = date(prep.hoy.year, prep.hoy.month, 1)
    fila = db.scalar(select(ResumenMensual).where(
        ResumenMensual.usuario_id == usuario.id, ResumenMensual.periodo == periodo))
    if fila is None:
        fila = ResumenMensual(usuario_id=usuario.id, periodo=periodo, **valores)
        db.add(fila)
    else:
        for campo, valor in valores.items():
            setattr(fila, campo, valor)
    return fila
