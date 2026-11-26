"""Cuenta demo de IKAMONEY: un usuario "completo" que ejercita todas las pantallas de la app.

    docker compose exec api python -m app.seed_demo                  # crea el demo (si ya existe, no toca nada)
    docker compose exec api python -m app.seed_demo --reiniciar      # borra SOLO al usuario demo y lo recrea
    docker compose exec api python -m app.seed_demo --token          # imprime un JWT para curl o Swagger
    docker compose exec api python -m app.seed_demo --confirmo-produccion   # obligatorio con ENTORNO=produccion

Variables de entorno:
    DEMO_CORREO       correo del demo (por defecto demo@ikamoney.dev)
    DEMO_CONTRASENA   contraseña del demo. En desarrollo vale Demo12345 si no se define. Con
                      ENTORNO=produccion es OBLIGATORIA (mínimo 12 caracteres y distinta de la de desarrollo).

Cómo funciona: no llama a la API por HTTP; usa los mismos servicios que los endpoints, con los mismos
esquemas Pydantic. Así pasa por las validaciones, el cifrado y `confirmar()` -> `recalcular()` (score,
resumen del mes y alertas) igual que un uso real, y funciona aunque `/openapi.json` no esté publicado
(producción). Todas las fechas se calculan respecto a hoy (`fechas.hoy_mx()`): el demo siempre se ve vigente
y `--reiniciar` lo refresca.

Lo único que NO sale de los servicios es el historial de meses anteriores (`score_historial` y
`resumen_mensual`): los servicios solo escriben el mes en curso, así que aquí se fechan hacia atrás con una
tendencia ascendente. Sus `componentes` son una aproximación para la gráfica, no el cálculo real de aquel mes.

El demo no manda correos ni push: su configuración de alertas se guarda con los dos canales apagados.
"""
import argparse
import os
import sys
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models  # noqa: F401  (registra los modelos en Base.metadata)
from app.core.config import settings
from app.core.seguridad import crear_token, hash_contrasena
from app.crear_tablas import CATEGORIAS_BASE
from app.models import (AlertaConfiguracion, Categoria, Gasto, Ingreso, Movimiento, ResumenMensual,
                        ScoreHistorial, SesionCorte, Usuario)
from app.schemas.auth import RegistroEntrada
from app.schemas.categoria import CategoriaCrear
from app.schemas.cuenta import CuentaEliminar
from app.schemas.cuenta_financiera import CuentaCrear
from app.schemas.deuda import DeudaCrear
from app.schemas.estado_cuenta import (ConfirmarEntrada, DestinoConfirmar, MovimientoConfirmar,
                                       MovimientoOriginal, TarjetaConfirmar)
from app.schemas.movimiento import MovimientoCrear
from app.schemas.msi import MsiCrear
from app.schemas.tarjeta import TarjetaCrear
from app.services import (categorias, comunes, cuenta, cuentas, deudas, fechas, movimientos, msi, score,
                          tarjetas)
from app.services.estados_cuenta import confirmacion
from app.services.score_formulas import nivel_de

CORREO_DEFECTO = "demo@ikamoney.dev"
CONTRASENA_DESARROLLO = "Demo12345"
CONTRASENA_PRODUCCION_MIN = 12
NOMBRE = "Usuario Demo"
_ESPACIO_CLAVES = uuid.UUID("6f1c2a3e-0d4b-4d5e-9a77-1c0de5eed001")   # claves de confirmación estables


