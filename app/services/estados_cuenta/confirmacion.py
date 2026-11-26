"""Guardado de un estado de cuenta revisado por el usuario (T32, RF-28 a RF-31, N1).

Todo en una sola transacción: la tarjeta (nueva o actualizada), el estado de cuenta, las compras a MSI y
los movimientos. Si algo falla antes del único `confirmar()` final no queda nada guardado, y la clave de
confirmación hace que reenviar la misma revisión no duplique nada.

Los movimientos guardados aún no cambian saldos ni alimentan la proyección o el score: el saldo lo da la
tarjeta, igual que en `services/movimientos_cuenta.py`.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errores import ApiError, campo_error
from app.models import EstadoCuenta, Movimiento, PlanMsi, Tarjeta, Usuario
from app.schemas.estado_cuenta import ConfirmarEntrada, ConfirmarOut, MovimientoConfirmar
from app.schemas.tarjeta import TarjetaCrear, TarjetaEditar
from app.services import fechas, formulas, msi, saldos, tarjetas
from app.services.comunes import confirmar


def _invalido(error: ValidationError, prefijo: str) -> ApiError:
    campos = [campo_error(".".join([prefijo, *[str(p) for p in e["loc"]]]), e["msg"]) for e in error.errors()]
    return ApiError(422, "DATOS_INVALIDOS", "Hay datos inválidos.", campos)


def _ahora_mx() -> datetime:
    return datetime.now(ZoneInfo(settings.zona_horaria)).replace(tzinfo=None)


# ------------------------------------------------------------------ tarjeta
def _tarjeta(db: Session, usuario: Usuario, datos: ConfirmarEntrada) -> tuple[Tarjeta, bool]:
    t, d = datos.tarjeta, datos.destino
    if d.tipo == "existente":
        tarjeta = msi._tarjeta_para_msi(db, usuario, d.tarjeta_id)   # 404 si es ajena; 400 si está inactiva
        cambios = {"banco": t.banco or None, "limite_credito": t.limite_credito,
                   "saldo_actual": t.saldo_actual, "dia_corte": t.dia_corte,
                   "dia_pago": t.dia_limite_pago, "tasa_anual": t.tasa_anual}
        cambios = {k: v for k, v in cambios.items() if v is not None}
        if cambios:
            try:
                validados = TarjetaEditar(**cambios)
            except ValidationError as e:
                raise _invalido(e, "tarjeta")
            for campo, valor in validados.model_dump(exclude_unset=True).items():
                setattr(tarjeta, campo, valor)
        return tarjeta, False

    try:
        nueva = TarjetaCrear(nombre=d.nombre, banco=t.banco or "", limite_credito=t.limite_credito,
                             saldo_actual=t.saldo_actual if t.saldo_actual is not None else 0,
                             dia_corte=t.dia_corte, dia_pago=t.dia_limite_pago, tasa_anual=t.tasa_anual)
    except ValidationError as e:
        raise _invalido(e, "tarjeta")
    tarjeta = Tarjeta(usuario_id=usuario.id, **nueva.model_dump())
    db.add(tarjeta)
    db.flush()   # con autoflush apagado, el id hace falta para colgarle lo demás
    return tarjeta, True


# ----------------------------------------------------------------- estado
def _periodo_inicio(corte: date) -> date:
    """Un día después del corte anterior (el mismo día del mes pasado)."""
    anio, mes = (corte.year - 1, 12) if corte.month == 1 else (corte.year, corte.month - 1)
    return fechas.ajustar_dia(anio, mes, corte.day) + timedelta(days=1)


def _fecha_limite_pago(corte: date, dia_pago: int) -> date:
    """Primer día de pago que cae después del corte."""
    return fechas.proxima_fecha(dia_pago, corte + timedelta(days=1))


def _fecha_estimada_msi(corte: date, pagadas: int) -> date:
    """Compra a MSI sin fecha: el corte menos las mensualidades que ya se pagaron."""
    mes0 = corte.year * 12 + corte.month - 1 - pagadas
    return fechas.ajustar_dia(mes0 // 12, mes0 % 12 + 1, corte.day)


# --------------------------------------------------------------------- msi
def _plan(db: Session, usuario: Usuario, tarjeta: Tarjeta, corte: date, i: int, m) -> PlanMsi:
    mensualidad = msi.mensualidad_calculada(m.monto_total, m.meses)
    fecha_compra = m.fecha_compra or _fecha_estimada_msi(corte, m.mensualidades_pagadas)
    try:
        msi.validar_plan(m.monto_total, m.meses, m.mensualidades_pagadas, mensualidad, fecha_compra)
        msi._validar_cupo(db, tarjeta, formulas.pendiente_msi(mensualidad, m.meses, m.mensualidades_pagadas))
    except ApiError as e:   # el mismo error, pero diciendo en cuál de las compras fue
        campos = [campo_error(f"msi.{i}.{c['campo']}", c["mensaje"]) for c in e.campos]
        raise ApiError(e.status, e.codigo, e.mensaje, campos)
    plan = PlanMsi(usuario_id=usuario.id, tarjeta_id=tarjeta.id, descripcion=m.descripcion,
                   monto_original=m.monto_total, num_mensualidades=m.meses,
                   mensualidades_pagadas=m.mensualidades_pagadas, monto_mensualidad=mensualidad,
                   fecha_compra=fecha_compra, origen=m.origen,
                   estatus=msi.calcular_estatus(None, m.mensualidades_pagadas, m.meses))
    db.add(plan)
    db.flush()   # el siguiente plan debe ver este al calcular el crédito disponible
    return plan


# ------------------------------------------------------------- movimientos
def _movimiento(usuario: Usuario, tarjeta: Tarjeta, estado: EstadoCuenta, i: int, m: MovimientoConfirmar,
                hoy: date, ahora: datetime) -> Movimiento:
    if m.fecha > hoy:
        raise ApiError(422, "FECHA_INVALIDA", "La fecha del movimiento no puede ser futura.",
                       [campo_error(f"movimientos.{i}.fecha", "No puede ser futura.")])
    datos = dict(usuario_id=usuario.id, cuenta_id=tarjeta.id, estado_cuenta_id=estado.id, origen=m.origen,
                 fecha=m.fecha, descripcion=m.concepto, monto=m.monto, tipo="cargo",
                 estado_revision="corregido" if m.editado_por_usuario else "confirmado",
                 corregido_en=ahora if m.editado_por_usuario else None)
    if m.origen == "extraido":   # lo que leyó la IA queda guardado junto a lo que el usuario dejó
        o = m.original
        datos.update(fecha_extraida=o.fecha if o else m.fecha,
                     descripcion_extraida=o.concepto if o else m.concepto,
                     monto_extraido=o.monto if o else m.monto, tipo_extraido="cargo")
    return Movimiento(**datos)


# ------------------------------------------------- lo registrado tras el corte
def _despues_del_corte(db: Session, usuario: Usuario, tarjeta_id: int, corte: date) -> tuple[Decimal, Decimal]:
    """Cargos y pagos capturados después del corte que movieron el saldo: el PDF no los incluye."""
    cargos = pagos = saldos.CERO
    for m in db.scalars(select(Movimiento).where(
            Movimiento.cuenta_id == tarjeta_id, Movimiento.usuario_id == usuario.id,
            Movimiento.fecha > corte, Movimiento.afecta_saldo.is_(True),
            Movimiento.estado_revision != "descartado")):
        cambio = saldos.cambio_de_saldo(True, m.tipo, m.monto, m.aplicado)
        if m.tipo == "pago":
            pagos -= cambio
        else:
            cargos += cambio
    return cargos, pagos


# ------------------------------------------------------------------ entrada
def _respuesta(db: Session, estado: EstadoCuenta, datos: ConfirmarEntrada, nueva: bool) -> ConfirmarOut:
    movimientos = db.scalar(select(func.count()).select_from(Movimiento)
                            .where(Movimiento.estado_cuenta_id == estado.id)) or 0
    tarjeta = db.get(Tarjeta, estado.tarjeta_id)
    pagos = saldos.CERO
    if not nueva and datos.tarjeta.saldo_actual is not None:
        pagos = _despues_del_corte(db, db.get(Usuario, estado.usuario_id), tarjeta.id, estado.fecha_corte)[1]
    return ConfirmarOut(estado_cuenta_id=estado.id, tarjeta_id=estado.tarjeta_id, tarjeta_nueva=nueva,
                        planes_creados=len(datos.msi), movimientos_guardados=movimientos,
                        saldo_tarjeta=tarjeta.saldo_actual, pagos_despues_del_corte=pagos)


def confirmar_estado(db: Session, usuario: Usuario, datos: ConfirmarEntrada) -> tuple[ConfirmarOut, bool]:
    """Devuelve la respuesta y si se creó algo (False: la misma clave ya estaba guardada)."""
    previo = db.scalar(select(EstadoCuenta).where(
        EstadoCuenta.usuario_id == usuario.id, EstadoCuenta.clave_confirmacion == datos.clave_confirmacion))
    if previo is not None:
        return _respuesta(db, previo, datos, datos.destino.tipo == "nueva"), False

    hoy = fechas.hoy_mx()
    if datos.fecha_corte > hoy:
        raise ApiError(422, "FECHA_INVALIDA", "La fecha de corte no puede ser futura.",
                       [campo_error("fechaCorte", "No puede ser futura.")])

    tarjeta, nueva = _tarjeta(db, usuario, datos)
    if not nueva and datos.tarjeta.saldo_actual is not None:
        # El saldo del estado ya incluye lo capturado a mano hasta el corte: borrarlo o editarlo
        # después no debe volver a mover ese saldo (docs/SALDOS.md). Los pagos se quedan como están.
        db.execute(update(Movimiento).where(
            Movimiento.cuenta_id == tarjeta.id, Movimiento.usuario_id == usuario.id,
            Movimiento.tipo.in_(("cargo", "interes", "comision")), Movimiento.fecha <= datos.fecha_corte)
            .values(afecta_saldo=False))
    if not nueva and db.scalar(select(EstadoCuenta.id).where(
            EstadoCuenta.tarjeta_id == tarjeta.id, EstadoCuenta.fecha_corte == datos.fecha_corte)):
        raise ApiError(409, "ESTADO_DUPLICADO", "Esa tarjeta ya tiene un estado de cuenta con esa fecha de corte.",
                       [campo_error("fechaCorte", "Ya existe un estado de cuenta con este corte.")])

    estado = EstadoCuenta(
        usuario_id=usuario.id, tarjeta_id=tarjeta.id, periodo_inicio=_periodo_inicio(datos.fecha_corte),
        fecha_corte=datos.fecha_corte, fecha_limite_pago=_fecha_limite_pago(datos.fecha_corte, tarjeta.dia_pago),
        saldo_al_corte=tarjeta.saldo_actual, pago_minimo=datos.tarjeta.pago_minimo,
        pago_no_intereses=datos.tarjeta.pago_no_intereses, archivo_ref=None,   # el PDF nunca se guarda (RN-08)
        estatus="revisado", clave_confirmacion=datos.clave_confirmacion)
    # El estado guarda el saldo del PDF; la tarjeta, además, lo que se registró después del corte.
    if not nueva and datos.tarjeta.saldo_actual is not None:
        cargos, pagos = _despues_del_corte(db, usuario, tarjeta.id, datos.fecha_corte)
        tarjeta.saldo_actual = max(estado.saldo_al_corte + cargos - pagos, saldos.CERO)

    db.add(estado)
    try:
        db.flush()
    except IntegrityError:   # dos envíos iguales al mismo tiempo: gana el primero
        db.rollback()
        raise ApiError(409, "ESTADO_DUPLICADO", "Este estado de cuenta ya se está guardando o ya se guardó.")

    for i, m in enumerate(datos.msi):
        _plan(db, usuario, tarjeta, datos.fecha_corte, i, m)
    ahora = _ahora_mx()
    db.add_all(_movimiento(usuario, tarjeta, estado, i, m, hoy, ahora) for i, m in enumerate(datos.movimientos))

    confirmar(db, usuario)   # el único commit: todo o nada
    return _respuesta(db, estado, datos, nueva), True
