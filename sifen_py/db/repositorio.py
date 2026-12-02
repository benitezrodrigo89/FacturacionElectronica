"""
Repositorio de Documentos Electrónicos — operaciones CRUD sobre la tabla
documentos_electronicos.
"""
import json
from datetime import datetime, timezone
from typing import Optional
from loguru import logger

from .conexion import Conexion


class RepositorioDE:
    """
    CRUD para documentos_electronicos.

    Uso típico::

        repo = RepositorioDE(conexion)

        # Guardar antes de enviar
        repo.guardar_pendiente(cdc, numero_doc, xml_firmado, soap_envelope, ...)

        # Actualizar con la respuesta de SIFEN
        repo.actualizar_respuesta(cdc, codigo='0260', descripcion='Aprobado',
                                  protocolo='50017901', respuesta_xml='...')
    """

    def __init__(self, conexion: Conexion):
        self.db = conexion

    # ─────────────────────────────────────────────────────────────────
    # ESCRITURA
    # ─────────────────────────────────────────────────────────────────

    def guardar_pendiente(
        self,
        cdc:                   str,
        numero_doc:            int,
        xml_firmado:           str,
        soap_envelope:         str           = None,
        establecimiento:       str           = '001',
        punto_expedicion:      str           = '001',
        tipo_documento:        int           = 1,
        fecha_emision:         datetime      = None,
        ruc_receptor:          str           = None,
        razon_social_receptor: str           = None,
        monto_total:           int           = None,
        data_documento:        dict          = None,
        cdc_doc_referenciado:  str           = None,
        origen:                str           = 'api',
    ) -> int:
        """
        Inserta un DE en estado 'pendiente' antes de enviarlo a SIFEN.
        Devuelve el id generado. Si el CDC ya existe actualiza el intento.
        """
        fecha_emision = fecha_emision or datetime.now(timezone.utc)
        data_json_str = json.dumps(data_documento, ensure_ascii=False) if data_documento else None
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO documentos_electronicos (
                    cdc, numero_doc, establecimiento, punto_expedicion,
                    tipo_documento, fecha_emision, ruc_receptor,
                    razon_social_receptor, monto_total,
                    xml_firmado, soap_envelope, data_json, estado, fecha_envio,
                    cdc_doc_referenciado, origen
                ) VALUES (
                    %(cdc)s, %(numero_doc)s, %(establecimiento)s, %(punto_expedicion)s,
                    %(tipo_documento)s, %(fecha_emision)s, %(ruc_receptor)s,
                    %(razon_social_receptor)s, %(monto_total)s,
                    %(xml_firmado)s, %(soap_envelope)s, %(data_json)s, 'pendiente', NOW(),
                    %(cdc_doc_referenciado)s, %(origen)s
                )
                ON CONFLICT (cdc) DO UPDATE SET
                    intentos      = documentos_electronicos.intentos + 1,
                    fecha_envio   = NOW(),
                    soap_envelope = EXCLUDED.soap_envelope,
                    data_json     = COALESCE(EXCLUDED.data_json, documentos_electronicos.data_json)
                RETURNING id
            """, {
                'cdc':                   cdc,
                'numero_doc':            numero_doc,
                'establecimiento':       establecimiento,
                'punto_expedicion':      punto_expedicion,
                'tipo_documento':        tipo_documento,
                'fecha_emision':         fecha_emision,
                'ruc_receptor':          ruc_receptor,
                'razon_social_receptor': razon_social_receptor,
                'monto_total':           monto_total,
                'xml_firmado':           xml_firmado,
                'soap_envelope':         soap_envelope,
                'data_json':             data_json_str,
                'cdc_doc_referenciado':  cdc_doc_referenciado,
                'origen':                origen or 'api',
            })
            row = cur.fetchone()
            id_ = row[0] if isinstance(row, tuple) else row['id']
        conn.commit()
        logger.debug(f"DE guardado (id={id_}, cdc={cdc[:20]}…, estado=pendiente)")
        return id_

    def actualizar_respuesta(
        self,
        cdc:           str,
        codigo:        str,
        descripcion:   str,
        respuesta_xml: str  = None,
        protocolo:     str  = None,
    ):
        """
        Actualiza el estado del DE con la respuesta de SIFEN.

        código → estado:
            0260  → aprobado
            1001  → duplicado (SIFEN ya lo tiene — significa que estaba aprobado)
            0160  → rechazado
            otros → rechazado

        Regla: un registro 'aprobado' nunca se degrada a otro estado.
        Si llega 1001 (duplicado) y ya era 'aprobado', se mantiene 'aprobado'.
        """
        estado = _codigo_a_estado(codigo)
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE documentos_electronicos SET
                    estado = CASE
                        WHEN estado = 'aprobado' THEN 'aprobado'
                        ELSE %(estado)s
                    END,
                    codigo_sifen           = %(codigo)s,
                    descripcion_sifen      = %(descripcion)s,
                    protocolo_autorizacion = COALESCE(%(protocolo)s, protocolo_autorizacion),
                    respuesta_xml          = %(respuesta_xml)s,
                    fecha_respuesta        = NOW()
                WHERE cdc = %(cdc)s
            """, {
                'cdc':           cdc,
                'estado':        estado,
                'codigo':        codigo,
                'descripcion':   descripcion,
                'protocolo':     protocolo,
                'respuesta_xml': respuesta_xml,
            })
        conn.commit()
        logger.info(f"DE actualizado — CDC: {cdc[:20]}… | estado: {estado} | código: {codigo}")

    def actualizar_estado_consulta(
        self,
        cdc:       str,
        codigo:    str,
        descripcion: str,
        protocolo: str = None,
        respuesta_xml: str = None,
    ):
        """Actualiza el estado de un DE a partir de una consulta posterior a SIFEN."""
        estado = _codigo_consulta_a_estado(codigo)
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE documentos_electronicos SET
                    estado                 = %(estado)s,
                    codigo_sifen           = CASE
                        WHEN estado = 'rechazado' THEN codigo_sifen
                        ELSE %(codigo)s
                    END,
                    descripcion_sifen      = CASE
                        WHEN estado = 'rechazado' THEN descripcion_sifen
                        ELSE %(descripcion)s
                    END,
                    protocolo_autorizacion = COALESCE(%(protocolo)s, protocolo_autorizacion),
                    respuesta_xml          = COALESCE(%(respuesta_xml)s, respuesta_xml),
                    fecha_respuesta        = NOW()
                WHERE cdc = %(cdc)s
            """, {
                'cdc':           cdc,
                'estado':        estado,
                'codigo':        codigo,
                'descripcion':   descripcion,
                'protocolo':     protocolo,
                'respuesta_xml': respuesta_xml,
            })
        conn.commit()
        logger.info(f"Estado actualizado por consulta — CDC: {cdc[:20]}… | {estado}")

    def marcar_inutilizados(
        self,
        tipo_documento: int,
        numero_desde:   int,
        numero_hasta:   int,
    ) -> int:
        """
        Marca como 'inutilizado' los DEs en el rango de números indicado.
        Solo afecta documentos que NO están aprobados ni cancelados.
        Devuelve la cantidad de registros actualizados.
        """
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE documentos_electronicos SET
                    estado          = 'inutilizado',
                    fecha_respuesta = NOW()
                WHERE tipo_documento = %(tipo_doc)s
                  AND numero_doc BETWEEN %(desde)s AND %(hasta)s
                  AND estado NOT IN ('aprobado', 'cancelado')
            """, {
                'tipo_doc': tipo_documento,
                'desde':    numero_desde,
                'hasta':    numero_hasta,
            })
            count = cur.rowcount
        conn.commit()
        logger.info(f"Inutilizados {count} DEs — tipo:{tipo_documento} rango:[{numero_desde}-{numero_hasta}]")
        return count

    def marcar_cancelado(
        self,
        cdc:           str,
        codigo:        str,
        descripcion:   str,
        respuesta_xml: str = None,
    ):
        """Marca un DE aprobado como cancelado (vía evento SIFEN)."""
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE documentos_electronicos SET
                    estado            = 'cancelado',
                    codigo_sifen      = %(codigo)s,
                    descripcion_sifen = %(descripcion)s,
                    respuesta_xml     = COALESCE(%(respuesta_xml)s, respuesta_xml),
                    fecha_respuesta   = NOW()
                WHERE cdc = %(cdc)s AND estado = 'aprobado'
            """, {
                'cdc':           cdc,
                'codigo':        codigo,
                'descripcion':   descripcion,
                'respuesta_xml': respuesta_xml,
            })
        conn.commit()
        logger.info(f"DE cancelado — CDC: {cdc[:20]}… | código: {codigo}")

    def cancelar_local(self, cdc: str, motivo: str):
        """
        Cancela localmente un DE que aún no fue enviado a SIFEN
        (estado pendiente, en_lote o rechazado).
        """
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE documentos_electronicos SET
                    estado            = 'cancelado',
                    codigo_sifen      = 'LOCAL',
                    descripcion_sifen = %(descripcion)s,
                    fecha_respuesta   = NOW()
                WHERE cdc = %(cdc)s
                  AND estado IN ('pendiente', 'en_lote', 'rechazado')
            """, {
                'cdc':        cdc,
                'descripcion': f"Anulado localmente — {motivo}",
            })
            filas = cur.rowcount
        conn.commit()
        if filas:
            logger.info(f"DE cancelado localmente — CDC: {cdc[:20]}… | motivo: {motivo}")
        return filas > 0

    def corregir_receptor(
        self,
        cdc:                    str,
        xml_firmado:            str,
        ruc_receptor:           str,
        razon_social_receptor:  str,
        data_json_str:          str,
    ) -> bool:
        """Aplica corrección de datos del receptor y resetea el DE a pendiente."""
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE documentos_electronicos SET
                    xml_firmado             = %(xml_firmado)s,
                    ruc_receptor            = %(ruc_receptor)s,
                    razon_social_receptor   = %(razon_social_receptor)s,
                    data_json               = %(data_json)s,
                    estado                  = 'pendiente',
                    codigo_sifen            = NULL,
                    descripcion_sifen       = NULL,
                    protocolo_lote          = NULL,
                    protocolo_autorizacion  = NULL,
                    respuesta_xml           = NULL,
                    fecha_envio             = NULL,
                    fecha_respuesta         = NULL,
                    intentos                = 0
                WHERE cdc = %(cdc)s
                  AND estado = 'rechazado'
            """, {
                'cdc':                   cdc,
                'xml_firmado':           xml_firmado,
                'ruc_receptor':          ruc_receptor,
                'razon_social_receptor': razon_social_receptor,
                'data_json':             data_json_str,
            })
            updated = cur.rowcount
        conn.commit()
        logger.info(f"Receptor corregido — CDC: {cdc[:20]}… | nuevo RUC: {ruc_receptor}")
        return updated > 0

    def regenerar_xml(
        self,
        cdc:         str,
        xml_firmado: str,
    ) -> bool:
        """Reemplaza el XML firmado de un DE en estado regenerable y lo resetea a pendiente."""
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE documentos_electronicos SET
                    xml_firmado            = %(xml_firmado)s,
                    estado                 = 'pendiente',
                    codigo_sifen           = NULL,
                    descripcion_sifen      = NULL,
                    protocolo_lote         = NULL,
                    protocolo_autorizacion = NULL,
                    respuesta_xml          = NULL,
                    fecha_envio            = NULL,
                    fecha_respuesta        = NULL,
                    intentos               = 0
                WHERE cdc = %(cdc)s
                  AND estado IN ('rechazado', 'pendiente', 'error')
            """, {'cdc': cdc, 'xml_firmado': xml_firmado})
            updated = cur.rowcount
        conn.commit()
        return updated > 0

    def listar_para_regenerar(self, limite: int = 200, periodo: str = 'todo') -> list:
        """Devuelve los DEs con data_json en estados regenerables."""
        filtro_fecha = self._FILTROS_PERIODO.get(periodo, '1=1')
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT cdc, estado, data_json
                FROM documentos_electronicos
                WHERE estado IN ('rechazado', 'pendiente', 'error')
                  AND data_json IS NOT NULL
                  AND {filtro_fecha}
                ORDER BY fecha_emision
                LIMIT %s
            """, (limite,))
            return cur.fetchall()

    # ─────────────────────────────────────────────────────────────────
    # LECTURA
    # ─────────────────────────────────────────────────────────────────

    def obtener_por_cdc(self, cdc: str) -> Optional[dict]:
        """Devuelve el registro completo de un DE por su CDC."""
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM documentos_electronicos WHERE cdc = %s", (cdc,)
            )
            return cur.fetchone()

    def listar_aprobadas_por_ruc(self, ruc: str) -> list:
        """Devuelve las FE aprobadas de un receptor para seleccionar en NCE/NDE."""
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT cdc, numero_doc, establecimiento, punto_expedicion,
                       monto_total, fecha_emision
                FROM documentos_electronicos
                WHERE ruc_receptor = %s
                  AND tipo_documento = 1
                  AND estado = 'aprobado'
                ORDER BY fecha_emision DESC
                LIMIT 50
            """, (ruc,))
            return cur.fetchall()

    def obtener_docs_referenciados_por(self, cdc: str) -> list:
        """Devuelve NCE/NDE/NRE que referencian el CDC indicado (para mostrar en la FE)."""
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id, cdc, numero_doc, tipo_documento, estado,
                       monto_total, fecha_emision
                FROM documentos_electronicos
                WHERE cdc_doc_referenciado = %s
                ORDER BY fecha_emision
            """, (cdc,))
            return cur.fetchall()

    def obtener_por_numero_doc(self, numero_doc: int, tipo_documento: int = 1) -> Optional[dict]:
        """Devuelve el registro de un DE por su número y tipo de documento, o None si no existe."""
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, cdc, numero_doc, estado FROM documentos_electronicos "
                "WHERE numero_doc = %s AND tipo_documento = %s LIMIT 1",
                (numero_doc, tipo_documento)
            )
            return cur.fetchone()

    _FILTROS_PERIODO = {
        'hoy':    "DATE(created_at AT TIME ZONE 'America/Asuncion') = CURRENT_DATE",
        'semana': "created_at >= NOW() - INTERVAL '7 days'",
        'mes':    "DATE_TRUNC('month', created_at) = DATE_TRUNC('month', NOW())",
        'todo':   "1=1",
    }

    def listar_por_estado(self, estado: str, limite: int = 100,
                          periodo: str = 'todo') -> list:
        """
        Devuelve los DEs según su estado y período.
        Estados: 'pendiente' | 'aprobado' | 'rechazado' | 'cancelado' | 'error'
        Períodos: 'hoy' | 'semana' | 'mes' | 'todo'
        """
        filtro_fecha = self._FILTROS_PERIODO.get(periodo, '1=1')
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT id, cdc, numero_doc, tipo_documento, estado, codigo_sifen,
                       descripcion_sifen, protocolo_autorizacion,
                       ruc_receptor, razon_social_receptor,
                       monto_total, fecha_emision, fecha_envio, intentos,
                       data_json IS NOT NULL AS data_json
                FROM documentos_electronicos
                WHERE estado = %s AND {filtro_fecha}
                ORDER BY fecha_envio DESC
                LIMIT %s
            """, (estado, limite))
            return cur.fetchall()

    def listar_por_estados(self, estados: list, limite: int = 100, periodo: str = 'todo') -> list:
        """Como listar_por_estado pero acepta múltiples estados."""
        filtro_fecha = self._FILTROS_PERIODO.get(periodo, '1=1')
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT id, cdc, numero_doc, tipo_documento, estado, codigo_sifen,
                       descripcion_sifen, protocolo_autorizacion,
                       ruc_receptor, razon_social_receptor,
                       monto_total, fecha_emision, fecha_envio, intentos,
                       data_json IS NOT NULL AS data_json
                FROM documentos_electronicos
                WHERE estado = ANY(%s) AND {filtro_fecha}
                ORDER BY fecha_envio DESC
                LIMIT %s
            """, (list(estados), limite))
            return cur.fetchall()

    def listar_recientes(self, limite: int = 100, periodo: str = 'hoy') -> list:
        """Devuelve los documentos según el período indicado (por defecto: hoy)."""
        filtro_fecha = self._FILTROS_PERIODO.get(periodo, '1=1')
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT id, cdc, numero_doc, tipo_documento, estado, codigo_sifen,
                       descripcion_sifen, protocolo_autorizacion,
                       ruc_receptor, razon_social_receptor, monto_total,
                       fecha_emision, fecha_envio, intentos,
                       data_json IS NOT NULL AS data_json, origen
                FROM documentos_electronicos
                WHERE {filtro_fecha}
                ORDER BY created_at DESC
                LIMIT %s
            """, (limite,))
            return cur.fetchall()

    def buscar_por_receptor(self, termino: str, limite: int = 100) -> list:
        """Busca DEs por RUC o razón social del receptor (búsqueda parcial, sin filtro de período)."""
        patron = f'%{termino.strip()}%'
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id, cdc, numero_doc, tipo_documento, estado, codigo_sifen,
                       descripcion_sifen, protocolo_autorizacion,
                       ruc_receptor, razon_social_receptor, monto_total,
                       fecha_emision, fecha_envio, intentos,
                       data_json IS NOT NULL AS data_json, origen
                FROM documentos_electronicos
                WHERE ruc_receptor ILIKE %s OR razon_social_receptor ILIKE %s
                ORDER BY created_at DESC
                LIMIT %s
            """, (patron, patron, limite))
            return cur.fetchall()

    def proximo_numero_doc(
        self,
        establecimiento:  str = '001',
        punto_expedicion: str = '001',
        tipo_documento:   int = 1,
    ) -> int:
        """
        Devuelve el próximo número de documento disponible para el
        establecimiento/punto dado (máximo guardado + 1).
        Si no hay registros devuelve 1.
        """
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT COALESCE(MAX(numero_doc), 0) + 1
                FROM documentos_electronicos
                WHERE establecimiento   = %s
                  AND punto_expedicion  = %s
                  AND tipo_documento    = %s
            """, (establecimiento, punto_expedicion, tipo_documento))
            row = cur.fetchone()
        return row[0] if isinstance(row, tuple) else list(row.values())[0]

    def ultimo_enviado(self) -> Optional[dict]:
        """Devuelve el registro del último documento enviado (por fecha_envio)."""
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id, cdc, numero_doc, estado, codigo_sifen,
                       descripcion_sifen, protocolo_autorizacion,
                       fecha_emision, fecha_envio, intentos
                FROM documentos_electronicos
                ORDER BY fecha_envio DESC
                LIMIT 1
            """)
            return cur.fetchone()

    def resumen_estados(self, periodo: str = 'todo') -> dict:
        """Devuelve conteo de documentos por estado para el período indicado."""
        filtro_fecha = self._FILTROS_PERIODO.get(periodo, '1=1')
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT estado, COUNT(*) AS total
                FROM documentos_electronicos
                WHERE {filtro_fecha}
                GROUP BY estado
                ORDER BY estado
            """)
            rows = cur.fetchall()
        return {r['estado']: r['total'] for r in rows}

    def resumen_montos(self, periodo: str = 'todo') -> dict:
        """Devuelve la suma de monto_total por estado para el período indicado."""
        filtro_fecha = self._FILTROS_PERIODO.get(periodo, '1=1')
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT estado, COALESCE(SUM(monto_total), 0) AS monto
                FROM documentos_electronicos
                WHERE {filtro_fecha}
                GROUP BY estado
            """)
            rows = cur.fetchall()
        return {r['estado']: int(r['monto']) for r in rows}

    def obtener_para_reenvio(self, tipo_documento: int = 1, limite: int = 50) -> list:
        """
        Devuelve documentos en estado 'pendiente' o 'error' sin lote asignado,
        listos para ser consultados en SIFEN y reenviados por lote si es necesario.
        Agrupados por tipo_documento para respetar la restricción del lote.
        """
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT cdc, xml_firmado, tipo_documento, estado, codigo_sifen,
                       numero_doc, ruc_receptor, razon_social_receptor, monto_total
                FROM documentos_electronicos
                WHERE estado IN ('pendiente', 'error')
                  AND tipo_documento = %s
                  AND (protocolo_lote IS NULL OR protocolo_lote = '')
                ORDER BY fecha_emision ASC
                LIMIT %s
            """, (tipo_documento, limite))
            return cur.fetchall()

    def marcar_en_lote(self, cdcs: list, protocolo_lote: str):
        """
        Marca los CDCs como 'en_lote' con el dProtConsLote devuelto por SIFEN.
        Se llama después de recibir código 0300 en enviar_lote_directo().
        """
        if not cdcs:
            return
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE documentos_electronicos SET
                    estado         = 'en_lote',
                    protocolo_lote = %s,
                    fecha_envio    = NOW()
                WHERE cdc = ANY(%s)
            """, (protocolo_lote, list(cdcs)))
        conn.commit()
        logger.info(f"CDCs marcados en_lote — protocolo {protocolo_lote}: {len(cdcs)}")

    def obtener_cdcs_por_protocolo_lote(self, protocolo_lote: str) -> list:
        """
        Devuelve los CDCs de todos los DEs asociados a un protocolo_lote dado.
        Usado por el daemon_consultador para el fallback cuando el lote venció (0364).
        """
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT cdc, xml_firmado
                FROM documentos_electronicos
                WHERE protocolo_lote = %s
                  AND estado = 'en_lote'
            """, (protocolo_lote,))
            rows = cur.fetchall()
        return [{'cdc': r[0], 'xml_firmado': r[1]} for r in rows]

    def obtener_lotes_para_consultar(self) -> list:
        """
        Devuelve los protocolo_lote distintos en estado 'en_lote' cuyo
        fecha_envio tiene al menos 10 minutos de antigüedad.
        Listo para que el daemon_consultador llame consultar_lote_directo().
        """
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT protocolo_lote
                FROM documentos_electronicos
                WHERE estado = 'en_lote'
                  AND protocolo_lote IS NOT NULL
                  AND protocolo_lote != ''
                  AND fecha_envio <= NOW() - INTERVAL '10 minutes'
                ORDER BY protocolo_lote
            """)
            return [r[0] for r in cur.fetchall()]

    def resumen_por_tipo(self, periodo: str = 'todo') -> dict:
        """Devuelve conteo de documentos aprobados por tipo para el período indicado."""
        filtro_fecha = self._FILTROS_PERIODO.get(periodo, '1=1')
        conn = self.db.conectar()
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT tipo_documento, COUNT(*) AS total
                FROM documentos_electronicos
                WHERE estado = 'aprobado' AND {filtro_fecha}
                GROUP BY tipo_documento
                ORDER BY tipo_documento
            """)
            rows = cur.fetchall()
        return {r['tipo_documento']: r['total'] for r in rows}


# ─────────────────────────────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────────────────────────────

def _codigo_a_estado(codigo: str) -> str:
    """
    Mapea código de respuesta de envío al estado del DE.

    0260 / 1001  → aprobado
    Código SIFEN numérico (0160, 1103, etc.) → rechazado  (SIFEN procesó y rechazó)
    ERR / vacío / desconocido               → error       (no sabemos qué tiene SIFEN)
    """
    if codigo in ('0260', '1001'):
        return 'aprobado'
    if codigo and codigo.isdigit():
        return 'rechazado'
    return 'error'


def _codigo_consulta_a_estado(codigo: str) -> str:
    """Mapea código de respuesta de consulta al estado del DE."""
    return {
        '0422': 'aprobado',
        '0420': 'rechazado',
    }.get(codigo, 'rechazado')
