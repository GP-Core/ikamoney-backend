from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (CHAR, TIMESTAMP, Boolean, CheckConstraint, Date, Enum, ForeignKey,
                        ForeignKeyConstraint, Numeric, String, UniqueConstraint, case, text)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.cifrado import dinero_cifrado
from app.models.comunes import Id, Marcas, SmallUns, Tasa, TinyUns, fk

TIPOS_CUENTA = ("credito", "debito", "ahorro", "efectivo", "monedero", "otro")
TIPOS_MOVIMIENTO = ("cargo", "pago", "interes", "comision", "mensualidad_msi", "abono")


class Cuenta(Base, Marcas):
    """Dónde vive el dinero del usuario: tarjeta de crédito, débito, ahorro, efectivo, monedero…

    Toda tabla que cuelga de una cuenta lleva también `usuario_id` y lo amarra con una FK
    compuesta a (id, usuario_id): la base de datos, y no solo la app, impide que una fila
    apunte a la cuenta de otro usuario.

    Las cuentas de crédito tienen además una fila en `tarjeta` con el mismo id (herencia por
    tablas unidas): `Tarjeta` sigue siendo el modelo de las tarjetas para todo el código.
    """
    __tablename__ = "cuenta"
    __table_args__ = (UniqueConstraint("id", "usuario_id", name="uq_cuenta_id_usuario"),)
    id: Mapped[int] = mapped_column(Id, primary_key=True, autoincrement=True)
    usuario_id: Mapped[int] = fk("usuario.id")
    tipo: Mapped[str] = mapped_column(Enum(*TIPOS_CUENTA, name="cuenta_tipo"), nullable=False)
    nombre: Mapped[str] = mapped_column(String(60), nullable=False)
    banco: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    ultimos_4: Mapped[Optional[str]] = mapped_column(CHAR(4), nullable=True)
    # Solo para las cuentas que no son de crédito (el saldo de las tarjetas vive en `tarjeta`)
    saldo_disponible: Mapped[Optional[Decimal]] = mapped_column(
        dinero_cifrado("cuenta", "saldo_disponible"), nullable=True)
    activa: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # El discriminador es una expresión: `tipo` guarda los seis valores, pero solo 'credito' tiene
    # una subclase. `tipo` se escribe a mano (Tarjeta.__init__ lo hace en las tarjetas).
    __mapper_args__ = {
        "polymorphic_on": case((tipo.column == "credito", "credito"), else_="otra"),
        "polymorphic_identity": "otra",
    }


class Tarjeta(Cuenta):
    __tablename__ = "tarjeta"
    # Sin CHECK sobre limite_credito ni saldo_actual: van cifrados y se validan en los esquemas (T53b)
    __table_args__ = (
        CheckConstraint("dia_corte BETWEEN 1 AND 31", name="ck_tarjeta_dia_corte"),
        CheckConstraint("dia_pago BETWEEN 1 AND 31", name="ck_tarjeta_dia_pago"),
        CheckConstraint("tasa_anual IS NULL OR (tasa_anual >= 0 AND tasa_anual <= 999.99)",
                        name="ck_tarjeta_tasa"),
    )
    __mapper_args__ = {"polymorphic_identity": "credito"}
    id: Mapped[int] = mapped_column(Id, ForeignKey("cuenta.id", ondelete="CASCADE"), primary_key=True)
    limite_credito: Mapped[Decimal] = mapped_column(dinero_cifrado("tarjeta", "limite_credito"), nullable=False)
    saldo_actual: Mapped[Decimal] = mapped_column(dinero_cifrado("tarjeta", "saldo_actual"), nullable=False, default=Decimal("0.00"))
    dia_corte: Mapped[int] = mapped_column(TinyUns, nullable=False)
    dia_pago: Mapped[int] = mapped_column(TinyUns, nullable=False)
    tasa_anual: Mapped[Optional[Decimal]] = mapped_column(Tasa, nullable=True)

    def __init__(self, **datos):
        datos.setdefault("tipo", "credito")
        super().__init__(**datos)


