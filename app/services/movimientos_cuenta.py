"""Movimientos de una cuenta: lo que de verdad pasó (cargos, pagos, abonos…).

No confundir con `services/movimientos.py` (ingresos y gastos *planeados o recurrentes*, T17 §4.2).
Un movimiento puede venir de un estado de cuenta (cuentas de crédito) o capturarse a mano en
cualquier cuenta, sin estado de cuenta. Los capturados a mano mueven el saldo y, donde hay dinero
(débito, ahorro, efectivo, monedero), quedan ligados a su gasto o ingreso para que cuenten en
Balance (docs/SALDOS.md).
"""
from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errores import ApiError, campo_error
from app.models import Cuenta, Deuda, Gasto, Ingreso, Movimiento, PlanMsi, Usuario
from app.schemas.base import EliminadoOut
from app.schemas.cuenta_financiera import (ListaMovimientosCuentaOut, MovimientoCuentaCrear,
                                           MovimientoCuentaEditar, MovimientoCuentaOut,
                                           TotalesMovimientosOut)
from app.services import categorias, cuentas, fechas, saldos
from app.services.comunes import confirmar

# Qué tipos admite cada clase de cuenta. En crédito el dinero que entra es un 'pago'; en las demás, un 'abono'.
TIPOS_CREDITO = frozenset({"cargo", "pago", "interes", "comision", "mensualidad_msi"})
TIPOS_OTRAS = frozenset({"cargo", "abono"})
ENTRADAS = frozenset({"abono", "pago"})
CERO = Decimal("0.00")
LARGO_REGISTRO = 120          # descripción de `gasto` e `ingreso`


# ----------------------------------------------------------- reglas puras
def tipos_permitidos(tipo_cuenta: str) -> frozenset:
    return TIPOS_CREDITO if tipo_cuenta == "credito" else TIPOS_OTRAS


def validar_tipo(tipo_cuenta: str, tipo: str) -> None:
    if tipo not in tipos_permitidos(tipo_cuenta):
        opciones = ", ".join(sorted(tipos_permitidos(tipo_cuenta)))
        raise ApiError(422, "TIPO_NO_APLICA",
                       f"Una cuenta de tipo '{tipo_cuenta}' no admite movimientos de tipo '{tipo}'. "
                       f"Opciones: {opciones}.", [campo_error("tipo", f"Opciones: {opciones}.")])


def validar_fecha(fecha: date) -> None:
    if fecha > fechas.hoy_mx():
        raise ApiError(422, "FECHA_INVALIDA", "La fecha del movimiento no puede ser futura.",
                       [campo_error("fecha", "No puede ser futura.")])


def _ahora_mx() -> datetime:
    return datetime.now(ZoneInfo(settings.zona_horaria)).replace(tzinfo=None)


# --------------------------------------------------------------- acceso
def _cuenta_activa(cuenta: Cuenta) -> Cuenta:
    if not cuenta.activa:
        raise ApiError(400, "CUENTA_INACTIVA", "No se pueden registrar movimientos en una cuenta inactiva.")
    return cuenta


def _obtener(db: Session, usuario: Usuario, cuenta: Cuenta, mov_id: int) -> Movimiento:
    m = db.scalar(select(Movimiento).where(
        Movimiento.id == mov_id, Movimiento.cuenta_id == cuenta.id, Movimiento.usuario_id == usuario.id))
    if m is None:
        raise ApiError(404, "MOVIMIENTO_NO_ENCONTRADO", "El movimiento no existe.")
    return m


def _validar_plan(db: Session, usuario: Usuario, cuenta: Cuenta, tipo: str, plan_msi_id: Optional[int]) -> None:
    """El plan MSI debe ser de esta misma tarjeta (la FK solo garantiza que sea del mismo usuario) y
    solo se liga a una mensualidad. MySQL no admite este CHECK en la base (FK con SET NULL)."""
    if plan_msi_id is None:
        return
    if tipo != "mensualidad_msi":
        raise ApiError(422, "MSI_SOLO_MENSUALIDAD", "Solo una mensualidad MSI puede ligarse a un plan.",
                       [campo_error("plan_msi_id", "Solo con tipo 'mensualidad_msi'.")])
    existe = db.scalar(select(PlanMsi.id).where(
        PlanMsi.id == plan_msi_id, PlanMsi.usuario_id == usuario.id, PlanMsi.tarjeta_id == cuenta.id))
    if existe is None:
        raise ApiError(404, "MSI_NO_ENCONTRADO", "La compra a MSI no existe en esta tarjeta.")


