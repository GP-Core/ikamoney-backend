"""Eliminar la cuenta y todos los datos del usuario (T56). Es irreversible.

El orden del borrado es explícito y no se deja solo al ON DELETE CASCADE: `gasto.categoria_id`
es RESTRICT, y en MySQL borrar solo `usuario` falla con el error 1451 si tiene un gasto en una
categoría propia. Por eso los gastos se van antes que las categorías. El borrado final de
`usuario` arrastra por cascada las tablas sin modelo aquí (p. ej. `resumen_mensual`).
Verificación en MySQL: docs/ELIMINAR_CUENTA.md.
"""
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core import limites
from app.core.errores import ApiError, campo_error
from app.core.seguridad import verificar_contrasena
from app.models import (Alerta, AlertaConfiguracion, Categoria, Cuenta, Deuda, EstadoCuenta, ExtraccionIa, Gasto, Ingreso,
                        Movimiento, PlanMsi, PushSuscripcion, ResumenMensual, ScoreHistorial, SesionCorte, Tarjeta, TokenRevocado, Usuario)
from app.schemas.cuenta import CuentaEliminar


def eliminar(db: Session, usuario: Usuario, datos: CuentaEliminar) -> None:
    # Un token robado no debe servir para adivinar la contraseña (H-02): 5 fallos y 429 por 15 minutos.
    limites.exigir_libre(limites.CUENTA_ELIMINAR, str(usuario.id))
    # 403 y no 401: un 401 significa "sesión inválida" y el frontend cerraría la sesión.
    if not verificar_contrasena(datos.contrasena, usuario.contrasena_hash):
        limites.fallo(limites.CUENTA_ELIMINAR, str(usuario.id))
        raise ApiError(403, "CONTRASENA_INCORRECTA", "La contraseña no es correcta.",
                       [campo_error("contrasena", "No coincide con la de tu cuenta.")])

    limites.limpiar(limites.CUENTA_ELIMINAR, str(usuario.id))
    uid = usuario.id
    cuentas = select(Cuenta.id).where(Cuenta.usuario_id == uid)
    pasos = (
        delete(Gasto).where(Gasto.usuario_id == uid),
        delete(Ingreso).where(Ingreso.usuario_id == uid),
        delete(Movimiento).where(Movimiento.usuario_id == uid),
        delete(PlanMsi).where(PlanMsi.usuario_id == uid),
        delete(EstadoCuenta).where(EstadoCuenta.usuario_id == uid),
        # `tarjeta` hereda de `cuenta`: un delete masivo solo toca su propia tabla y no ve
        # `usuario_id`, así que se borra por id y luego la cuenta (la base de cada tipo).
        delete(Tarjeta).where(Tarjeta.id.in_(cuentas)),
        delete(Cuenta).where(Cuenta.usuario_id == uid),
        delete(Deuda).where(Deuda.usuario_id == uid),
        delete(ScoreHistorial).where(ScoreHistorial.usuario_id == uid),
        delete(ExtraccionIa).where(ExtraccionIa.usuario_id == uid),
        delete(ResumenMensual).where(ResumenMensual.usuario_id == uid),
        delete(Alerta).where(Alerta.usuario_id == uid),
        delete(AlertaConfiguracion).where(AlertaConfiguracion.usuario_id == uid),
        delete(PushSuscripcion).where(PushSuscripcion.usuario_id == uid),   # RNF-22
        delete(TokenRevocado).where(TokenRevocado.usuario_id == uid),
        delete(SesionCorte).where(SesionCorte.usuario_id == uid),
        delete(Categoria).where(Categoria.usuario_id == uid),   # las base (usuario_id NULL) se quedan
        delete(Usuario).where(Usuario.id == uid),
    )
    # Sin confirmar(): recalcular() guardaría un score nuevo del usuario que se está borrando.
    try:
        for paso in pasos:
            db.execute(paso.execution_options(synchronize_session=False))
        db.commit()
    except Exception:
        db.rollback()   # todo o nada: si un paso falla, no se borra nada
        raise
