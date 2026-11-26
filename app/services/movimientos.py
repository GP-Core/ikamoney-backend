"""Ingresos y gastos (T17 §4.2). Un solo recurso, dos tablas (T18): `ingreso` y `gasto`.

El id público lleva prefijo: "ingreso-5" o "gasto-12".

Con una cuenta, lo único que ya pasó mueve su saldo, y lo recurrente lo mueve cuando se marca como
pagado (docs/SALDOS.md). Una compra con tarjeta no es gasto del mes (T18): se guarda como cargo en
la tarjeta.
"""
import re
from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.errores import ApiError, campo_error
from app.models import Categoria, Cuenta, Gasto, Ingreso, Movimiento, Usuario
from app.schemas.movimiento import (ListaMesOut, MovimientoCrear, MovimientoEditar,
                                    MovimientoEliminadoOut, MovimientoMesOut,
                                    MovimientoOut, OcurrenciaCrear, OcurrenciaOut, TotalesOut)
from app.services import categorias, cuentas, fechas, saldos
from app.services.comunes import confirmar

_ID = re.compile(r"^(ingreso|gasto)-(\d{1,19})$")
_MAX_ID = 2**63 - 1


# ----------------------------------------------------------- reglas puras
def _error(status: int, codigo: str, mensaje: str, campo: str | None = None) -> ApiError:
    return ApiError(status, codigo, mensaje, [campo_error(campo, mensaje)] if campo else [])


def validar_movimiento(tipo, clase, frecuencia, fecha, fecha_fin, categoria_id) -> None:
    """Reglas que cruzan campos (T18 §5: ingreso y gasto)."""
    if fecha_fin is not None and fecha_fin < fecha:
        raise _error(422, "FECHA_FIN_INVALIDA",
                     "La fecha fin no puede ser menor a la fecha de inicio.", "fecha_fin")
    if tipo == "ingreso":
        if clase is not None or categoria_id is not None:
            raise _error(422, "CAMPO_NO_APLICA",
                         "Un ingreso no lleva categoría ni clase (fijo/variable).",
                         "clase" if clase is not None else "categoria_id")
        return
    if categoria_id is None:
        raise _error(422, "CATEGORIA_REQUERIDA", "El gasto necesita una categoría.", "categoria_id")
    if clase is None:
        raise _error(422, "CLASE_REQUERIDA", "Indica si el gasto es 'fijo' o 'variable'.", "clase")
    if clase == "variable" and frecuencia != "unico":
        raise _error(422, "VARIABLE_DEBE_SER_UNICO",
                     "Un gasto variable debe tener frecuencia 'unico'.", "frecuencia")
    if clase == "fijo" and frecuencia == "unico":
        raise _error(422, "FIJO_NO_PUEDE_SER_UNICO",
                     "Un gasto fijo debe repetirse (semanal, quincenal, mensual o anual).", "frecuencia")


# --------------------------------------------------------------- acceso
def obtener(db: Session, usuario: Usuario, id_texto: str):
    """Devuelve (tipo, registro). Id mal formado, inexistente o ajeno => 404 (T17 §3)."""
    m = _ID.match(id_texto)
    if not m or int(m.group(2)) > _MAX_ID:
        raise ApiError(404, "MOVIMIENTO_NO_ENCONTRADO", "El movimiento no existe.")
    tipo, n = m.group(1), int(m.group(2))
    modelo = Ingreso if tipo == "ingreso" else Gasto
    obj = db.scalar(select(modelo).where(modelo.id == n, modelo.usuario_id == usuario.id))
    if obj is None:
        raise ApiError(404, "MOVIMIENTO_NO_ENCONTRADO", "El movimiento no existe.")
    return tipo, obj


# ------------------------------------------------------------- cuenta
def _cuenta_activa(db: Session, usuario: Usuario, cuenta_id: int) -> Cuenta:
    cuenta = cuentas.obtener(db, usuario, cuenta_id)     # ajena o inexistente => 404
    if not cuenta.activa:
        raise ApiError(400, "CUENTA_INACTIVA", "No se pueden registrar movimientos en una cuenta inactiva.")
    return cuenta


