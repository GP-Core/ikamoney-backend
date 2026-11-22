"""Pruebas unitarias de app/core/config.py: lectura de CORS_ORIGINS desde el entorno."""
from app.core.config import Settings


def _settings(monkeypatch, cors: str | None) -> Settings:
    if cors is None:
        monkeypatch.delenv("CORS_ORIGINS", raising=False)
    else:
        monkeypatch.setenv("CORS_ORIGINS", cors)
    return Settings(_env_file=None)  # solo variables de entorno, sin leer ningún .env


def test_cors_por_defecto(monkeypatch):
    assert _settings(monkeypatch, None).cors_origins_list == [
        "http://localhost:5173", "https://ikamoney-dun.vercel.app"]


def test_cors_un_origen(monkeypatch):
    # Texto simple, como viene en .env.example: no debe exigir formato JSON
    assert _settings(monkeypatch, "http://localhost:5173").cors_origins_list == ["http://localhost:5173"]


def test_cors_separado_por_comas(monkeypatch):
    s = _settings(monkeypatch, " http://localhost:5173 , https://ikamoney.app,,")
    assert s.cors_origins_list == ["http://localhost:5173", "https://ikamoney.app"]  # sin espacios ni vacíos


# ------------------------------------------------------------- JWT_SECRET y entorno (H-01)
import pytest  # noqa: E402

from app.core import seguridad  # noqa: E402
from app.core.config import JWT_SECRET_POR_DEFECTO, settings  # noqa: E402

LARGA = "una-llave-propia-larga-y-aleatoria-de-prueba-0123456789"


def test_entorno_por_defecto_es_produccion(monkeypatch):
    monkeypatch.delenv("ENTORNO", raising=False)
    s = Settings(_env_file=None)
    assert s.entorno == "produccion" and s.es_produccion


def test_entorno_desconocido_no_arranca(monkeypatch):
    monkeypatch.setenv("ENTORNO", "dev")   # un error de dedo no debe caer en producción ni en desarrollo
    with pytest.raises(Exception):
        Settings(_env_file=None)


def test_secreto_de_fabrica_no_arranca(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", JWT_SECRET_POR_DEFECTO)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        seguridad.verificar_secreto()


def test_secreto_corto_no_arranca(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", "x" * 31)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        seguridad.verificar_secreto()


def test_secreto_vacio_no_arranca(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", "")
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        seguridad.verificar_secreto()


def test_secreto_propio_y_largo_arranca(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", LARGA)
    seguridad.verificar_secreto()   # no lanza


def test_enlace_de_prueba_no_se_permite_en_produccion(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", LARGA)
    monkeypatch.setattr(settings, "entorno", "produccion")
    monkeypatch.setattr(settings, "recuperacion_enlace_prueba", True)
    with pytest.raises(RuntimeError, match="RECUPERACION_ENLACE_PRUEBA"):
        seguridad.verificar_secreto()


def test_enlace_de_prueba_se_permite_en_desarrollo(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret", LARGA)
    monkeypatch.setattr(settings, "entorno", "desarrollo")
    monkeypatch.setattr(settings, "recuperacion_enlace_prueba", True)
    seguridad.verificar_secreto()


def test_produccion_sin_correo_avisa_en_el_log(monkeypatch, caplog):
    monkeypatch.setattr(settings, "jwt_secret", LARGA)
    monkeypatch.setattr(settings, "entorno", "produccion")
    monkeypatch.setattr(settings, "correo_api_key", "")
    with caplog.at_level("WARNING"):
        seguridad.verificar_secreto()
    assert "RF-04" in caplog.text