class EstadoCuenta(Base, Marcas):
    __tablename__ = "estado_cuenta"
    __table_args__ = (
        UniqueConstraint("tarjeta_id", "fecha_corte", name="uq_estado_tarjeta_corte"),
        UniqueConstraint("id", "tarjeta_id", name="uq_estado_id_tarjeta"),
        # Idempotencia de POST /estados-cuenta/confirmar: la misma clave no guarda dos veces (NULL se repite)
        UniqueConstraint("usuario_id", "clave_confirmacion", name="uq_estado_usuario_clave"),
        ForeignKeyConstraint(["tarjeta_id", "usuario_id"], ["cuenta.id", "cuenta.usuario_id"],
                             ondelete="CASCADE", name="fk_estado_tarjeta_usuario"),
        CheckConstraint("fecha_corte >= periodo_inicio", name="ck_estado_periodo"),
        CheckConstraint("fecha_limite_pago > fecha_corte", name="ck_estado_limite"),
    )
    id: Mapped[int] = mapped_column(Id, primary_key=True, autoincrement=True)
    usuario_id: Mapped[int] = mapped_column(Id, nullable=False)
    tarjeta_id: Mapped[int] = fk("tarjeta.id")
    periodo_inicio: Mapped[date] = mapped_column(Date, nullable=False)
    fecha_corte: Mapped[date] = mapped_column(Date, nullable=False)
    fecha_limite_pago: Mapped[date] = mapped_column(Date, nullable=False)
    saldo_al_corte: Mapped[Decimal] = mapped_column(dinero_cifrado("estado_cuenta", "saldo_al_corte"), nullable=False)
    pago_minimo: Mapped[Optional[Decimal]] = mapped_column(dinero_cifrado("estado_cuenta", "pago_minimo"), nullable=True)
    pago_no_intereses: Mapped[Optional[Decimal]] = mapped_column(dinero_cifrado("estado_cuenta", "pago_no_intereses"), nullable=True)
    archivo_ref: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    clave_confirmacion: Mapped[Optional[str]] = mapped_column(CHAR(36), nullable=True)
    estatus: Mapped[str] = mapped_column(
        Enum("procesando", "extraido", "revisado", "error", name="estado_estatus"),
        nullable=False, default="procesando")


class PlanMsi(Base, Marcas):
    __tablename__ = "plan_msi"
    __table_args__ = (
        ForeignKeyConstraint(["tarjeta_id", "usuario_id"], ["cuenta.id", "cuenta.usuario_id"],
                             ondelete="CASCADE", name="fk_msi_tarjeta_usuario"),
        CheckConstraint("num_mensualidades >= 2", name="ck_msi_num"),
        CheckConstraint("mensualidades_pagadas >= 0 AND mensualidades_pagadas <= num_mensualidades",
                        name="ck_msi_pagadas"),
    )
    id: Mapped[int] = mapped_column(Id, primary_key=True, autoincrement=True)
    usuario_id: Mapped[int] = mapped_column(Id, nullable=False)
    tarjeta_id: Mapped[int] = fk("tarjeta.id")
    categoria_id: Mapped[Optional[int]] = fk("categoria.id", "SET NULL", nullable=True)
    descripcion: Mapped[str] = mapped_column(String(120), nullable=False)
    monto_original: Mapped[Decimal] = mapped_column(dinero_cifrado("plan_msi", "monto_original"), nullable=False)
    num_mensualidades: Mapped[int] = mapped_column(SmallUns, nullable=False)
    mensualidades_pagadas: Mapped[int] = mapped_column(SmallUns, nullable=False, default=0)
    monto_mensualidad: Mapped[Decimal] = mapped_column(dinero_cifrado("plan_msi", "monto_mensualidad"), nullable=False)
    fecha_compra: Mapped[date] = mapped_column(Date, nullable=False)
    estatus: Mapped[str] = mapped_column(
        Enum("activo", "liquidado", "cancelado", name="msi_estatus"),
        nullable=False, default="activo")
    origen: Mapped[str] = mapped_column(
        Enum("extraido", "manual", name="msi_origen"), nullable=False)