def _movimiento(tipo: str, obj, cuenta_id: int, fecha: date, ocurrencia: date,
                monto: Decimal) -> Movimiento:
    """El paso real por una cuenta de un gasto (cargo) o un ingreso (abono)."""
    return Movimiento(
        usuario_id=obj.usuario_id, cuenta_id=cuenta_id, origen="manual", estado_revision="confirmado",
        fecha=fecha, descripcion=obj.descripcion, monto=monto, afecta_saldo=True, ocurrencia=ocurrencia,
        tipo="cargo" if tipo == "gasto" else "abono",
        categoria_id=obj.categoria_id if tipo == "gasto" else None,
        gasto_id=obj.id if tipo == "gasto" else None,
        ingreso_id=obj.id if tipo == "ingreso" else None)


def _sincronizar(db: Session, tipo: str, obj, era_unico: bool) -> None:
    """Deja los movimientos de la cuenta de acuerdo con el registro.

    Lo único se rehace: se deshace lo anterior y, si ya pasó y tiene cuenta, se vuelve a aplicar. Las
    repeticiones pagadas de algo recurrente son historia y no se tocan."""
    if obj.frecuencia != "unico" and not era_unico:
        return
    for m in saldos.movimientos_de(db, tipo, obj.id):
        if era_unico:
            saldos.revertir(db, m)
            db.delete(m)
        else:                       # de recurrente a único: lo pagado se queda en la cuenta, sin liga
            m.gasto_id = m.ingreso_id = m.ocurrencia = None
    db.flush()
    if (obj.frecuencia == "unico" and obj.cuenta_id is not None and obj.activo
            and obj.fecha_inicio <= fechas.hoy_mx()):
        m = _movimiento(tipo, obj, obj.cuenta_id, obj.fecha_inicio, obj.fecha_inicio, obj.monto)
        db.add(m)
        saldos.aplicar(db, m)


def _cuentas_por_id(db: Session, ids: set) -> dict[int, tuple[str, str]]:
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    filas = db.execute(select(Cuenta.id, Cuenta.nombre, Cuenta.tipo).where(Cuenta.id.in_(ids))).all()
    return {i: (nombre, tipo) for i, nombre, tipo in filas}


def _out_con_cuenta(db: Session, tipo: str, obj, categoria: Optional[str]) -> MovimientoOut:
    salida = a_out(tipo, obj, categoria)
    if obj.cuenta_id is not None:
        cuenta = saldos.bloquear_cuenta(db, obj.cuenta_id)
        salida.cuenta_nombre, salida.cuenta_tipo = cuenta.nombre, cuenta.tipo
        salida.saldo_cuenta = saldos.saldo_de(cuenta)
        salida.saldo_negativo = saldos.quedo_en_negativo(cuenta)
    return salida


def _datos(tipo: str, obj, categoria: Optional[str]) -> dict:
    return dict(id=f"{tipo}-{obj.id}", tipo=tipo, concepto=obj.descripcion, monto=obj.monto,
                frecuencia=obj.frecuencia, fecha=obj.fecha_inicio, fecha_fin=obj.fecha_fin,
                activo=obj.activo, categoria_id=getattr(obj, "categoria_id", None),
                categoria=categoria, clase=obj.tipo if tipo == "gasto" else None,
                cuenta_id=obj.cuenta_id)


def a_out(tipo: str, obj, categoria: Optional[str] = None) -> MovimientoOut:
    return MovimientoOut(**_datos(tipo, obj, categoria))


