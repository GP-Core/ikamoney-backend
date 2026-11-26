"""Comportamiento de pago real, a partir de los pagos registrados (T25-v2, docs/SCORE.md).

Para cada tarjeta se mira su último ciclo cerrado: del corte a la fecha límite de pago. Si falta
información de alguna tarjeta con deuda, no se mide: el score usa su supuesto.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EstadoCuenta, Movimiento, Tarjeta, Usuario
from app.services import fechas, formulas

CERO = Decimal("0")
# De la peor a la mejor: con varias tarjetas cuenta la peor
ORDEN = ("con_atraso", "solo_minimo", "mas_del_minimo", "pago_total")


@dataclass(frozen=True)
class Comportamiento:
    categoria: Optional[str] = None       # None = no se pudo medir
    tarjeta: Optional[str] = None         # la que define la categoría
    tardias: tuple[str, ...] = ()         # tarjetas sin cubrir a tiempo

    @property
    def supuesto(self) -> bool:
        return self.categoria is None


def clasificar(a_tiempo: Decimal, despues: Decimal, a_pagar: Decimal, minimo: Decimal,
               vencido: bool, atraso_cuenta: bool) -> tuple[Optional[str], bool]:
    """(categoría, fue tarde) de una tarjeta. Función pura.

    `a_tiempo` y `despues` son lo pagado hasta la fecha límite y pasada ella; `vencido`, si la fecha
    límite ya pasó. `atraso_cuenta` decide si lo tardío cuenta como atraso (con su tope) o solo
    como "solo mínimo". Categoría None: todavía no se sabe."""
    if a_pagar <= 0:
        return "pago_total", False
    if a_tiempo >= a_pagar:
        return "pago_total", False
    if a_tiempo > minimo:
        return "mas_del_minimo", False
    if a_tiempo >= minimo and a_tiempo > 0:
        return "solo_minimo", False
    if a_tiempo + despues <= 0 or (not vencido and despues <= 0):
        return None, False                 # sin pagos, o todavía hay tiempo de completar el mínimo
    return ("con_atraso" if atraso_cuenta else "solo_minimo"), True


def _corte_y_limite(t: Tarjeta, estado: Optional[EstadoCuenta], hoy: date) -> tuple[date, date, bool]:
    """Último ciclo cerrado y si el estado de cuenta es de ese ciclo."""
    corte = fechas.ajustar_dia(hoy.year, hoy.month, t.dia_corte)
    if corte > hoy:
        anterior = hoy.replace(day=1) - timedelta(days=1)
        corte = fechas.ajustar_dia(anterior.year, anterior.month, t.dia_corte)
    if estado is not None and estado.fecha_corte >= corte - timedelta(days=5):
        return estado.fecha_corte, estado.fecha_limite_pago, True
    return corte, fechas.proxima_fecha(t.dia_pago, corte + timedelta(days=1)), False


def del_usuario(db: Session, usuario: Usuario, hoy: date, atraso_cuenta: bool) -> Comportamiento:
    tarjetas = db.scalars(select(Tarjeta).where(
        Tarjeta.usuario_id == usuario.id, Tarjeta.activa.is_(True)).order_by(Tarjeta.id)).all()
    if not tarjetas:
        return Comportamiento()

    resultados: list[tuple[str, str]] = []        # (categoría, tarjeta) de las que tenían deuda
    tardias: list[str] = []
    sin_medir = False
    for t in tarjetas:
        estado = db.scalar(select(EstadoCuenta).where(
            EstadoCuenta.tarjeta_id == t.id, EstadoCuenta.fecha_corte <= hoy)
            .order_by(EstadoCuenta.fecha_corte.desc()).limit(1))
        corte, limite_pago, con_estado = _corte_y_limite(t, estado, hoy)
        movimientos = db.scalars(select(Movimiento).where(
            Movimiento.cuenta_id == t.id, Movimiento.afecta_saldo.is_(True),
            Movimiento.fecha > corte, Movimiento.fecha <= hoy)).all()

        pagos = [m for m in movimientos if m.tipo == "pago"]
        # Lo que se debía al corte: se deshace lo que movió el saldo desde entonces
        aplicado = sum((m.monto if m.aplicado is None else m.aplicado for m in pagos), CERO)
        cargos = sum((m.monto for m in movimientos if m.tipo in ("cargo", "interes", "comision")), CERO)
        al_corte = max(t.saldo_actual + aplicado - cargos, CERO)

        a_pagar, minimo = al_corte, None
        if con_estado:
            if estado.pago_no_intereses is not None:
                a_pagar = estado.pago_no_intereses
            minimo = estado.pago_minimo
        if minimo is None:
            tasa = CERO if t.tasa_anual is None else Decimal(t.tasa_anual) / 100
            minimo = formulas.pago_minimo(al_corte, formulas.interes_mes(al_corte, tasa), t.limite_credito)
            minimo = fechas.a_centavos(min(minimo, a_pagar))

        a_tiempo = sum((m.monto for m in pagos if m.fecha <= limite_pago), CERO)
        despues = sum((m.monto for m in pagos if m.fecha > limite_pago), CERO)
        categoria, tarde = clasificar(a_tiempo, despues, a_pagar, minimo, hoy > limite_pago, atraso_cuenta)
        if tarde:
            tardias.append(t.nombre)
        if a_pagar <= 0:
            continue
        if categoria is None:
            sin_medir = True
        else:
            resultados.append((categoria, t.nombre))

    if sin_medir:
        return Comportamiento(tardias=tuple(tardias))
    if not resultados:                            # ninguna tarjeta tenía deuda al corte
        return Comportamiento(categoria="pago_total")
    categoria, nombre = min(resultados, key=lambda r: ORDEN.index(r[0]))
    return Comportamiento(categoria=categoria, tarjeta=nombre, tardias=tuple(tardias))
