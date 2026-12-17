# ==========================================
# 🗺️ MAPA CENTRAL DE BASE DE DATOS (SUPABASE)
# ==========================================
# ÚNICO PUNTO DE VERDAD:
# Si algún día renombras una tabla o columna en Supabase, cambia SOLO
# el texto entre comillas a la derecha del "=" en este archivo.
# No hace falta modificar la lógica de los módulos.


def cols(*nombres) -> str:
    """Une nombres de columnas para usarlos de forma segura en .select() de Supabase."""
    return ", ".join(nombres)


class Tablas:
    DERECHOS = "GestionDerechos"
    EQUIVALENCIA_DERECHOS = "EquivalenciaDerechos"
    OPERACIONES_CORP = "OperacionesCorporativas"
    COMPRA_VENTA = "MovimientosCompraVenta"
    EMPRESAS = "Empresas"
    DIVIDENDOS = "MovimientosDividendos"
    INFORME_ING = "informefiscaling"
    INFORME_AEAT = "informefiscalaeat"


class ColDerechos:
    ID = "id"
    CREATED_AT = "created_at"
    EMPRESA = "empresa"
    ISIN_MATRIZ = "isin_matriz"
    ISIN_DERECHO = "isin_derecho"
    NOMBRE_AMPLIACION = "nombre_ampliacion"
    ESTADO = "estado"
    FECHA_COMPRA = "fecha_compra_der"
    NUM_DERECHOS = "num_derechos_comprados"
    IMPORTE_OP = "importe_operacion"
    COMISION = "comision"
    GASTOS = "gastos"
    COSTE_TOTAL = "coste_comprados"
    PROPORCION_CANJE = "proporcion_canje"
    DERECHOS_GRATIS = "derechos_gratis"
    ACCIONES_GRATIS = "acciones_gratis"
    ACCIONES_REDONDEO = "acciones_redondeo"
    ACCIONES_OBTENIDAS = "acciones_obtenidas"
    FECHA_ENTREGA = "fecha_entrega"
    DERECHOS_VENDIDOS = "derechos_vendidos"
    IMPORTE_VENTA_DER = "importe_venta_der"
    NOTAS = "notas"


class ColCompraVenta:
    ID = "id"
    CREATED_AT = "created_at"
    ISIN = "ISIN"
    TITULOS = "Titulos"
    TIPO_OPERACION = "TipoOperacion"
    PRECIO = "Precio"
    IMPORTE_OP = "ImporteOperacion"
    COMISION = "Comision"
    GASTOS = "Gastos"
    TOTAL_COMISION = "TotalComision"
    IMPORTE_TOTAL = "ImporteTotal"
    FECHA_EJECUCION = "FechaEjecucion"
    COMISION_CAMBIO = "ComisionCambioDivisa"


class ColEmpresas:
    ID = "id"
    ISIN = "ISIN"
    NOMBRE_ING = "NombreING"
    NOMBRE_HACIENDA = "NombreHacienda"
    PAIS = "Pais"
    SECTOR = "Sector"
    SUBSECTOR = "Subsector"
    CAPITALIZACION = "Capitalizacion"
    TICKER = "Ticker"
    TICKER_YAHOO = "TickerYahoo"
    MONEDA = "MonedaCotizacion"


class ColEquivalenciaDerechos:
    ID = "id"
    CREATED_AT = "created_at"
    FECHA_LIBERACION = "fecha_liberacion"
    EMPRESA = "empresa"
    NOMBRE_AMPLIACION = "nombre_ampliacion"
    DERECHOS_GRATIS = "derechos_gratis"
    DERECHOS_POR_ACCION = "derechos_por_accion"
    NOTAS = "notas"


class ColOperacionesCorp:
    ID = "id"
    CREATED_AT = "created_at"
    FECHA_EFECTIVA = "fecha_efectiva"
    TIPO = "tipo"
    EMPRESA = "empresa"
    ISIN_ORIGEN = "isin_origen"
    ISIN_DESTINO = "isin_destino"
    RATIO_NUEVO = "ratio_nuevo"
    RATIO_ANTIGUO = "ratio_antiguo"
    PCT_COSTE = "pct_coste"
    NOTAS = "notas"
