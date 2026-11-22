"""La base de datos, y no solo la app, impide mezclar datos de usuarios distintos (auditoría D1/D2).

Cada tabla que cuelga de una cuenta lleva `usuario_id` y una FK compuesta a `cuenta (id, usuario_id)`.
Aquí se inserta directo con el ORM, saltándose los servicios, y se comprueba que la propia base rechaza
lo que no cuadra. SQLite corre con PRAGMA foreign_keys=ON (tests/conftest.py); los mismos casos se
comprobaron también en MySQL 8 (docs/CUENTAS.md).
"""
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import Cuenta, EstadoCuenta, Movimiento, PlanMsi, Tarjeta
from tests.conftest import TestSession, _usuario


def _tarjeta(db, uid, nombre="TC"):
    t = Tarjeta(usuario_id=uid, nombre=nombre, banco="B", limite_credito=Decimal("1000"),
                saldo_actual=Decimal("0"), dia_corte=10, dia_pago=30)
    db.add(t)
    db.flush()
    return t


def _estado(db, uid, tarjeta_id, corte=date(2026, 3, 10)):
    e = EstadoCuenta(usuario_id=uid, tarjeta_id=tarjeta_id, periodo_inicio=date(2026, 2, 11),
                     fecha_corte=corte, fecha_limite_pago=date(2026, 3, 30),
                     saldo_al_corte=Decimal("0"))
    db.add(e)
    db.flush()
    return e


def _mov(uid, cuenta_id, estado_id=None, origen="manual", tipo="cargo", **extra):
    return Movimiento(usuario_id=uid, cuenta_id=cuenta_id, estado_cuenta_id=estado_id, origen=origen,
                      fecha=date(2026, 3, 1), descripcion="x", monto=Decimal("10"), tipo=tipo, **extra)


@pytest.fixture
def dos(usuario1):
    return usuario1[0], _usuario("dos@ejemplo.com")[0]


def _rechaza(db, *objetos):
    db.add_all(objetos)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_tarjeta_nace_como_cuenta_de_credito(usuario1):
    with TestSession() as db:
        t = _tarjeta(db, usuario1[0])
        db.commit()
        assert t.tipo == "credito"
        assert db.get(Cuenta, t.id).usuario_id == usuario1[0]


def test_cuenta_leida_por_su_base_es_una_tarjeta_si_es_de_credito(usuario1):
    with TestSession() as db:
        t = _tarjeta(db, usuario1[0])
        d = Cuenta(usuario_id=usuario1[0], tipo="debito", nombre="Nómina")
        db.add(d)
        db.commit()
        id_tarjeta, id_debito = t.id, d.id
        db.expunge_all()
        assert isinstance(db.get(Cuenta, id_tarjeta), Tarjeta)
        assert type(db.get(Cuenta, id_debito)) is Cuenta


def test_plan_msi_no_puede_ser_de_otro_usuario_que_su_tarjeta(dos):
    a, b = dos
    with TestSession() as db:
        t = _tarjeta(db, a)
        _rechaza(db, PlanMsi(usuario_id=b, tarjeta_id=t.id, descripcion="Laptop",
                             monto_original=Decimal("600"), num_mensualidades=6,
                             monto_mensualidad=Decimal("100"), fecha_compra=date(2026, 1, 1),
                             origen="manual"))


def test_estado_de_cuenta_no_puede_ser_de_otro_usuario_que_su_tarjeta(dos):
    a, b = dos
    with TestSession() as db:
        t = _tarjeta(db, a)
        _rechaza(db, EstadoCuenta(usuario_id=b, tarjeta_id=t.id, periodo_inicio=date(2026, 2, 11),
                                  fecha_corte=date(2026, 3, 10), fecha_limite_pago=date(2026, 3, 30),
                                  saldo_al_corte=Decimal("0")))


def test_movimiento_no_puede_ser_de_otro_usuario_que_su_cuenta(dos):
    a, b = dos
    with TestSession() as db:
        d = Cuenta(usuario_id=a, tipo="debito", nombre="Nómina")
        db.add(d)
        db.flush()
        _rechaza(db, _mov(b, d.id))


def test_movimiento_no_puede_apuntar_al_estado_de_cuenta_de_otra_tarjeta(usuario1):
    uid = usuario1[0]
    with TestSession() as db:
        t1, t2 = _tarjeta(db, uid, "TC1"), _tarjeta(db, uid, "TC2")
        e1 = _estado(db, uid, t1.id)
        _rechaza(db, _mov(uid, t2.id, estado_id=e1.id, origen="extraido"))


def test_movimiento_extraido_exige_estado_de_cuenta(usuario1):
    uid = usuario1[0]
    with TestSession() as db:
        t = _tarjeta(db, uid)
        _rechaza(db, _mov(uid, t.id, origen="extraido"))


def test_movimiento_manual_en_debito_no_necesita_estado_de_cuenta(usuario1):
    uid = usuario1[0]
    with TestSession() as db:
        d = Cuenta(usuario_id=uid, tipo="debito", nombre="Nómina")
        db.add(d)
        db.flush()
        db.add(_mov(uid, d.id, tipo="abono"))
        db.commit()


def test_borrar_la_tarjeta_arrastra_estados_msi_y_movimientos(usuario1):
    uid = usuario1[0]
    with TestSession() as db:
        t = _tarjeta(db, uid)
        e = _estado(db, uid, t.id)
        p = PlanMsi(usuario_id=uid, tarjeta_id=t.id, descripcion="Laptop", monto_original=Decimal("600"),
                    num_mensualidades=6, monto_mensualidad=Decimal("100"),
                    fecha_compra=date(2026, 1, 1), origen="manual")
        db.add(p)
        db.flush()
        db.add(_mov(uid, t.id, estado_id=e.id, origen="extraido", tipo="mensualidad_msi", plan_msi_id=p.id))
        d = Cuenta(usuario_id=uid, tipo="debito", nombre="Nómina")
        db.add(d)
        db.flush()
        db.add(_mov(uid, d.id, tipo="abono"))
        db.commit()

        db.delete(t)
        db.commit()
        restan = {m.__name__: db.query(m).count() for m in (Tarjeta, EstadoCuenta, PlanMsi, Movimiento, Cuenta)}
    assert restan == {"Tarjeta": 0, "EstadoCuenta": 0, "PlanMsi": 0, "Movimiento": 1, "Cuenta": 1}
