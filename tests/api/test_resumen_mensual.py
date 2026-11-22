"""T33: `ahorro_inicial` de GET /proyeccion sale de las cuentas, y la foto mensual (resumen_mensual)."""
from datetime import date
from decimal import Decimal

from sqlalchemy import delete, func, select

from app.models import ResumenMensual, Usuario
from app.services import alertas
from tests.conftest import DEUDA, TARJETA, TestSession

PROYECCION = "/api/v1/proyeccion"
INGRESO = {"tipo": "ingreso", "concepto": "Sueldo", "monto": 20000, "frecuencia": "mensual",
           "fecha": "2026-03-01"}


def _cuenta(client, h, tipo, saldo, nombre=None):
    r = client.post("/api/v1/cuentas", json={"tipo": tipo, "nombre": nombre or tipo, "saldo_disponible": saldo},
                    headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def _filas():
    with TestSession() as db:
        return db.scalars(select(ResumenMensual).order_by(ResumenMensual.usuario_id, ResumenMensual.periodo)).all()


# ----------------------------------------------------------- ahorro_inicial
def test_sin_cuentas_el_ahorro_es_cero(client, h):
    client.post("/api/v1/movimientos", json=INGRESO, headers=h)
    s = client.get(PROYECCION, headers=h).json()["supuestos"]
    assert s["ahorro_inicial"] == 0 and s["origen_ahorro"] == "cuentas"


def test_el_ahorro_suma_debito_ahorro_efectivo_y_monedero(client, h, tarjeta):
    client.post("/api/v1/movimientos", json=INGRESO, headers=h)
    for tipo, saldo in (("debito", 3000), ("ahorro", 1000), ("efectivo", 500), ("monedero", 250)):
        _cuenta(client, h, tipo, saldo)
    d = client.get(PROYECCION, headers=h).json()
    assert d["supuestos"]["ahorro_inicial"] == 4750 and d["supuestos"]["origen_ahorro"] == "cuentas"
    # La tarjeta (crédito) no cuenta como dinero disponible
    mes1 = d["balance_mes"]
    assert mes1["acumulado"] == round(mes1["flujo"] + 4750, 2)


def test_una_cuenta_sin_saldo_o_inactiva_no_suma(client, h):
    client.post("/api/v1/movimientos", json=INGRESO, headers=h)
    r = client.post("/api/v1/cuentas", json={"tipo": "debito", "nombre": "Sin saldo"}, headers=h)
    assert r.status_code == 201, r.text
    inactiva = _cuenta(client, h, "efectivo", 900)
    assert client.put(f"/api/v1/cuentas/{inactiva['id']}", json={"activa": False}, headers=h).status_code == 200
    assert client.get(PROYECCION, headers=h).json()["supuestos"]["ahorro_inicial"] == 0


def test_el_parametro_manda_sobre_las_cuentas(client, h):
    client.post("/api/v1/movimientos", json=INGRESO, headers=h)
    _cuenta(client, h, "debito", 3000)
    s = client.get(PROYECCION, params={"ahorro_inicial": 100}, headers=h).json()["supuestos"]
    assert s["ahorro_inicial"] == 100 and s["origen_ahorro"] == "parametro"
    s = client.get(PROYECCION, params={"ahorro_inicial": 0}, headers=h).json()["supuestos"]
    assert s["ahorro_inicial"] == 0 and s["origen_ahorro"] == "parametro"   # 0 explícito también manda


def test_el_ahorro_de_otro_usuario_no_entra(client, h, h2):
    client.post("/api/v1/movimientos", json=INGRESO, headers=h)
    _cuenta(client, h2, "debito", 9999)
    assert client.get(PROYECCION, headers=h).json()["supuestos"]["ahorro_inicial"] == 0


def test_el_horizonte_por_defecto_es_6(client, h):
    client.post("/api/v1/movimientos", json=INGRESO, headers=h)
    d = client.get(PROYECCION, headers=h).json()
    assert d["meses"] == 6 and len(d["proyeccion"]) == 6


# ----------------------------------------------------------- resumen_mensual
def test_se_crea_al_escribir(client, h, tarjeta):
    filas = _filas()                                  # la tarjeta sola ya deja la foto del mes
    assert len(filas) == 1 and filas[0].periodo == date(2026, 3, 1)   # hoy fijo: 15-mar-2026, siempre día 1
    assert filas[0].total_ingresos == Decimal("0.00")
    assert filas[0].total_deuda == Decimal("5000.00") and filas[0].utilizacion_credito == Decimal("25.00")


def test_se_actualiza_en_el_mismo_mes(client, h, tarjeta):
    client.post("/api/v1/movimientos", json=INGRESO, headers=h)
    filas = _filas()
    assert len(filas) == 1 and filas[0].total_ingresos == Decimal("20000.00")
    client.post("/api/v1/deudas", json=DEUDA, headers=h)
    filas = _filas()
    assert len(filas) == 1                            # sigue siendo la misma fila
    assert filas[0].total_deuda == Decimal("125000.00")   # tarjeta 5,000 + deuda 120,000


def test_no_toca_los_meses_anteriores(client, h, tarjeta):
    with TestSession() as db:
        uid = db.scalar(select(Usuario.id))
        db.add(ResumenMensual(usuario_id=uid, periodo=date(2026, 2, 1), total_ingresos=1, total_gastos=2,
                              total_mensualidades_msi=3, total_deuda=4, utilizacion_credito=5))
        db.commit()
    client.post("/api/v1/movimientos", json=INGRESO, headers=h)
    por_mes = {f.periodo: f for f in _filas()}
    assert set(por_mes) == {date(2026, 2, 1), date(2026, 3, 1)}
    feb = por_mes[date(2026, 2, 1)]
    assert (feb.total_ingresos, feb.total_gastos, feb.total_deuda) == (Decimal("1.00"), Decimal("2.00"), Decimal("4.00"))


def test_la_revision_diaria_la_deja_al_dia(client, h, tarjeta):
    client.post("/api/v1/movimientos", json=INGRESO, headers=h)
    with TestSession() as db:
        db.execute(delete(ResumenMensual))
        db.commit()
        assert alertas.revision_diaria(db).errores == 0
    filas = _filas()
    assert len(filas) == 1 and filas[0].total_ingresos == Decimal("20000.00")


def test_cada_usuario_tiene_su_foto(client, h, h2, tarjeta):
    client.post("/api/v1/movimientos", json=INGRESO, headers=h)
    client.post("/api/v1/movimientos", json={**INGRESO, "monto": 5000}, headers=h2)
    filas = _filas()
    assert len(filas) == 2 and len({f.usuario_id for f in filas}) == 2
    assert sorted(f.total_ingresos for f in filas) == [Decimal("5000.00"), Decimal("20000.00")]


def test_un_usuario_sin_datos_no_genera_foto(client, h):
    assert client.get("/api/v1/proyeccion", headers=h).status_code == 200   # leer no escribe
    with TestSession() as db:
        assert db.scalar(select(func.count()).select_from(ResumenMensual)) == 0