def _nombres_categorias(db: Session, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    return {c.id: c.nombre for c in db.scalars(select(Categoria).where(Categoria.id.in_(ids)))}


# ------------------------------------------------------------- consulta
def _vigentes(modelo, usuario: Usuario, primero: date, ultimo: date):
    return select(modelo).where(
        modelo.usuario_id == usuario.id, modelo.activo.is_(True),
        modelo.fecha_inicio <= ultimo,
        or_(modelo.fecha_fin.is_(None), modelo.fecha_fin >= primero))


def listar_mes(db: Session, usuario: Usuario, mes: Optional[str] = None,
               tipo: Optional[str] = None, categoria_id: Optional[int] = None) -> ListaMesOut:
    """Ingresos y gastos del mes (AAAA-MM; por defecto el actual), con totales y recurrentes.
    Lo ya pagado cuenta con su monto real."""
    hoy = fechas.hoy_mx()
    anio, m = (hoy.year, hoy.month) if mes is None else (int(mes[:4]), int(mes[5:7]))
    primero, ultimo = date(anio, m, 1), date(anio, m, monthrange(anio, m)[1])

    registros = []                                      # (tipo, registro, categoría)
    if tipo in (None, "ingreso") and categoria_id is None:
        registros += [("ingreso", r, None) for r in db.scalars(_vigentes(Ingreso, usuario, primero, ultimo))]
    if tipo in (None, "gasto"):
        consulta = _vigentes(Gasto, usuario, primero, ultimo)
        if categoria_id is not None:
            consulta = consulta.where(Gasto.categoria_id == categoria_id)
        gastos = db.scalars(consulta).all()
        nombres = _nombres_categorias(db, {g.categoria_id for g in gastos})
        registros += [("gasto", g, nombres.get(g.categoria_id)) for g in gastos]

    pagadas = saldos.ocurrencias_pagadas(db, usuario, primero, ultimo)
    de_cuentas = _cuentas_por_id(db, {r.cuenta_id for _, r, _ in registros}
                                 | {p.cuenta_id for p in pagadas.values()})

    items: list[MovimientoMesOut] = []
    t_ing = t_fijo = t_var = Decimal("0.00")
    for clase_reg, r, categoria in registros:
        for f in fechas.ocurrencias_en_mes(r.frecuencia, r.fecha_inicio, r.fecha_fin, anio, m):
            pago = pagadas.get((clase_reg, r.id, f))
            datos = _datos(clase_reg, r, categoria)
            if pago is not None:
                datos.update(monto=pago.monto, cuenta_id=pago.cuenta_id)
            cuenta = de_cuentas.get(datos["cuenta_id"])
            if cuenta:
                datos.update(cuenta_nombre=cuenta[0], cuenta_tipo=cuenta[1])
            items.append(MovimientoMesOut(
                **datos, fecha_ocurrencia=f, pagado=pago is not None,
                movimiento_id=None if pago is None else pago.id,
                fecha_pago=None if pago is None else pago.fecha,
                monto_planeado=r.monto if pago is not None and pago.monto != r.monto else None))
            if clase_reg == "ingreso":
                t_ing += datos["monto"]
            elif r.tipo == "fijo":
                t_fijo += datos["monto"]
            else:
                t_var += datos["monto"]

    items.sort(key=lambda x: (x.fecha_ocurrencia, x.id))
    totales = TotalesOut(ingresos=t_ing, gastos=t_fijo + t_var, gastos_fijos=t_fijo,
                         gastos_variables=t_var, balance=t_ing - t_fijo - t_var)
    return ListaMesOut(mes=f"{anio:04d}-{m:02d}", totales=totales, movimientos=items)


# ----------------------------------------------------------- escritura
def _compra_con_tarjeta(db: Session, usuario: Usuario, datos: MovimientoCrear, cuenta: Cuenta,
                        categoria: Categoria) -> MovimientoOut:
    """T18: la compra con tarjeta no es gasto del mes; sube lo que se debe y se paga con la tarjeta."""
    if datos.frecuencia != "unico":
        raise _error(422, "TARJETA_RECURRENTE",
                     "Por ahora, las suscripciones con tarjeta se registran cuando llegan en el estado de "
                     "cuenta.", "cuenta_id")
    if datos.fecha > fechas.hoy_mx():
        raise _error(422, "FECHA_INVALIDA", "Una compra con tarjeta no puede tener fecha futura.", "fecha")
    compra = Movimiento(usuario_id=usuario.id, cuenta_id=cuenta.id, origen="manual",
                        estado_revision="confirmado", fecha=datos.fecha, descripcion=datos.concepto,
                        monto=datos.monto, tipo="cargo", categoria_id=categoria.id, afecta_saldo=True)
    db.add(compra)
    saldos.aplicar(db, compra)
    confirmar(db, usuario)
    return MovimientoOut(
        id=f"compra-{compra.id}", tipo="gasto", concepto=datos.concepto, monto=datos.monto,
        frecuencia="unico", fecha=datos.fecha, fecha_fin=None, activo=True, categoria_id=categoria.id,
        categoria=categoria.nombre, clase=datos.clase, cuenta_id=cuenta.id, cuenta_nombre=cuenta.nombre,
        cuenta_tipo=cuenta.tipo, saldo_cuenta=saldos.saldo_de(cuenta), registrado_como="compra_tarjeta")


def crear(db: Session, usuario: Usuario, datos: MovimientoCrear) -> MovimientoOut:
    validar_movimiento(datos.tipo, datos.clase, datos.frecuencia, datos.fecha,
                       datos.fecha_fin, datos.categoria_id)
    cuenta = None if datos.cuenta_id is None else _cuenta_activa(db, usuario, datos.cuenta_id)
    es_tarjeta = cuenta is not None and cuenta.tipo == "credito"
    comun = dict(usuario_id=usuario.id, cuenta_id=datos.cuenta_id, descripcion=datos.concepto,
                 monto=datos.monto, frecuencia=datos.frecuencia, fecha_inicio=datos.fecha,
                 fecha_fin=datos.fecha_fin, activo=datos.activo)
    nombre_categoria = None
    if datos.tipo == "ingreso":
        if es_tarjeta:
            raise _error(422, "INGRESO_EN_TARJETA", "Un ingreso no puede caer en una tarjeta de crédito.",
                         "cuenta_id")
        obj = Ingreso(**comun)
    else:
        categoria = categorias.obtener_visible(db, usuario, datos.categoria_id)
        nombre_categoria = categoria.nombre
        if es_tarjeta:
            return _compra_con_tarjeta(db, usuario, datos, cuenta, categoria)
        obj = Gasto(categoria_id=categoria.id, tipo=datos.clase, **comun)
    db.add(obj)
    db.flush()
    _sincronizar(db, datos.tipo, obj, era_unico=obj.frecuencia == "unico")
    confirmar(db, usuario)
    return _out_con_cuenta(db, datos.tipo, obj, nombre_categoria)


def editar(db: Session, usuario: Usuario, id_texto: str, datos: MovimientoEditar) -> MovimientoOut:
    tipo, obj = obtener(db, usuario, id_texto)
    cambios = datos.model_dump(exclude_unset=True)
    es_gasto = tipo == "gasto"
    era_unico = obj.frecuencia == "unico"

    # Estado final tras el cambio: se valida completo antes de tocar nada
    final = dict(frecuencia=obj.frecuencia, fecha=obj.fecha_inicio, fecha_fin=obj.fecha_fin,
                 categoria_id=obj.categoria_id if es_gasto else None,
                 clase=obj.tipo if es_gasto else None)
    final.update({k: v for k, v in cambios.items() if k in final})
    validar_movimiento(tipo, final["clase"], final["frecuencia"], final["fecha"],
                       final["fecha_fin"], final["categoria_id"])
    if es_gasto and "categoria_id" in cambios:
        categorias.obtener_visible(db, usuario, cambios["categoria_id"])
    if cambios.get("cuenta_id") is not None and cambios["cuenta_id"] != obj.cuenta_id:
        if _cuenta_activa(db, usuario, cambios["cuenta_id"]).tipo == "credito":
            raise _error(422, "USAR_COMPRA",
                         "Para pasarlo a una tarjeta, elimínalo y regístralo de nuevo como compra.", "cuenta_id")

    if "concepto" in cambios:
        obj.descripcion = cambios["concepto"]
    if "fecha" in cambios:
        obj.fecha_inicio = cambios["fecha"]
    for campo in ("monto", "frecuencia", "fecha_fin", "activo", "cuenta_id"):
        if campo in cambios:
            setattr(obj, campo, cambios[campo])
    if es_gasto:
        if "clase" in cambios:
            obj.tipo = cambios["clase"]
        if "categoria_id" in cambios:
            obj.categoria_id = cambios["categoria_id"]
    _sincronizar(db, tipo, obj, era_unico)
    confirmar(db, usuario)
    nombre = db.get(Categoria, obj.categoria_id).nombre if es_gasto else None
    return _out_con_cuenta(db, tipo, obj, nombre)


def eliminar(db: Session, usuario: Usuario, id_texto: str) -> MovimientoEliminadoOut:
    """Lo único se deshace en su cuenta; lo ya pagado de algo recurrente se queda como historia."""
    tipo, obj = obtener(db, usuario, id_texto)
    for m in saldos.movimientos_de(db, tipo, obj.id):
        if obj.frecuencia == "unico":
            saldos.revertir(db, m)
            db.delete(m)
        else:
            m.gasto_id = m.ingreso_id = m.ocurrencia = None
    db.flush()
    db.delete(obj)
    confirmar(db, usuario)
    return MovimientoEliminadoOut(id=id_texto)


# ------------------------------------------------- "ya lo pagué" / "ya me cayó"
def registrar_ocurrencia(db: Session, usuario: Usuario, id_texto: str,
                         datos: OcurrenciaCrear) -> OcurrenciaOut:
    """Marca como pagada una repetición, o un gasto o ingreso único que se registró con fecha futura y
    ya llegó. Mueve el saldo sin crear otro gasto, porque ya cuenta en Balance."""
    tipo, obj = obtener(db, usuario, id_texto)
    hoy = fechas.hoy_mx()
    unico = obj.frecuencia == "unico"
    if unico and obj.fecha_inicio > hoy:
        raise _error(422, "OCURRENCIA_FUTURA", "Todavía no llega su fecha.", "ocurrencia")
    del_mes = fechas.ocurrencias_en_mes(obj.frecuencia, obj.fecha_inicio, obj.fecha_fin,
                                        datos.ocurrencia.year, datos.ocurrencia.month)
    if not obj.activo or datos.ocurrencia not in del_mes:
        raise _error(422, "OCURRENCIA_INVALIDA", "Ese día no corresponde a este registro.", "ocurrencia")
    if (datos.ocurrencia.year, datos.ocurrencia.month) > (hoy.year, hoy.month):
        raise _error(422, "OCURRENCIA_FUTURA", "Todavía no se puede marcar un mes que no ha llegado.",
                     "ocurrencia")
    fecha = datos.fecha or min(datos.ocurrencia, hoy)
    if fecha > hoy:
        raise _error(422, "FECHA_INVALIDA", "La fecha de pago no puede ser futura.", "fecha")
    cuenta_id = datos.cuenta_id or obj.cuenta_id
    if cuenta_id is None:
        raise _error(422, "CUENTA_REQUERIDA", "Elige con qué cuenta fue.", "cuenta_id")
    cuenta = _cuenta_activa(db, usuario, cuenta_id)
    if cuenta.tipo == "credito":
        raise _error(422, "TARJETA_RECURRENTE", "Elige una cuenta con dinero: débito, ahorro, efectivo o "
                     "monedero.", "cuenta_id")
    columna = Movimiento.gasto_id if tipo == "gasto" else Movimiento.ingreso_id
    if db.scalar(select(Movimiento.id).where(columna == obj.id, Movimiento.ocurrencia == datos.ocurrencia)):
        raise ApiError(409, "YA_REGISTRADO", "Esa fecha ya está marcada.")

    m = _movimiento(tipo, obj, cuenta.id, fecha, datos.ocurrencia, datos.monto or obj.monto)
    db.add(m)
    saldos.aplicar(db, m)
    if unico:
        obj.cuenta_id, obj.monto = cuenta.id, m.monto     # el registro es ese único pago: queda lo real
    elif obj.cuenta_id is None:
        obj.cuenta_id = cuenta.id             # se recuerda para la próxima
    confirmar(db, usuario)
    return OcurrenciaOut(movimiento_id=m.id, ocurrencia=m.ocurrencia, fecha=m.fecha, monto=m.monto,
                         cuenta_id=cuenta.id, cuenta_nombre=cuenta.nombre, saldo_cuenta=saldos.saldo_de(cuenta),
                         saldo_negativo=saldos.quedo_en_negativo(cuenta))


def quitar_ocurrencia(db: Session, usuario: Usuario, id_texto: str, fecha: date) -> MovimientoEliminadoOut:
    tipo, obj = obtener(db, usuario, id_texto)
    columna = Movimiento.gasto_id if tipo == "gasto" else Movimiento.ingreso_id
    m = db.scalar(select(Movimiento).where(columna == obj.id, Movimiento.ocurrencia == fecha,
                                           Movimiento.usuario_id == usuario.id))
    if m is None or obj.frecuencia == "unico":
        raise ApiError(404, "MOVIMIENTO_NO_ENCONTRADO", "Esa fecha no está marcada.")
    saldos.revertir(db, m)
    db.delete(m)
    confirmar(db, usuario)
    return MovimientoEliminadoOut(id=id_texto)