# --------------------------------------------------- liga con gasto e ingreso
def _validar_registro(tipo: str, descripcion: str, categoria_id: Optional[int]) -> None:
    """Lo que hace falta para que un movimiento de una cuenta con dinero cuente en Balance."""
    if len(descripcion) > LARGO_REGISTRO:
        raise ApiError(422, "DESCRIPCION_LARGA", f"Usa {LARGO_REGISTRO} caracteres o menos.",
                       [campo_error("descripcion", f"Máximo {LARGO_REGISTRO} caracteres.")])
    if tipo == "cargo" and categoria_id is None:
        raise ApiError(422, "CATEGORIA_REQUERIDA", "El gasto necesita una categoría.",
                       [campo_error("categoria_id", "Elige una categoría.")])


def _crear_registro(db: Session, m: Movimiento) -> None:
    """Crea el gasto variable (cargo) o el ingreso único (abono) y deja ligado el movimiento."""
    comun = dict(usuario_id=m.usuario_id, cuenta_id=m.cuenta_id, descripcion=m.descripcion, monto=m.monto,
                 frecuencia="unico", fecha_inicio=m.fecha, activo=True)
    if m.tipo == "cargo":
        registro = Gasto(categoria_id=m.categoria_id, tipo="variable", **comun)
    else:
        registro = Ingreso(**comun)
    db.add(registro)
    db.flush()
    m.gasto_id = registro.id if m.tipo == "cargo" else None
    m.ingreso_id = registro.id if m.tipo == "abono" else None
    m.ocurrencia = m.fecha


def a_out(m: Movimiento, cuenta: Optional[Cuenta] = None) -> MovimientoCuentaOut:
    """Con `cuenta` (al escribir) se informa cómo quedó su saldo."""
    return MovimientoCuentaOut(
        id=m.id, cuenta_id=m.cuenta_id, estado_cuenta_id=m.estado_cuenta_id, origen=m.origen,
        estado_revision=m.estado_revision, fecha=m.fecha, descripcion=m.descripcion, monto=m.monto,
        tipo=m.tipo, categoria_id=m.categoria_id, plan_msi_id=m.plan_msi_id,
        gasto_id=m.gasto_id, ingreso_id=m.ingreso_id,
        en_balance=m.gasto_id is not None or m.ingreso_id is not None,
        es_pago=m.par_id is not None or m.deuda_id is not None,
        saldo_cuenta=None if cuenta is None else saldos.saldo_de(cuenta),
        saldo_negativo=False if cuenta is None else saldos.quedo_en_negativo(cuenta))


# ------------------------------------------------------------- consulta
def listar(db: Session, usuario: Usuario, cuenta_id: int, mes: Optional[str] = None,
           estado_cuenta_id: Optional[int] = None) -> ListaMovimientosCuentaOut:
    """Movimientos del mes (AAAA-MM; por defecto el actual). Con `estado_cuenta_id` y sin `mes` se
    devuelven todas las líneas de ese estado de cuenta, sin filtrar por fecha."""
    cuenta = cuentas.obtener(db, usuario, cuenta_id)
    consulta = (select(Movimiento)
                .where(Movimiento.usuario_id == usuario.id, Movimiento.cuenta_id == cuenta.id)
                .order_by(Movimiento.fecha.desc(), Movimiento.id.desc()))
    if estado_cuenta_id is not None:
        consulta = consulta.where(Movimiento.estado_cuenta_id == estado_cuenta_id)
    mes_texto = None
    if mes is not None or estado_cuenta_id is None:
        hoy = fechas.hoy_mx()
        anio, m = (hoy.year, hoy.month) if mes is None else (int(mes[:4]), int(mes[5:7]))
        consulta = consulta.where(Movimiento.fecha >= date(anio, m, 1),
                                  Movimiento.fecha <= date(anio, m, monthrange(anio, m)[1]))
        mes_texto = f"{anio:04d}-{m:02d}"

    filas = db.scalars(consulta).all()
    entradas = salidas = CERO
    for f in filas:
        if f.estado_revision == "descartado":      # una línea errónea no suma a ningún total (T18)
            continue
        if f.tipo in ENTRADAS:
            entradas += f.monto
        else:
            salidas += f.monto
    return ListaMovimientosCuentaOut(
        cuenta_id=cuenta.id, mes=mes_texto,
        totales=TotalesMovimientosOut(entradas=entradas, salidas=salidas, neto=entradas - salidas),
        movimientos=[a_out(f) for f in filas])