# ------------------------------------------------------------------ utilidades de fechas
def _fecha(hoy: date, meses_atras: int, dia: int) -> date:
    """Día `dia` del mes que queda `meses_atras` meses antes del de hoy (ajustado al fin de mes)."""
    n = hoy.year * 12 + hoy.month - 1 - meses_atras
    return fechas.ajustar_dia(n // 12, n % 12 + 1, dia)


def _monto(base: int, meses_atras: int) -> Decimal:
    """Variación suave de un gasto variable según el mes, redondeada a 10 pesos."""
    factor = {0: 1.0, 1: 0.98, 2: 1.05, 3: 0.96}.get(meses_atras, 1.0)
    return Decimal(round(base * factor / 10) * 10)


def _d(valor) -> Decimal:
    return Decimal(str(valor)).quantize(Decimal("0.01"))


# ------------------------------------------------------------------ usuario
def _por_correo(db: Session, correo: str) -> Usuario | None:
    return db.scalar(select(Usuario).where(Usuario.correo == correo))


def _crear_usuario(db: Session, correo: str, contrasena: str) -> Usuario:
    usuario = Usuario(nombre=NOMBRE, correo=correo, contrasena_hash=hash_contrasena(contrasena), moneda="MXN")
    db.add(usuario)
    db.commit()
    # Canales apagados ANTES de crear datos: confirmar() avisaría por correo al dispararse una alerta.
    db.add(AlertaConfiguracion(usuario_id=usuario.id, umbral_utilizacion=50, dias_anticipacion=3,
                               canal_correo=False, canal_push=False))
    db.commit()
    return usuario


def eliminar_demo(db: Session, correo: str, contrasena: str) -> bool:
    """Borra al usuario demo con el mismo servicio que 'eliminar mi cuenta'. Como el servicio pide la
    contraseña (y quien administra pudo cambiarla), se le pone la del script justo antes de borrar."""
    usuario = _por_correo(db, correo)
    if usuario is None:
        return False
    usuario.contrasena_hash = hash_contrasena(contrasena)
    db.commit()
    cuenta.eliminar(db, usuario, CuentaEliminar(contrasena=contrasena))
    return True


# ------------------------------------------------------------------ categorías
def _categorias(db: Session, usuario: Usuario) -> dict[str, int]:
    """Las 9 base (se crean si faltan, p. ej. en una base nueva) y 2 propias del demo."""
    existentes = {c.nombre for c in db.scalars(select(Categoria).where(Categoria.usuario_id.is_(None)))}
    for nombre in CATEGORIAS_BASE:
        if nombre not in existentes:
            db.add(Categoria(usuario_id=None, nombre=nombre))
    db.commit()
    for nombre in ("Mascotas", "Suscripciones"):
        categorias.crear(db, usuario, CategoriaCrear(nombre=nombre))
    return {c.nombre: c.id for c in categorias.listar(db, usuario)}


# ------------------------------------------------------------------ ingresos y gastos
def _ingresos_y_gastos(db: Session, usuario: Usuario, hoy: date, cat: dict[str, int]) -> dict:
    def ingreso(concepto, monto, frecuencia, fecha, fin=None):
        movimientos.crear(db, usuario, MovimientoCrear(tipo="ingreso", concepto=concepto, monto=monto,
                                                       frecuencia=frecuencia, fecha=fecha, fecha_fin=fin))

    def gasto(concepto, monto, frecuencia, fecha, categoria, clase):
        movimientos.crear(db, usuario, MovimientoCrear(
            tipo="gasto", concepto=concepto, monto=monto, frecuencia=frecuencia, fecha=fecha,
            categoria_id=cat[categoria], clase=clase))

    # Ingresos: sueldo quincenal (días 15 y 30), un freelance mensual y un ingreso único del mes pasado
    ingreso("Sueldo quincenal", 22000, "quincenal", _fecha(hoy, 12, 15))
    ingreso("Proyectos freelance", 9000, "mensual", _fecha(hoy, 8, 5))
    ingreso("Venta de bicicleta usada", 2500, "unico", _fecha(hoy, 1, 14))

    # Gastos fijos: cubren mensual y semanal
    gasto("Renta", 9500, "mensual", _fecha(hoy, 12, 1), "Vivienda", "fijo")
    gasto("Luz, agua e internet", 2400, "mensual", _fecha(hoy, 12, 8), "Servicios", "fijo")
    gasto("Gimnasio", 750, "mensual", _fecha(hoy, 12, 3), "Salud", "fijo")
    gasto("Seguro de auto", 950, "mensual", _fecha(hoy, 12, 18), "Transporte", "fijo")
    gasto("Netflix y Spotify", 480, "mensual", _fecha(hoy, 12, 12), "Suscripciones", "fijo")
    gasto("Pasaje semanal", 350, "semanal", _fecha(hoy, 12, 2), "Transporte", "fijo")

    # Gastos variables (siempre 'unico'): 3 meses completos + lo que va del actual, para que el motor use
    # el promedio de los últimos 3 meses
    variables = (
        (6, "Súper", 2800, "Alimentación"), (20, "Súper", 2300, "Alimentación"),
        (12, "Gasolina", 1600, "Transporte"), (25, "Restaurantes y salidas", 1500, "Entretenimiento"),
        (9, "Veterinario y croquetas", 500, "Mascotas"),
    )
    cuantos = 0
    for atras in (3, 2, 1, 0):
        for dia, concepto, base, categoria in variables:
            fecha = _fecha(hoy, atras, dia)
            if fecha > hoy:
                continue   # lo que aún no pasa del mes en curso no se registra
            gasto(concepto, _monto(base, atras), "unico", fecha, categoria, "variable")
            cuantos += 1
    return {"ingresos": 3, "gastos_fijos": 6, "gastos_variables": cuantos}


# ------------------------------------------------------------------ deudas
def _deudas(db: Session, usuario: Usuario, hoy: date) -> int:
    datos = (
        DeudaCrear(nombre="Préstamo personal", acreedor="Santander", tipo="prestamo_personal",
                   monto_original=60000, saldo_actual=28000, tasa_anual=32, pago_mensual=1900, dia_pago=12,
                   fecha_inicio=_fecha(hoy, 14, 12)),
        DeudaCrear(nombre="Crédito automotriz", acreedor="BBVA Autofin", tipo="credito_auto",
                   monto_original=210000, saldo_actual=148500, tasa_anual=Decimal("13.9"), pago_mensual=4600,
                   dia_pago=5, fecha_inicio=_fecha(hoy, 20, 5)),
        DeudaCrear(nombre="Préstamo familiar", acreedor="Mamá", tipo="familiar_amigo",
                   monto_original=10000, saldo_actual=3000, pago_mensual=500, dia_pago=20,
                   fecha_inicio=_fecha(hoy, 6, 20)),
        DeudaCrear(nombre="Crédito de celular", acreedor="Telcel", tipo="otro",
                   monto_original=8000, saldo_actual=0, fecha_inicio=_fecha(hoy, 18, 10)),   # liquidada
    )
    for d in datos:
        deudas.crear(db, usuario, d)
    return len(datos)


# ------------------------------------------------------------------ tarjetas y MSI
def _tarjetas_y_msi(db: Session, usuario: Usuario, hoy: date, cat: dict[str, int]) -> dict:
    # Banamex: su pago cae en 2 días (AL-03) y con su MSI queda arriba del 50 % del límite (AL-02)
    pago = hoy + timedelta(days=2)
    corte_banamex = (hoy - timedelta(days=18)).day
    bbva = tarjetas.crear(db, usuario, TarjetaCrear(
        nombre="BBVA Azul", banco="BBVA", ultimos_4="4321", limite_credito=120000, saldo_actual=9000,
        dia_corte=8, dia_pago=28, tasa_anual=Decimal("52.9")))
    banamex = tarjetas.crear(db, usuario, TarjetaCrear(
        nombre="Banamex Oro", banco="Banamex", ultimos_4="8765", limite_credito=50000, saldo_actual=24000,
        dia_corte=corte_banamex, dia_pago=pago.day, tasa_anual=Decimal("58.5")))
    nu = tarjetas.crear(db, usuario, TarjetaCrear(
        nombre="Nu Crédito", banco="Nu", ultimos_4="0219", limite_credito=30000, saldo_actual=2500,
        dia_corte=20, dia_pago=10, tasa_anual=Decimal("69.0")))

    def plan(tarjeta, descripcion, total, meses, pagadas):
        # Compra hace `pagadas` meses (más un mes si ya terminó), para que el avance sea coherente
        atras = pagadas + (1 if pagadas == meses else 0)
        return msi.crear(db, usuario, MsiCrear(
            tarjeta_id=tarjeta.id, categoria_id=cat["Compras"], descripcion=descripcion, monto_original=total,
            num_mensualidades=meses, mensualidades_pagadas=pagadas, fecha_compra=_fecha(hoy, atras, 10)))

    laptop = plan(bbva, "Laptop de trabajo", 30000, 12, 7)
    tele = plan(bbva, "Pantalla 50 pulgadas", 14400, 12, 9)
    plan(banamex, "Refrigerador", 16800, 12, 10)
    plan(nu, "Curso en línea", 6000, 6, 2)
    plan(nu, "Audífonos", 3600, 6, 6)   # liquidado
    return {"tarjetas": 3, "msi": 5, "bbva": bbva, "laptop": laptop, "tele": tele}


# ------------------------------------------------------------------ cuentas y movimientos
# (día, tipo, descripción, monto, categoría); el monto va siempre positivo, el tipo da el signo
_MOVIMIENTOS_CUENTA = {
    "debito": (CuentaCrear(tipo="debito", nombre="BBVA Nómina", banco="BBVA", ultimos_4="6789",
                           saldo_disponible=14250), (
        (1, "cargo", "Renta", 9500, "Vivienda"),
        (3, "cargo", "Gimnasio", 750, "Salud"),
        (5, "abono", "Pago freelance", 9000, None),
        (8, "cargo", "CFE, agua e internet", 2400, "Servicios"),
        (15, "abono", "Nómina primera quincena", 22000, None),
        (16, "cargo", "Súper Walmart", 1720, "Alimentación"),
        (22, "cargo", "Gasolina", 900, "Transporte"),
        (28, "cargo", "Restaurante", 650, "Alimentación"),
        (30, "abono", "Nómina segunda quincena", 22000, None),
    )),
    "ahorro": (CuentaCrear(tipo="ahorro", nombre="Nu Cajita", banco="Nu", saldo_disponible=52000), (
        (16, "abono", "Ahorro programado", 3000, None),
        (28, "abono", "Rendimientos", 210, None),
    )),
    "efectivo": (CuentaCrear(tipo="efectivo", nombre="Cartera", saldo_disponible=1350), (
        (4, "cargo", "Tianguis", 480, "Alimentación"),
        (11, "cargo", "Propinas y taxis", 260, "Transporte"),
        (19, "cargo", "Mercado", 530, "Alimentación"),
        (24, "abono", "Retiro de cajero", 1500, None),
    )),
    "monedero": (CuentaCrear(tipo="monedero", nombre="Mercado Pago", saldo_disponible=780), (
        (6, "abono", "Recarga desde débito", 800, None),
        (13, "cargo", "Uber", 190, "Transporte"),
        (21, "cargo", "Café y snack", 135, "Alimentación"),
        (26, "cargo", "Cine", 260, "Entretenimiento"),
    )),
}


# Líneas de la cuenta de débito que son el pago o cobro de algo recurrente: (modelo, concepto)
_RECURRENTES = {
    "Renta": (Gasto, "Renta"),
    "Gimnasio": (Gasto, "Gimnasio"),
    "CFE, agua e internet": (Gasto, "Luz, agua e internet"),
    "Pago freelance": (Ingreso, "Proyectos freelance"),
    "Nómina primera quincena": (Ingreso, "Sueldo quincenal"),
    "Nómina segunda quincena": (Ingreso, "Sueldo quincenal"),
}


def _historia(db: Session, usuario: Usuario, cuenta_id: int, fecha: date, tipo: str, descripcion: str,
              monto, **extra) -> None:
    """Un movimiento que ya está reflejado en el saldo capturado: se guarda sin volver a moverlo."""
    datos = dict(afecta_saldo=False)
    datos.update(extra)
    db.add(Movimiento(usuario_id=usuario.id, cuenta_id=cuenta_id, origen="manual",
                      estado_revision="confirmado", fecha=fecha, descripcion=descripcion,
                      monto=_d(monto), tipo=tipo, **datos))


def _liga(db: Session, usuario: Usuario, descripcion: str, fecha: date) -> dict:
    """Si la línea es una repetición de algo recurrente, la marca como pagada."""
    if descripcion not in _RECURRENTES:
        return {}
    modelo, concepto = _RECURRENTES[descripcion]
    r = db.scalar(select(modelo).where(modelo.usuario_id == usuario.id, modelo.descripcion == concepto))
    if r is None or fecha not in fechas.ocurrencias_en_mes(r.frecuencia, r.fecha_inicio, r.fecha_fin,
                                                           fecha.year, fecha.month):
        return {}
    columna = "gasto_id" if modelo is Gasto else "ingreso_id"
    return {columna: r.id, "ocurrencia": fecha, "afecta_saldo": True}


def _cuentas(db: Session, usuario: Usuario, hoy: date, cat: dict[str, int]) -> dict:
    n_cuentas = n_movs = 0
    for entrada, lineas in _MOVIMIENTOS_CUENTA.values():
        c = cuentas.crear(db, usuario, entrada)
        n_cuentas += 1
        for atras in (2, 1, 0):
            for dia, tipo, desc, monto, categoria in lineas:
                fecha = _fecha(hoy, atras, dia)
                if fecha > hoy:
                    continue
                extra = _liga(db, usuario, desc, fecha) if entrada.tipo == "debito" else {}
                _historia(db, usuario, c.id, fecha, tipo, desc, monto,
                          categoria_id=cat[categoria] if categoria else None, **extra)
                n_movs += 1
    comunes.confirmar(db, usuario)
    return {"cuentas": n_cuentas, "movimientos_cuenta": n_movs}


# ------------------------------------------------------------------ estados de cuenta
_LINEAS_ESTADO = (   # (días antes del corte, concepto, monto)
    (2, "AMAZON MX MARKETPLACE", "1249.00"), (4, "UBER EATS CDMX", "386.50"),
    (6, "WALMART SUPERCENTER", "2184.30"), (9, "PEMEX ESTACION 4521", "950.00"),
    (11, "NETFLIX.COM", "219.00"), (13, "SPOTIFY", "129.00"), (16, "CINEPOLIS", "420.00"),
    (19, "FARMACIA DEL AHORRO", "318.75"),
)


def _ultimos_cortes(hoy: date, dia_corte: int) -> list[date]:
    """Los dos cortes más recientes que ya pasaron (el más viejo primero)."""
    reciente = _fecha(hoy, 0, dia_corte)
    if reciente > hoy:
        reciente = _fecha(hoy, 1, dia_corte)
    return [_fecha(reciente, 1, dia_corte), reciente]


def _estados_y_movimientos_tarjeta(db: Session, usuario: Usuario, hoy: date, correo: str, datos: dict) -> dict:
    bbva = datos["bbva"]
    n_estados = n_lineas = 0
    for i, corte in enumerate(_ultimos_cortes(hoy, bbva.dia_corte)):
        escala = Decimal("0.9") if i == 0 else Decimal("1")
        lineas = [MovimientoConfirmar(fecha=corte - timedelta(days=d), concepto=c, monto=_d(Decimal(m) * escala),
                                      origen="extraido") for d, c, m in _LINEAS_ESTADO]
        # Una línea que la IA leyó mal y el usuario corrigió, y una capturada a mano
        lineas.append(MovimientoConfirmar(
            fecha=corte - timedelta(days=22), concepto="Liverpool", monto=_d("1890.00"), origen="extraido",
            editado_por_usuario=True,
            original=MovimientoOriginal(fecha=corte - timedelta(days=22), concepto="LIVERPOOL POLANCO 0042",
                                        monto=_d("1980.00"))))
        lineas.append(MovimientoConfirmar(fecha=corte - timedelta(days=5), concepto="Propina restaurante",
                                          monto=_d("150.00"), origen="manual"))
        confirmacion.confirmar_estado(db, usuario, ConfirmarEntrada(
            clave_confirmacion=str(uuid.uuid5(_ESPACIO_CLAVES, f"{correo}|{bbva.id}|{corte.isoformat()}")),
            destino=DestinoConfirmar(tipo="existente", tarjeta_id=bbva.id),
            fecha_corte=corte,
            tarjeta=TarjetaConfirmar(pago_minimo=_d("1000.00" if i == 0 else "900.00"),
                                     pago_no_intereses=_d("10300.00" if i == 0 else "9000.00")),
            movimientos=lineas))
        n_estados += 1
        n_lineas += len(lineas)

    # Movimientos manuales en la tarjeta: pagos, mensualidades ligadas a su plan, intereses y comisión
    n_manuales = 0
    for atras in (1, 0):
        manuales = (
            (8, "mensualidad_msi", "Laptop de trabajo", datos["laptop"].monto_mensualidad, datos["laptop"].id),
            (8, "mensualidad_msi", "Pantalla 50 pulgadas", datos["tele"].monto_mensualidad, datos["tele"].id),
            (8, "interes", "Intereses del periodo", _d("420.35"), None),
            (25, "pago", "Pago a tarjeta", _d("6000.00"), None),
        ) + (((8, "comision", "Anualidad", _d("399.00"), None),) if atras == 1 else ())
        for dia, tipo, desc, monto, plan_id in manuales:
            fecha = _fecha(hoy, atras, dia)
            if fecha > hoy:
                continue
            _historia(db, usuario, bbva.id, fecha, tipo, desc, monto, plan_msi_id=plan_id)
            n_manuales += 1
    comunes.confirmar(db, usuario)
    return {"estados_cuenta": n_estados, "movimientos_tarjeta": n_lineas + n_manuales}


# ------------------------------------------------------------------ historial (meses anteriores)
def _historial(db: Session, usuario: Usuario, hoy: date) -> int:
    """5 meses anteriores de `score_historial` y `resumen_mensual`, con tendencia ascendente hacia el
    valor real de hoy. Se llama al final: la fila del mes en curso debe ser la más reciente."""
    actual = db.scalar(select(ScoreHistorial).where(ScoreHistorial.usuario_id == usuario.id)
                       .order_by(ScoreHistorial.calculado_en.desc(), ScoreHistorial.id.desc()).limit(1))
    resumen = db.scalar(select(ResumenMensual).where(ResumenMensual.usuario_id == usuario.id,
                                                     ResumenMensual.periodo == hoy.replace(day=1)))
    if actual is None or resumen is None:
        return 0   # sin datos suficientes no hay score que extrapolar
    puntos_menos = {5: 17, 4: 13, 3: 9, 2: 5, 1: 2}
    for atras, menos in puntos_menos.items():
        puntaje = max(0, actual.puntaje - menos)
        nivel, _ = nivel_de(puntaje)
        componentes = dict(actual.componentes, nivel=nivel, puntaje_bruto=float(puntaje), motivo_tope=None)
        db.add(ScoreHistorial(usuario_id=usuario.id, calculado_en=datetime.combine(_fecha(hoy, atras, 28),
                                                                                    datetime.min.time().replace(hour=20)),
                              puntaje=puntaje, version_modelo=actual.version_modelo, componentes=componentes))
        deuda = resumen.total_deuda * (Decimal("1") + Decimal("0.025") * atras)
        util = min(resumen.utilizacion_credito * (Decimal("1") + Decimal("0.04") * atras), Decimal("999.99"))
        db.add(ResumenMensual(
            usuario_id=usuario.id, periodo=_fecha(hoy, atras, 1).replace(day=1),
            total_ingresos=resumen.total_ingresos,
            total_gastos=fechas.a_centavos(resumen.total_gastos * (Decimal("1") + Decimal("0.01") * atras)),
            total_mensualidades_msi=resumen.total_mensualidades_msi,
            total_deuda=fechas.a_centavos(deuda), utilizacion_credito=fechas.a_centavos(util)))
    db.commit()
    return len(puntos_menos)


# ------------------------------------------------------------------ orquestación
def sembrar(db: Session, correo: str, contrasena: str) -> dict:
    """Crea el usuario demo completo. Falla si el correo ya existe (el llamador decide qué hacer)."""
    hoy = fechas.hoy_mx()
    usuario = _crear_usuario(db, correo, contrasena)
    cat = _categorias(db, usuario)
    resumen: dict = {"usuario_id": usuario.id, "correo": correo}
    resumen.update(_ingresos_y_gastos(db, usuario, hoy, cat))
    resumen["deudas"] = _deudas(db, usuario, hoy)
    t = _tarjetas_y_msi(db, usuario, hoy, cat)
    resumen.update(tarjetas=t["tarjetas"], msi=t["msi"])
    resumen.update(_cuentas(db, usuario, hoy, cat))
    e = _estados_y_movimientos_tarjeta(db, usuario, hoy, correo, t)
    resumen.update(e)
    resumen["meses_historial"] = _historial(db, usuario, hoy)
    return resumen


# ------------------------------------------------------------------ línea de comandos
def _credenciales(produccion: bool, confirmo: bool) -> tuple[str, str]:
    correo = os.environ.get("DEMO_CORREO", CORREO_DEFECTO).strip().lower()
    contrasena = os.environ.get("DEMO_CONTRASENA")
    if produccion:
        if not confirmo:
            raise SystemExit("ENTORNO=produccion: agrega --confirmo-produccion para crear o tocar el demo.")
        if (not contrasena or len(contrasena) < CONTRASENA_PRODUCCION_MIN
                or contrasena == CONTRASENA_DESARROLLO):
            raise SystemExit(f"ENTORNO=produccion: define DEMO_CONTRASENA con al menos "
                             f"{CONTRASENA_PRODUCCION_MIN} caracteres y distinta de la de desarrollo.")
    elif contrasena is None:
        contrasena = CONTRASENA_DESARROLLO
    try:
        RegistroEntrada(nombre=NOMBRE, correo=correo, contrasena=contrasena, acepta_terminos=True)
    except ValidationError as e:
        raise SystemExit("Correo o contraseña del demo no válidos: " +
                         "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()))
    return correo, contrasena


def _token(db: Session, usuario: Usuario) -> str:
    corte = db.get(SesionCorte, usuario.id)
    return crear_token(usuario.id, version=corte.version if corte is not None else 0)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.seed_demo", description="Crea la cuenta demo de IKAMONEY.")
    ap.add_argument("--reiniciar", action="store_true", help="borra al usuario demo (solo a él) y lo recrea")
    ap.add_argument("--token", action="store_true", help="imprime un JWT del demo (24 h) para curl o Swagger")
    ap.add_argument("--confirmo-produccion", action="store_true", help="obligatorio con ENTORNO=produccion")
    args = ap.parse_args(argv)

    correo, contrasena = _credenciales(settings.es_produccion, args.confirmo_produccion)

    from app.core.database import SessionLocal
    with SessionLocal() as db:
        existente = _por_correo(db, correo)
        if existente is not None and not args.reiniciar:
            print(f"El usuario demo {correo} ya existe (id {existente.id}); no se tocó nada. "
                  "Usa --reiniciar para recrearlo con datos frescos.")
            if args.token:
                print("\nTOKEN (24 h):\n" + _token(db, existente))
            return 0
        if existente is not None:
            eliminar_demo(db, correo, contrasena)
            print(f"Usuario demo {correo} anterior eliminado.")
        resumen = sembrar(db, correo, contrasena)

        print(f"\nCuenta demo lista: {correo} (id {resumen.pop('usuario_id')})")
        resumen.pop("correo")
        for clave, valor in resumen.items():
            print(f"  {clave.replace('_', ' '):<22} {valor}")
        usuario = _por_correo(db, correo)
        if args.token:
            print("\nTOKEN (24 h):\n" + _token(db, usuario))
        if not settings.es_produccion and "DEMO_CONTRASENA" not in os.environ:
            print(f"\nEntra desde el login con {correo} / {CONTRASENA_DESARROLLO} (VITE_AUTH_MOCK=false).")
        else:
            print("\nEntra desde el login con ese correo y la contraseña de DEMO_CONTRASENA.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
