-- IKAMONEY · Esquema inicial (migración 0001) · MySQL 8
-- REFERENCIA de solo lectura, generada desde la misma definición que la migración.
-- Para crear la base de verdad usa:  alembic upgrade head  (ver README).

SET FOREIGN_KEY_CHECKS = 0;

CREATE TABLE `usuario` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `nombre` VARCHAR(100) NOT NULL,
  `correo` VARCHAR(255) NOT NULL,
  `contrasena_hash` VARCHAR(255) NOT NULL,
  `moneda` CHAR(3) NOT NULL DEFAULT 'MXN',
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_usuario_correo` (`correo`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `categoria` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NULL,
  `nombre` VARCHAR(60) NOT NULL,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_categoria_usuario_nombre` (`usuario_id`, `nombre`),
  CONSTRAINT `fk_categoria_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `ingreso` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `descripcion` VARCHAR(120) NOT NULL,
  `monto` VARCHAR(96) NOT NULL,
  `frecuencia` ENUM('unico', 'semanal', 'quincenal', 'mensual', 'anual') NOT NULL,
  `fecha_inicio` DATE NOT NULL,
  `fecha_fin` DATE NULL,
  `activo` TINYINT(1) NOT NULL DEFAULT 1,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_ingreso_usuario_id` (`usuario_id`),
  CONSTRAINT `fk_ingreso_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE,
  CONSTRAINT `ck_ingreso_fechas_validas` CHECK (fecha_fin IS NULL OR fecha_fin >= fecha_inicio)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `gasto` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `categoria_id` BIGINT UNSIGNED NOT NULL,
  `descripcion` VARCHAR(120) NOT NULL,
  `tipo` ENUM('fijo', 'variable') NOT NULL,
  `monto` VARCHAR(96) NOT NULL,
  `frecuencia` ENUM('unico', 'semanal', 'quincenal', 'mensual', 'anual') NOT NULL,
  `fecha_inicio` DATE NOT NULL,
  `fecha_fin` DATE NULL,
  `activo` TINYINT(1) NOT NULL DEFAULT 1,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_gasto_usuario_id` (`usuario_id`),
  KEY `ix_gasto_categoria_id` (`categoria_id`),
  CONSTRAINT `fk_gasto_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_gasto_categoria_id_categoria` FOREIGN KEY (`categoria_id`) REFERENCES `categoria` (`id`) ON DELETE RESTRICT,
  CONSTRAINT `ck_gasto_fechas_validas` CHECK (fecha_fin IS NULL OR fecha_fin >= fecha_inicio),
  CONSTRAINT `ck_gasto_tipo_frecuencia` CHECK ((tipo = 'variable' AND frecuencia = 'unico') OR (tipo = 'fijo' AND frecuencia <> 'unico'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- T53b: estas columnas (y ingreso.monto y gasto.monto, arriba) guardan el monto CIFRADO (AES-256-GCM, 'v1:...'); ver docs/CIFRADO.md. Sin CHECK de monto: se validan en la API.
-- Cuenta: dónde vive el dinero (crédito, débito, ahorro, efectivo…). Las de crédito tienen además
-- una fila en `tarjeta` con el mismo id. Las tablas hijas llevan `usuario_id` amarrado por FK
-- compuesta a (id, usuario_id): la base impide mezclar datos de usuarios distintos.
CREATE TABLE `cuenta` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `tipo` ENUM('credito', 'debito', 'ahorro', 'efectivo', 'monedero', 'otro') NOT NULL,
  `nombre` VARCHAR(60) NOT NULL,
  `banco` VARCHAR(60) NULL,
  `ultimos_4` CHAR(4) NULL,
  `saldo_disponible` VARCHAR(96) NULL,
  `activa` TINYINT(1) NOT NULL DEFAULT 1,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_cuenta_id_usuario` (`id`, `usuario_id`),
  KEY `ix_cuenta_usuario_id` (`usuario_id`),
  CONSTRAINT `fk_cuenta_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE,
  CONSTRAINT `ck_cuenta_ultimos_4_digitos` CHECK (ultimos_4 IS NULL OR ultimos_4 REGEXP '^[0-9]{4}$')
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Datos propios del crédito; nombre, banco, últimos 4, dueño y estado activo viven en `cuenta`.
CREATE TABLE `tarjeta` (
  `id` BIGINT UNSIGNED NOT NULL,
  `limite_credito` VARCHAR(96) NOT NULL,
  `saldo_actual` VARCHAR(96) NOT NULL,
  `dia_corte` TINYINT UNSIGNED NOT NULL,
  `dia_pago` TINYINT UNSIGNED NOT NULL,
  `tasa_anual` DECIMAL(5,2) NULL,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  CONSTRAINT `fk_tarjeta_id_cuenta` FOREIGN KEY (`id`) REFERENCES `cuenta` (`id`) ON DELETE CASCADE,
  CONSTRAINT `ck_tarjeta_dia_corte_rango` CHECK (dia_corte BETWEEN 1 AND 31),
  CONSTRAINT `ck_tarjeta_dia_pago_rango` CHECK (dia_pago BETWEEN 1 AND 31),
  CONSTRAINT `ck_tarjeta_tasa` CHECK (tasa_anual IS NULL OR (tasa_anual >= 0 AND tasa_anual <= 999.99))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `estado_cuenta` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `tarjeta_id` BIGINT UNSIGNED NOT NULL,
  `periodo_inicio` DATE NOT NULL,
  `fecha_corte` DATE NOT NULL,
  `fecha_limite_pago` DATE NOT NULL,
  `saldo_al_corte` VARCHAR(96) NOT NULL,
  `pago_minimo` VARCHAR(96) NULL,
  `pago_no_intereses` VARCHAR(96) NULL,
  `archivo_ref` VARCHAR(255) NULL,
  `clave_confirmacion` CHAR(36) NULL,
  `estatus` ENUM('procesando', 'extraido', 'revisado', 'error') NOT NULL DEFAULT 'procesando',
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_estado_cuenta_tarjeta_corte` (`tarjeta_id`, `fecha_corte`),
  UNIQUE KEY `uq_estado_cuenta_id_tarjeta` (`id`, `tarjeta_id`),
  UNIQUE KEY `uq_estado_usuario_clave` (`usuario_id`, `clave_confirmacion`),
  KEY `ix_estado_cuenta_usuario_id` (`usuario_id`),
  KEY `ix_estado_cuenta_tarjeta_usuario` (`tarjeta_id`, `usuario_id`),
  CONSTRAINT `fk_estado_cuenta_tarjeta_id_tarjeta` FOREIGN KEY (`tarjeta_id`) REFERENCES `tarjeta` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_estado_cuenta_tarjeta_usuario` FOREIGN KEY (`tarjeta_id`, `usuario_id`) REFERENCES `cuenta` (`id`, `usuario_id`) ON DELETE CASCADE,
  CONSTRAINT `ck_estado_cuenta_corte_desde_inicio` CHECK (fecha_corte >= periodo_inicio),
  CONSTRAINT `ck_estado_cuenta_pago_despues_corte` CHECK (fecha_limite_pago > fecha_corte)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `plan_msi` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `tarjeta_id` BIGINT UNSIGNED NOT NULL,
  `categoria_id` BIGINT UNSIGNED NULL,
  `descripcion` VARCHAR(120) NOT NULL,
  `monto_original` VARCHAR(96) NOT NULL,
  `num_mensualidades` SMALLINT UNSIGNED NOT NULL,
  `mensualidades_pagadas` SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  `monto_mensualidad` VARCHAR(96) NOT NULL,
  `fecha_compra` DATE NOT NULL,
  `estatus` ENUM('activo', 'liquidado', 'cancelado') NOT NULL DEFAULT 'activo',
  `origen` ENUM('extraido', 'manual') NOT NULL,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_plan_msi_usuario_id` (`usuario_id`),
  KEY `ix_plan_msi_tarjeta_usuario` (`tarjeta_id`, `usuario_id`),
  KEY `ix_plan_msi_categoria_id` (`categoria_id`),
  CONSTRAINT `fk_plan_msi_tarjeta_id_tarjeta` FOREIGN KEY (`tarjeta_id`) REFERENCES `tarjeta` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_plan_msi_tarjeta_usuario` FOREIGN KEY (`tarjeta_id`, `usuario_id`) REFERENCES `cuenta` (`id`, `usuario_id`) ON DELETE CASCADE,
  CONSTRAINT `fk_plan_msi_categoria_id_categoria` FOREIGN KEY (`categoria_id`) REFERENCES `categoria` (`id`) ON DELETE SET NULL,
  CONSTRAINT `ck_plan_msi_mensualidades_minimo` CHECK (num_mensualidades >= 2),
  CONSTRAINT `ck_plan_msi_pagadas_en_rango` CHECK (mensualidades_pagadas <= num_mensualidades)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Una operación en una cuenta. `estado_cuenta_id` es opcional: solo las líneas extraídas de un PDF
-- (cuentas de crédito) lo llevan; las capturadas a mano en cualquier cuenta no.
CREATE TABLE `movimiento` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `cuenta_id` BIGINT UNSIGNED NOT NULL,
  `estado_cuenta_id` BIGINT UNSIGNED NULL,
  `origen` ENUM('extraido', 'manual') NOT NULL,
  `estado_revision` ENUM('pendiente', 'confirmado', 'corregido', 'descartado') NOT NULL DEFAULT 'pendiente',
  `fecha` DATE NOT NULL,
  `descripcion` VARCHAR(255) NOT NULL,
  `monto` VARCHAR(96) NOT NULL,
  `tipo` ENUM('cargo', 'pago', 'interes', 'comision', 'mensualidad_msi', 'abono') NOT NULL,
  `categoria_id` BIGINT UNSIGNED NULL,
  `plan_msi_id` BIGINT UNSIGNED NULL,
  `fecha_extraida` DATE NULL,
  `descripcion_extraida` VARCHAR(255) NULL,
  `monto_extraido` VARCHAR(96) NULL,
  `tipo_extraido` ENUM('cargo', 'pago', 'interes', 'comision', 'mensualidad_msi') NULL,
  `confianza` DECIMAL(3,2) NULL,
  `corregido_en` TIMESTAMP NULL DEFAULT NULL,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_movimiento_usuario_fecha` (`usuario_id`, `fecha`),
  KEY `ix_movimiento_cuenta_usuario` (`cuenta_id`, `usuario_id`),
  KEY `ix_movimiento_estado_cuenta` (`estado_cuenta_id`, `cuenta_id`),
  KEY `ix_movimiento_categoria_id` (`categoria_id`),
  KEY `ix_movimiento_plan_msi_id` (`plan_msi_id`),
  CONSTRAINT `fk_mov_cuenta_usuario` FOREIGN KEY (`cuenta_id`, `usuario_id`) REFERENCES `cuenta` (`id`, `usuario_id`) ON DELETE CASCADE,
  CONSTRAINT `fk_mov_estado_cuenta` FOREIGN KEY (`estado_cuenta_id`, `cuenta_id`) REFERENCES `estado_cuenta` (`id`, `tarjeta_id`) ON DELETE CASCADE,
  CONSTRAINT `fk_movimiento_categoria_id_categoria` FOREIGN KEY (`categoria_id`) REFERENCES `categoria` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_movimiento_plan_msi_id_plan_msi` FOREIGN KEY (`plan_msi_id`) REFERENCES `plan_msi` (`id`) ON DELETE SET NULL,
  CONSTRAINT `ck_movimiento_manual_sin_extraidos` CHECK (origen <> 'manual' OR (fecha_extraida IS NULL AND descripcion_extraida IS NULL AND monto_extraido IS NULL AND tipo_extraido IS NULL)),
  CONSTRAINT `ck_movimiento_confianza_rango` CHECK (confianza IS NULL OR (confianza >= 0 AND confianza <= 1)),
  CONSTRAINT `ck_movimiento_extraido_con_estado` CHECK (origen <> 'extraido' OR estado_cuenta_id IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `deuda` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `nombre` VARCHAR(100) NOT NULL,
  `acreedor` VARCHAR(100) NULL,
  `tipo` ENUM('prestamo_personal', 'credito_auto', 'credito_hipotecario', 'familiar_amigo', 'otro') NOT NULL,
  `monto_original` VARCHAR(96) NOT NULL,
  `saldo_actual` VARCHAR(96) NOT NULL,
  `tasa_anual` DECIMAL(5,2) NULL,
  `pago_mensual` VARCHAR(96) NULL,
  `dia_pago` TINYINT UNSIGNED NULL,
  `fecha_inicio` DATE NULL,
  `estatus` ENUM('activa', 'liquidada') NOT NULL DEFAULT 'activa',
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_deuda_usuario_id` (`usuario_id`),
  CONSTRAINT `fk_deuda_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE,
  CONSTRAINT `ck_deuda_dia_pago_rango` CHECK (dia_pago IS NULL OR dia_pago BETWEEN 1 AND 31)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `score_historial` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `calculado_en` DATETIME NOT NULL,
  `puntaje` SMALLINT UNSIGNED NOT NULL,
  `version_modelo` VARCHAR(20) NOT NULL,
  `componentes` JSON NOT NULL,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_score_historial_usuario_calculado` (`usuario_id`, `calculado_en`),
  CONSTRAINT `fk_score_historial_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE,
  CONSTRAINT `ck_score_historial_puntaje_rango` CHECK (puntaje BETWEEN 0 AND 100)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `extraccion_ia` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `estado` ENUM('en_curso','exitosa') NOT NULL DEFAULT 'en_curso',
  `reservada_en` DATETIME NOT NULL,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_extraccion_ia_usuario` (`usuario_id`),
  CONSTRAINT `fk_extraccion_ia_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `resumen_mensual` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `periodo` DATE NOT NULL,
  `total_ingresos` DECIMAL(12,2) NOT NULL,
  `total_gastos` DECIMAL(12,2) NOT NULL,
  `total_mensualidades_msi` DECIMAL(12,2) NOT NULL,
  `total_deuda` DECIMAL(12,2) NOT NULL,
  `utilizacion_credito` DECIMAL(5,2) NOT NULL,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_resumen_mensual_usuario_periodo` (`usuario_id`, `periodo`),
  CONSTRAINT `fk_resumen_mensual_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE,
  CONSTRAINT `ck_resumen_mensual_periodo_primer_dia` CHECK (DAYOFMONTH(periodo) = 1)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `alerta` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `regla` VARCHAR(10) NOT NULL,
  `referencia` VARCHAR(60) NOT NULL,
  `severidad` ENUM('atencion','critica') NOT NULL,
  `titulo` VARCHAR(120) NOT NULL,
  `mensaje` VARCHAR(300) NOT NULL,
  `accion` VARCHAR(200) NOT NULL,
  `estado` ENUM('activa','resuelta') NOT NULL DEFAULT 'activa',
  `clave_activa` VARCHAR(80) NULL,
  `disparada_en` DATETIME NOT NULL,
  `leida_en` DATETIME NULL,
  `resuelta_en` DATETIME NULL,
  `notificada_en` DATETIME NULL,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_alerta_usuario_clave_activa` (`usuario_id`, `clave_activa`),
  KEY `ix_alerta_usuario_disparada` (`usuario_id`, `disparada_en`),
  CONSTRAINT `fk_alerta_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `alerta_configuracion` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `umbral_utilizacion` SMALLINT NOT NULL DEFAULT 50,
  `dias_anticipacion` TINYINT UNSIGNED NOT NULL DEFAULT 3,
  `canal_correo` TINYINT(1) NOT NULL DEFAULT 1,
  `canal_push` TINYINT(1) NOT NULL DEFAULT 0,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_alerta_configuracion_usuario` (`usuario_id`),
  CONSTRAINT `fk_alerta_configuracion_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE,
  CONSTRAINT `ck_alerta_configuracion_umbral` CHECK (umbral_utilizacion BETWEEN 10 AND 100),
  CONSTRAINT `ck_alerta_configuracion_dias` CHECK (dias_anticipacion BETWEEN 1 AND 15)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `push_suscripcion` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `endpoint` VARCHAR(500) NOT NULL,
  `p256dh` VARCHAR(200) NOT NULL,
  `auth` VARCHAR(100) NOT NULL,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_push_suscripcion_endpoint` (`endpoint`),
  KEY `ix_push_suscripcion_usuario` (`usuario_id`),
  CONSTRAINT `fk_push_suscripcion_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `token_revocado` (
  `jti` CHAR(32) NOT NULL,
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `expira_en` DATETIME NOT NULL,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`jti`),
  KEY `ix_token_revocado_expira` (`expira_en`),
  CONSTRAINT `fk_token_revocado_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE `sesion_corte` (
  `usuario_id` BIGINT UNSIGNED NOT NULL,
  `version` INT NOT NULL DEFAULT 0,
  `creado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `actualizado_en` TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`usuario_id`),
  CONSTRAINT `fk_sesion_corte_usuario_id_usuario` FOREIGN KEY (`usuario_id`) REFERENCES `usuario` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

SET FOREIGN_KEY_CHECKS = 1;

-- ---------------------------------------------------------------------------
-- Saldos reales (docs/SALDOS.md): cada movimiento puede mover el saldo y llegar a Balance.
-- Van aquí, al final, porque unen tablas creadas en distinto orden. En una base que ya existe
-- se aplican con `python -m app.migrar_saldos`.
ALTER TABLE `ingreso`
  ADD COLUMN `cuenta_id` BIGINT UNSIGNED NULL,
  ADD CONSTRAINT `fk_ingreso_cuenta` FOREIGN KEY (`cuenta_id`) REFERENCES `cuenta` (`id`) ON DELETE SET NULL;

ALTER TABLE `gasto`
  ADD COLUMN `cuenta_id` BIGINT UNSIGNED NULL,
  ADD CONSTRAINT `fk_gasto_cuenta` FOREIGN KEY (`cuenta_id`) REFERENCES `cuenta` (`id`) ON DELETE SET NULL;

ALTER TABLE `movimiento`
  ADD COLUMN `afecta_saldo` TINYINT(1) NOT NULL DEFAULT 0,
  ADD COLUMN `gasto_id` BIGINT UNSIGNED NULL,
  ADD COLUMN `ingreso_id` BIGINT UNSIGNED NULL,
  ADD COLUMN `ocurrencia` DATE NULL,
  ADD COLUMN `deuda_id` BIGINT UNSIGNED NULL,
  ADD COLUMN `par_id` BIGINT UNSIGNED NULL,
  ADD COLUMN `aplicado` VARCHAR(96) NULL,
  ADD CONSTRAINT `fk_mov_gasto` FOREIGN KEY (`gasto_id`) REFERENCES `gasto` (`id`) ON DELETE SET NULL,
  ADD CONSTRAINT `fk_mov_ingreso` FOREIGN KEY (`ingreso_id`) REFERENCES `ingreso` (`id`) ON DELETE SET NULL,
  ADD CONSTRAINT `fk_mov_deuda` FOREIGN KEY (`deuda_id`) REFERENCES `deuda` (`id`) ON DELETE SET NULL,
  ADD CONSTRAINT `fk_mov_par` FOREIGN KEY (`par_id`) REFERENCES `movimiento` (`id`) ON DELETE SET NULL,
  ADD CONSTRAINT `uq_mov_gasto_ocurrencia` UNIQUE (`gasto_id`, `ocurrencia`),
  ADD CONSTRAINT `uq_mov_ingreso_ocurrencia` UNIQUE (`ingreso_id`, `ocurrencia`);