# ----------------------------------------------------------- escritura
def crear(db: Session, usuario: Usuario, cuenta_id: int, datos: MovimientoCuentaCrear) -> MovimientoCuentaOut:
    cuenta = _cuenta_activa(cuentas.obtener(db, usuario, cuenta_id))
    validar_tipo(cuenta.tipo, datos.tipo)
    validar_fecha(datos.fecha)
    if datos.categoria_id is not None:
        categorias.obtener_visible(db, usuario, datos.categoria_id)
    _validar_plan(db, usuario, cuenta, datos.tipo, datos.plan_msi_id)
    hay_dinero = cuenta.tipo != "credito"
    if hay_dinero:
        _validar_registro(datos.tipo, datos.descripcion, datos.categoria_id)
    m = Movimiento(usuario_id=usuario.id, cuenta_id=cuenta.id, origen="manual",
                   estado_revision="confirmado", afecta_saldo=True, **datos.model_dump())
    if hay_dinero:
        _crear_registro(db, m)
    db.add(m)
    saldos.aplicar(db, m)
    confirmar(db, usuario)
    return a_out(m, cuenta)


def editar(db: Session, usuario: Usuario, cuenta_id: int, mov_id: int,
           datos: MovimientoCuentaEditar) -> MovimientoCuentaOut:
    cuenta = cuentas.obtener(db, usuario, cuenta_id)
    m = _obtener(db, usuario, cuenta, mov_id)
    cambios = datos.model_dump(exclude_unset=True)
    if m.par_id is not None or m.deuda_id is not None:
        raise ApiError(422, "PAGO_NO_EDITABLE", "Para cambiar un pago, elimínalo y regístralo de nuevo.")

    # Estado final tras el cambio: se valida completo antes de tocar nada
    tipo = cambios.get("tipo", m.tipo)
    plan = cambios["plan_msi_id"] if "plan_msi_id" in cambios else m.plan_msi_id
    if "tipo" in cambios:
        validar_tipo(cuenta.tipo, tipo)
    if "fecha" in cambios:
        validar_fecha(cambios["fecha"])
    if cambios.get("categoria_id") is not None:
        categorias.obtener_visible(db, usuario, cambios["categoria_id"])
    if "tipo" in cambios or "plan_msi_id" in cambios:
        _validar_plan(db, usuario, cuenta, tipo, plan)
    clase, registro = saldos.registro_ligado(db, m)
    # Una repetición pagada de algo recurrente se corrige sola: el plan no cambia
    unico = registro is not None and registro.frecuencia == "unico"
    if registro is not None and not unico and tipo != m.tipo:
        raise ApiError(422, "TIPO_NO_APLICA", "No se puede cambiar el tipo de un pago recurrente.")
    if unico:
        _validar_registro(tipo, cambios.get("descripcion", m.descripcion),
                          cambios["categoria_id"] if "categoria_id" in cambios else m.categoria_id)

    saldos.revertir(db, m)
    for campo, valor in cambios.items():
        setattr(m, campo, valor)
    if m.origen == "extraido":           # lo leído del PDF no se pierde: queda en las columnas *_extraida
        m.estado_revision, m.corregido_en = "corregido", _ahora_mx()
    if unico:
        if (m.tipo == "cargo") != (clase == "gasto"):    # de gasto pasó a ingreso, o al revés
            m.gasto_id = m.ingreso_id = None
            db.flush()
            db.delete(registro)
            _crear_registro(db, m)
        else:
            registro.descripcion, registro.monto, registro.fecha_inicio = m.descripcion, m.monto, m.fecha
            if clase == "gasto":
                registro.categoria_id = m.categoria_id
            m.ocurrencia = m.fecha
    saldos.aplicar(db, m)
    confirmar(db, usuario)
    return a_out(m, cuenta)


def eliminar(db: Session, usuario: Usuario, cuenta_id: int, mov_id: int) -> EliminadoOut:
    """Deshace todo lo que hizo el movimiento: su saldo, su gasto o ingreso único y, en un pago,
    el otro lado y lo que bajó la deuda."""
    cuenta = cuentas.obtener(db, usuario, cuenta_id)
    m = _obtener(db, usuario, cuenta, mov_id)
    juntos = [m]
    if m.par_id is not None:
        par = db.scalar(select(Movimiento).where(Movimiento.id == m.par_id,
                                                 Movimiento.usuario_id == usuario.id))
        if par is not None:
            juntos.append(par)

    registros = []
    for x in juntos:
        saldos.revertir(db, x)
        if x.deuda_id is not None and x.aplicado is not None:
            deuda = db.get(Deuda, x.deuda_id)
            deuda.saldo_actual = deuda.saldo_actual + x.aplicado
            saldos.estado_de_deuda(deuda)
        _, registro = saldos.registro_ligado(db, x)
        if registro is not None and registro.frecuencia == "unico":
            registros.append(registro)       # lo recurrente se queda: solo deja de estar pagado
        db.delete(x)
    db.flush()
    for registro in registros:
        db.delete(registro)
    confirmar(db, usuario)
    return EliminadoOut(id=mov_id)