class Movimiento(Base, Marcas):
    """Una operación en una cuenta (cargo, pago, abono…). Puede venir de un estado de cuenta
    (`estado_cuenta_id`, solo cuentas de crédito) o capturarse a mano, sin estado de cuenta."""
    __tablename__ = "movimiento"
    __table_args__ = (
        ForeignKeyConstraint(["cuenta_id", "usuario_id"], ["cuenta.id", "cuenta.usuario_id"],
                             ondelete="CASCADE", name="fk_mov_cuenta_usuario"),
        # Con estado_cuenta_id NULL la FK no se evalúa; con valor, el estado debe ser de esa cuenta
        ForeignKeyConstraint(["estado_cuenta_id", "cuenta_id"], ["estado_cuenta.id", "estado_cuenta.tarjeta_id"],
                             ondelete="CASCADE", name="fk_mov_estado_cuenta"),
        CheckConstraint("origen <> 'extraido' OR estado_cuenta_id IS NOT NULL", name="ck_mov_extraido_con_estado"),
        # Una repetición de un gasto o ingreso se marca como pagada una sola vez
        UniqueConstraint("gasto_id", "ocurrencia", name="uq_mov_gasto_ocurrencia"),
        UniqueConstraint("ingreso_id", "ocurrencia", name="uq_mov_ingreso_ocurrencia"),
        # `plan_msi_id` solo con tipo 'mensualidad_msi' NO es un CHECK: MySQL no admite un CHECK sobre
        # una columna con FK ON DELETE SET NULL (error 3823). Lo valida services/movimientos_cuenta.py.
    )
    id: Mapped[int] = mapped_column(Id, primary_key=True, autoincrement=True)
    usuario_id: Mapped[int] = mapped_column(Id, nullable=False)
    cuenta_id: Mapped[int] = mapped_column(Id, nullable=False)
    estado_cuenta_id: Mapped[Optional[int]] = mapped_column(Id, nullable=True)
    origen: Mapped[str] = mapped_column(Enum("extraido", "manual", name="mov_origen"), nullable=False)
    estado_revision: Mapped[str] = mapped_column(
        Enum("pendiente", "confirmado", "corregido", "descartado", name="mov_revision"),
        nullable=False, default="pendiente")
    fecha: Mapped[date] = mapped_column(Date, nullable=False)
    descripcion: Mapped[str] = mapped_column(String(255), nullable=False)
    monto: Mapped[Decimal] = mapped_column(dinero_cifrado("movimiento", "monto"), nullable=False)
    tipo: Mapped[str] = mapped_column(Enum(*TIPOS_MOVIMIENTO, name="mov_tipo"), nullable=False)
    categoria_id: Mapped[Optional[int]] = fk("categoria.id", "SET NULL", nullable=True)
    plan_msi_id: Mapped[Optional[int]] = fk("plan_msi.id", "SET NULL", nullable=True)
    fecha_extraida: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    descripcion_extraida: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    monto_extraido: Mapped[Optional[Decimal]] = mapped_column(dinero_cifrado("movimiento", "monto_extraido"), nullable=True)
    tipo_extraido: Mapped[Optional[str]] = mapped_column(
        Enum("cargo", "pago", "interes", "comision", "mensualidad_msi", name="mov_tipo_ext"),
        nullable=True)
    confianza: Mapped[Optional[Decimal]] = mapped_column(Numeric(3, 2), nullable=True)
    corregido_en: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP, nullable=True)
    # --- Efecto real (services/saldos.py) ---
    # False en lo anterior a esta función y en las líneas de un estado de cuenta: no mueven saldos
    afecta_saldo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("0"))
    gasto_id: Mapped[Optional[int]] = fk("gasto.id", "SET NULL", nullable=True)
    ingreso_id: Mapped[Optional[int]] = fk("ingreso.id", "SET NULL", nullable=True)
    ocurrencia: Mapped[Optional[date]] = mapped_column(Date, nullable=True)   # fecha que cubre del gasto o ingreso
    deuda_id: Mapped[Optional[int]] = fk("deuda.id", "SET NULL", nullable=True)
    par_id: Mapped[Optional[int]] = fk("movimiento.id", "SET NULL", nullable=True)   # el otro lado de un pago
    # En un pago: cuánto bajó la deuda (el resto fueron intereses o mensualidades MSI)
    aplicado: Mapped[Optional[Decimal]] = mapped_column(dinero_cifrado("movimiento", "aplicado"), nullable=True)


class Deuda(Base, Marcas):
    __tablename__ = "deuda"
    # Sin CHECK sobre monto_original ni saldo_actual: van cifrados y se validan en los esquemas (T53b)
    id: Mapped[int] = mapped_column(Id, primary_key=True, autoincrement=True)
    usuario_id: Mapped[int] = fk("usuario.id")
    nombre: Mapped[str] = mapped_column(String(100), nullable=False)
    acreedor: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    tipo: Mapped[str] = mapped_column(
        Enum("prestamo_personal", "credito_auto", "credito_hipotecario", "familiar_amigo",
             "otro", name="deuda_tipo"), nullable=False)
    monto_original: Mapped[Decimal] = mapped_column(dinero_cifrado("deuda", "monto_original"), nullable=False)
    saldo_actual: Mapped[Decimal] = mapped_column(dinero_cifrado("deuda", "saldo_actual"), nullable=False)
    tasa_anual: Mapped[Optional[Decimal]] = mapped_column(Tasa, nullable=True)
    pago_mensual: Mapped[Optional[Decimal]] = mapped_column(dinero_cifrado("deuda", "pago_mensual"), nullable=True)
    dia_pago: Mapped[Optional[int]] = mapped_column(TinyUns, nullable=True)
    fecha_inicio: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    estatus: Mapped[str] = mapped_column(
        Enum("activa", "liquidada", name="deuda_estatus"), nullable=False, default="activa")
