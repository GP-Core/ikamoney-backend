"""Cuenta demo (app/seed_demo.py): se crea completa, es consultable por la API real y se puede reiniciar."""
import pytest
from sqlalchemy import func, select

from app import seed_demo
from app.core.seguridad import crear_token
from app.models import Alerta, AlertaConfiguracion, Usuario
from tests.conftest import TestSession

CORREO = "demo@ikamoney.dev"
CLAVE = "Demo12345"


@pytest.fixture
def demo():
    with TestSession() as db:
        resumen = seed_demo.sembrar(db, CORREO, CLAVE)
    return resumen, {"Authorization": f"Bearer {crear_token(resumen['usuario_id'])}"}


def _get(client, h, ruta, **params):
    r = client.get(f"/api/v1/{ruta}", headers=h, params=params)
    assert r.status_code == 200, f"{ruta}: {r.text}"
    return r.json()


def test_resumen_con_todas_las_areas(demo):
    resumen, _ = demo
    assert resumen["tarjetas"] == 3 and resumen["msi"] == 5 and resumen["deudas"] == 4
    assert resumen["cuentas"] == 4 and resumen["estados_cuenta"] == 2
    assert resumen["gastos_variables"] > 0 and resumen["movimientos_cuenta"] > 0
    assert resumen["meses_historial"] == 5


def test_se_puede_iniciar_sesion_con_la_contrasena_del_demo(client, demo):
    r = client.post("/api/auth/login", json={"correo": CORREO, "contrasena": CLAVE})
    assert r.status_code == 200, r.text


def test_endpoints_principales_responden_con_datos(client, demo):
    _, h = demo
    assert len(_get(client, h, "tarjetas")) == 3
    msis = _get(client, h, "msi")
    assert len(msis) == 5 and {p["estatus"] for p in msis} == {"activo", "liquidado"}
    deudas = _get(client, h, "deudas")
    assert len(deudas) == 4 and "liquidada" in {d["estatus"] for d in deudas}
    assert len(_get(client, h, "cuentas")) == 7        # 4 propias + las 3 tarjetas, que también son cuentas
    assert _get(client, h, "movimientos")["movimientos"]
    assert _get(client, h, "proyeccion", meses=12)["proyeccion"]
    assert _get(client, h, "priorizador")


def test_score_calculado_y_historial_de_seis_meses(client, demo):
    _, h = demo
    s = _get(client, h, "score")
    assert s["estado"] == "calculado" and s["nivel"] == "saludable" and s["puntaje"] >= 80
    puntos = _get(client, h, "score/historial", meses=12)["puntos"]
    assert len(puntos) == 6
    puntajes = [p["puntaje"] for p in puntos]
    assert puntajes == sorted(puntajes) and puntajes[-1] == s["puntaje"]   # tendencia ascendente hasta hoy


def test_alertas_de_utilizacion_y_de_pago_activas_y_sin_las_otras(client, demo):
    _, h = demo
    activas = {a["regla"] for a in _get(client, h, "alertas")["alertas"] if a["estado"] == "activa"}
    assert activas == {"AL-02", "AL-03"}


def test_estado_de_cuenta_tiene_lineas_corregidas_y_manuales(client, demo):
    _, h = demo
    cuentas = {c["nombre"]: c["id"] for c in _get(client, h, "cuentas")}
    movs = [m for mes in ("2026-01", "2026-02", "2026-03")
            for m in _get(client, h, f"cuentas/{cuentas['BBVA Azul']}/movimientos", mes=mes)["movimientos"]]
    assert {"corregido", "confirmado"} <= {m["estado_revision"] for m in movs}
    assert {"extraido", "manual"} == {m["origen"] for m in movs}
    assert {"cargo", "mensualidad_msi", "pago", "interes"} <= {m["tipo"] for m in movs}
    assert any(m["plan_msi_id"] for m in movs)


def test_no_se_mandan_avisos_al_demo():
    with TestSession() as db:
        seed_demo.sembrar(db, CORREO, CLAVE)
        cfg = db.scalar(select(AlertaConfiguracion))
        assert (cfg.canal_correo, cfg.canal_push) == (False, False)
        assert db.scalar(select(func.count()).select_from(Alerta).where(Alerta.notificada_en.is_not(None))) == 0


def test_reiniciar_borra_solo_al_demo_y_se_puede_recrear():
    with TestSession() as db:
        otro = Usuario(nombre="Otro", correo="otro@ejemplo.com", contrasena_hash="x", moneda="MXN")
        db.add(otro)
        db.commit()
        seed_demo.sembrar(db, CORREO, CLAVE)
        assert seed_demo.eliminar_demo(db, CORREO, CLAVE) is True
        assert db.scalar(select(Usuario).where(Usuario.correo == CORREO)) is None
        assert db.scalar(select(Usuario).where(Usuario.correo == "otro@ejemplo.com")) is not None
        assert seed_demo.sembrar(db, CORREO, CLAVE)["tarjetas"] == 3
        assert seed_demo.eliminar_demo(db, "nadie@ejemplo.com", CLAVE) is False


# ----------------------------------------------------------- credenciales y producción
def test_en_desarrollo_la_contrasena_por_defecto_es_la_conocida(monkeypatch):
    monkeypatch.delenv("DEMO_CONTRASENA", raising=False)
    monkeypatch.delenv("DEMO_CORREO", raising=False)
    assert seed_demo._credenciales(False, False) == (CORREO, CLAVE)


@pytest.mark.parametrize("contrasena", [None, "Corta1", "Demo12345", "unaclavelarguisima"])
def test_en_produccion_rechaza_contrasena_ausente_corta_publica_o_sin_numero(monkeypatch, contrasena):
    if contrasena is None:
        monkeypatch.delenv("DEMO_CONTRASENA", raising=False)
    else:
        monkeypatch.setenv("DEMO_CONTRASENA", contrasena)
    with pytest.raises(SystemExit):
        seed_demo._credenciales(True, True)


def test_en_produccion_exige_confirmacion_explicita(monkeypatch):
    monkeypatch.setenv("DEMO_CONTRASENA", "UnaClaveLarga2026Segura")
    with pytest.raises(SystemExit):
        seed_demo._credenciales(True, False)


def test_en_produccion_acepta_contrasena_valida_confirmada(monkeypatch):
    monkeypatch.setenv("DEMO_CONTRASENA", "UnaClaveLarga2026Segura")
    monkeypatch.setenv("DEMO_CORREO", "Demo@Empresa.com ")
    assert seed_demo._credenciales(True, True) == ("demo@empresa.com", "UnaClaveLarga2026Segura")
