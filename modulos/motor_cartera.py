import concurrent.futures
from datetime import datetime, timedelta
import math
import os
import re
import sys
import pandas as pd
import streamlit as st
import yfinance as yf

# Asegura que la carpeta raíz del proyecto esté en sys.path en Streamlit Cloud
_ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from schema_db import (
    Tablas,
    ColCompraVenta as CV,
    ColEmpresas as E,
    ColEquivalenciaDerechos as EQ,
    ColOperacionesCorp as OC,
)
from utils import get_supabase


def _leer_tabla_completa(supabase, nombre_tabla: str, columnas: str = "*", lote: int = 1000) -> list:
    """Descarga todos los registros de una tabla de Supabase paginando de 1000 en 1000."""
    acumulado = []
    inicio = 0
    while True:
        res = supabase.table(nombre_tabla).select(columnas).range(inicio, inicio + lote - 1).execute()
        datos = res.data or []
        acumulado.extend(datos)
        if len(datos) < lote:
            break
        inicio += lote
    return acumulado


def _clasificar_tipo_operacion(tipo_raw: str, importe_total: float) -> str:
    """
    Normaliza el TipoOperacion en una de 3 categorías:
      - 'LIBERADA' : Acciones totalmente liberadas a coste 0 (AL en AEAT)
      - 'VENTA'    : Transmisión / venta de títulos
      - 'COMPRA'   : Compra normal, derechos scrip (AD), DRIP con coste, etc.
    """
    t = str(tipo_raw or "").strip().lower()
    if any(k in t for k in ["venta", "sell", "transmisi"]):
        return "VENTA"
    if any(k in t for k in ["liberada", "gratis", "gratuita"]) or t in ["al", "scrip liberado"]:
        return "LIBERADA"
    if "suscrip" in t and abs(importe_total) < 0.005:
        return "LIBERADA"
    return "COMPRA"


def _modo_redondeo_spinoff(op: dict) -> str:
    """
    Determina cómo redondear el total de acciones recibidas en un SPINOFF:
      - 'none'  (por defecto: respeta el cálculo exacto para no alterar spin-offs ya validados)
      - 'floor' (cash in lieu / truncado al entero inferior)
      - 'ceil'  (si en notas se indica REDONDEO=CEIL o CEIL)
      - 'round' (si en notas se indica REDONDEO=ROUND)
    """
    notas = str(op.get(OC.NOTAS) or "").upper()
    m = re.search(r"REDONDEO\s*=\s*(NONE|FLOOR|CEIL|ROUND)", notas)
    if m:
        return m.group(1).lower()
    if "CEIL" in notas:
        return "ceil"
    if "ROUND" in notas:
        return "round"
    if "FLOOR" in notas:
        return "floor"

    isin_dst = str(op.get(OC.ISIN_DESTINO) or "").strip().upper()
    empresa = str(op.get(OC.EMPRESA) or "").strip().upper()
    # NLOP (W.P. Carey) y Solventum (3M): redondeo al alza para cuadrar títulos recibidos
    if isin_dst in ("US64110Y1082", "US83444M1018") or any(
        k in notas or k in empresa for k in ("NLOP", "SOLVENTUM")
    ):
        return "ceil"
    return "none"


@st.cache_data(ttl=900, show_spinner=False)
def obtener_cotizaciones_y_divisas(tickers_tuple: tuple, monedas_extra_tuple: tuple = ()):
    """
    Descarga en paralelo el precio actual, cierre anterior y divisa real de cada ticker
    desde Yahoo Finance, junto con los tipos de cambio necesarios a EUR.
    Cacheado 15 minutos (900 s) para una navegación instantánea.
    """
    tickers_unicos = sorted({str(t).strip() for t in tickers_tuple if t and str(t).strip()})
    cotizaciones = {}

    def _fetch_uno(ticker: str):
        try:
            tk = yf.Ticker(ticker)
            precio = None
            cierre_ant = None
            moneda = None

            # 1) Intento rápido vía fast_info
            try:
                fi = tk.fast_info
                precio = fi.get("lastPrice") or fi.get("last_price") or fi.get("regularMarketPrice")
                cierre_ant = fi.get("previousClose") or fi.get("previous_close")
                moneda = fi.get("currency")
            except Exception:
                pass

            # 2) Fallback seguro vía histórico de 5 días
            if not precio or pd.isna(precio) or float(precio) <= 0:
                hist = tk.history(period="5d")
                if not hist.empty and "Close" in hist.columns:
                    cierres = hist["Close"].dropna()
                    if len(cierres) >= 1:
                        precio = float(cierres.iloc[-1])
                        cierre_ant = float(cierres.iloc[-2]) if len(cierres) >= 2 else precio

            if not precio or pd.isna(precio) or float(precio) <= 0:
                return ticker, None

            precio = float(precio)
            cierre_ant = float(cierre_ant) if cierre_ant and not pd.isna(cierre_ant) and float(cierre_ant) > 0 else precio
            moneda_str = str(moneda or "").strip()

            # En Londres (Yahoo Finance), muchas acciones cotizan en peniques (GBp / GBX)
            if moneda_str in ("GBp", "GBX"):
                precio = precio / 100.0
                cierre_ant = cierre_ant / 100.0
                moneda_str = "GBP"
            else:
                moneda_str = moneda_str.upper()

            var_dia_pct = ((precio - cierre_ant) / cierre_ant) * 100.0 if cierre_ant > 0 else 0.0
            return ticker, {
                "precio": precio,
                "cierre_ant": cierre_ant,
                "moneda": moneda_str,
                "var_dia_pct": var_dia_pct,
            }
        except Exception:
            return ticker, None

    if tickers_unicos:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            for tk_name, data in executor.map(_fetch_uno, tickers_unicos):
                if data:
                    cotizaciones[tk_name] = data

    # Recopilamos todas las divisas distintas de EUR para descargar su tipo de cambio
    divisas_necesarias = set()
    for info in cotizaciones.values():
        m = info.get("moneda", "")
        if m and m != "EUR":
            divisas_necesarias.add(m)
    for m_ext in monedas_extra_tuple:
        m_clean = str(m_ext or "").strip().upper()
        if m_clean in ("GBP", "GBX"):
            m_clean = "GBP"
        if m_clean and m_clean != "EUR":
            divisas_necesarias.add(m_clean)

    fx_a_eur = {"EUR": 1.0}

    def _fetch_fx(divisa: str):
        for par, invertir in [(f"{divisa}EUR=X", False), (f"EUR{divisa}=X", True)]:
            try:
                hist = yf.Ticker(par).history(period="5d")
                if not hist.empty and "Close" in hist.columns:
                    cierres = hist["Close"].dropna()
                    if len(cierres) >= 1:
                        val = float(cierres.iloc[-1])
                        if val > 0:
                            return divisa, (1.0 / val if invertir else val)
            except Exception:
                continue
        return divisa, None

    if divisas_necesarias:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
            for div, tasa in executor.map(_fetch_fx, sorted(divisas_necesarias)):
                if tasa:
                    fx_a_eur[div] = tasa

    return cotizaciones, fx_a_eur, datetime.now().strftime("%H:%M:%S")


@st.cache_data(ttl=3600, show_spinner=False)
def obtener_metricas_dividendos_5y(tickers_tuple: tuple):
    """
    Descarga en paralelo desde Yahoo Finance el dividendo anual estimado por acción
    (dividendRate / suma últimos 12 meses) y el crecimiento compuesto 5Y (CAGR)
    de cada ticker. Cacheado 1 hora (3600 s).
    """
    tickers_unicos = sorted({str(t).strip() for t in tickers_tuple if t and str(t).strip() and t != "—"})
    resultado = {}

    def _fetch_div_5y(ticker: str):
        try:
            tk = yf.Ticker(ticker)
            divs = tk.dividends
            if divs is None or divs.empty:
                return ticker, {"div_anual_accion": 0.0, "cagr_5y": None, "moneda": None}

            idx = pd.to_datetime(divs.index).tz_localize(None)
            s_divs = pd.Series(divs.values, index=idx).sort_index()

            ahora = pd.Timestamp.now().tz_localize(None)
            hace_1y = ahora - pd.Timedelta(days=365)
            hace_5y = ahora - pd.Timedelta(days=365 * 5)
            hace_6y = ahora - pd.Timedelta(days=365 * 6)

            div_12m = float(s_divs[s_divs.index >= hace_1y].sum())
            div_hace_5y = float(s_divs[(s_divs.index >= hace_6y) & (s_divs.index < hace_5y)].sum())

            cagr_5y = None
            if div_12m > 0 and div_hace_5y > 0:
                cagr_5y = ((div_12m / div_hace_5y) ** (1.0 / 5.0) - 1.0) * 100.0

            moneda = None
            div_rate = None
            try:
                fi = tk.fast_info
                moneda = fi.get("currency")
            except Exception:
                pass
            if div_12m <= 0:
                try:
                    info = tk.info or {}
                    div_rate = info.get("dividendRate")
                    if not moneda:
                        moneda = info.get("currency")
                except Exception:
                    pass

            div_anual = float(div_rate) if (div_rate and div_rate > 0) else div_12m
            moneda_str = str(moneda or "").strip()
            if moneda_str in ("GBp", "GBX"):
                div_anual = div_anual / 100.0
                moneda_str = "GBP"
            else:
                moneda_str = moneda_str.upper()

            return ticker, {
                "div_anual_accion": round(div_anual, 4),
                "cagr_5y": round(cagr_5y, 2) if cagr_5y is not None else None,
                "moneda": moneda_str,
            }
        except Exception:
            return ticker, {"div_anual_accion": 0.0, "cagr_5y": None, "moneda": None}

    if tickers_unicos:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            for tk_name, data in executor.map(_fetch_div_5y, tickers_unicos):
                resultado[tk_name] = data

    return resultado


def _formatear_ratio_derechos(valor: float) -> str:
    """Formatea 20.0 -> '20' y 2.75 -> '2,75' para mostrar equivalencias limpias."""
    if abs(valor - round(valor)) < 1e-6:
        return str(int(round(valor)))
    return f"{valor:.4f}".rstrip("0").rstrip(".").replace(".", ",")


def obtener_equivalencia_derechos():
    """
    Descarga la tabla independiente EquivalenciaDerechos desde Supabase con la fecha de
    liberación de derechos, empresa, nombre de ampliación, derechos gratis recibidos
    y derechos por 1 acción (admitiendo enteros y decimales como 2,75).
    Devuelve (df_equivalencias, error_msg).
    """
    try:
        supabase = get_supabase()
        datos = _leer_tabla_completa(supabase, Tablas.EQUIVALENCIA_DERECHOS)
    except Exception as e:
        return pd.DataFrame(), str(e)

    if not datos:
        return pd.DataFrame(), None

    filas = []
    for r in datos:
        fecha_lib = str(r.get(EQ.FECHA_LIBERACION) or "").strip()
        empresa = str(r.get(EQ.EMPRESA) or "").strip().upper()
        ampliacion = str(r.get(EQ.NOMBRE_AMPLIACION) or "").strip()
        der_gratis = int(r.get(EQ.DERECHOS_GRATIS) or 0)
        der_x_acc = round(float(r.get(EQ.DERECHOS_POR_ACCION) or 0.0), 4)
        notas = str(r.get(EQ.NOTAS) or "").strip()
        anio = fecha_lib[:4] if len(fecha_lib) >= 4 and fecha_lib[:4].isdigit() else "Sin año"
        ratio_txt = _formatear_ratio_derechos(der_x_acc) if der_x_acc > 0 else "—"

        filas.append(
            {
                "ID": int(r.get(EQ.ID) or 0),
                "Fecha Liberación": fecha_lib,
                "Año": anio,
                "Empresa": empresa,
                "Ampliación": ampliacion,
                "Derechos Gratis": der_gratis,
                "Derechos / 1 Acción": der_x_acc,
                "Equivalencia": f"{ratio_txt} derechos = 1 acción" if der_x_acc > 0 else "—",
                "Notas": notas,
            }
        )

    df_eq = pd.DataFrame(filas)
    df_eq = df_eq.sort_values(by=["Fecha Liberación", "ID"], ascending=[False, False]).reset_index(drop=True)
    return df_eq, None


def calcular_cartera_completa(cargar_cotizaciones: bool = True):
    """
    Lee MovimientosCompraVenta, Empresas y MovimientosDividendos desde Supabase,
    ejecuta el motor FIFO + Scrips Liberados (AL) + OperacionesCorporativas y devuelve:
      - df_posiciones: Cartera activa (títulos > 0) enriquecida con precios y dividendos
      - df_lotes: Detalle de cada lote FIFO abierto (útil para auditoría y control fiscal)
      - df_ventas: Historial de ventas realizadas con plusvalía/minusvalía FIFO
      - meta: Diccionario con tipos de cambio, hora actualización, avisos y tipos detectados
    """
    supabase = get_supabase()

    movs_data = _leer_tabla_completa(supabase, Tablas.COMPRA_VENTA)
    emp_data = _leer_tabla_completa(supabase, Tablas.EMPRESAS)
    try:
        divs_data = _leer_tabla_completa(
            supabase,
            Tablas.DIVIDENDOS,
            "fecha, isin, empresa, bruto_ing, neto_ing, ejercicio_fiscal",
        )
    except Exception:
        divs_data = []
    try:
        ops_corp_data = _leer_tabla_completa(supabase, Tablas.OPERACIONES_CORP)
    except Exception:
        ops_corp_data = []

    meta = {
        "fx_a_eur": {"EUR": 1.0},
        "hora_precios": None,
        "avisos": [],
        "sin_ticker": [],
        "tipos_operacion_detectados": [],
        "total_movimientos": len(movs_data),
    }

    if not movs_data:
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), meta

    # 1. Mapa de Empresas por ISIN y por NombreING
    mapa_emp_isin = {}
    mapa_nom_a_isin = {}
    for row in emp_data:
        isin_e = str(row.get(E.ISIN) or "").strip().upper()
        nom_e = str(row.get(E.NOMBRE_ING) or "").strip().upper()
        if isin_e:
            mapa_emp_isin[isin_e] = row
            if nom_e:
                mapa_nom_a_isin[nom_e] = isin_e

    # 2. Preparación y ordenación cronológica de movimientos
    df_movs = pd.DataFrame(movs_data)
    df_movs["_isin"] = df_movs[CV.ISIN].fillna("").astype(str).str.strip().str.upper()
    df_movs["_fecha_dt"] = pd.to_datetime(df_movs[CV.FECHA_EJECUCION], errors="coerce")
    df_movs["_titulos"] = pd.to_numeric(df_movs[CV.TITULOS], errors="coerce").fillna(0.0).abs()
    df_movs["_imp_total"] = pd.to_numeric(df_movs[CV.IMPORTE_TOTAL], errors="coerce").fillna(0.0).abs()
    df_movs["_imp_op"] = pd.to_numeric(df_movs[CV.IMPORTE_OP], errors="coerce").fillna(0.0).abs()
    df_movs["_tot_com"] = pd.to_numeric(df_movs[CV.TOTAL_COMISION], errors="coerce").fillna(0.0).abs()
    df_movs["_tipo_raw"] = df_movs[CV.TIPO_OPERACION].fillna("Compra").astype(str).str.strip()
    df_movs["_id_ord"] = (
        pd.to_numeric(df_movs[CV.ID], errors="coerce").fillna(0)
        if CV.ID in df_movs.columns
        else range(len(df_movs))
    )

    meta["tipos_operacion_detectados"] = sorted(df_movs["_tipo_raw"].unique().tolist())

    df_movs["_categoria"] = df_movs.apply(
        lambda r: _clasificar_tipo_operacion(r["_tipo_raw"], r["_imp_total"]), axis=1
    )

    prioridad_cat = {"LIBERADA": 0, "COMPRA": 1, "VENTA": 2}
    df_movs["_prioridad"] = df_movs["_categoria"].map(prioridad_cat).fillna(1)
    df_movs = df_movs.sort_values(by=["_fecha_dt", "_prioridad", "_id_ord"], ascending=[True, True, True])

    # 3. Motor FIFO + OperacionesCorporativas en una única línea temporal cronológica
    lotes_por_isin = {}
    ventas_realizadas = []
    EPS = 1e-5

    def _aplicar_op_corp(op: dict):
        """Aplica una operación corporativa (SPINOFF, SPLIT, CONTRASPLIT, CANJE) sobre los lotes abiertos hasta su fecha."""
        fecha_ef = str(op.get(OC.FECHA_EFECTIVA) or "").strip()
        tipo_op_c = str(op.get(OC.TIPO) or "CANJE").strip().upper()
        isin_ori = str(op.get(OC.ISIN_ORIGEN) or "").strip().upper()
        isin_dst = str(op.get(OC.ISIN_DESTINO) or isin_ori).strip().upper()
        try:
            r_nuevo = float(op.get(OC.RATIO_NUEVO) or 1.0)
            r_ant = float(op.get(OC.RATIO_ANTIGUO) or 1.0)
            pct_coste = float(op.get(OC.PCT_COSTE) if op.get(OC.PCT_COSTE) is not None else 100.0)
        except Exception:
            return

        if not isin_ori or r_ant <= 0 or r_nuevo <= 0:
            return

        factor = r_nuevo / r_ant
        lotes_ori = lotes_por_isin.get(isin_ori, [])
        if not lotes_ori:
            return

        nuevos_ori = []
        nuevos_dst = []
        for lt in lotes_ori:
            f_lt = str(lt.get("fecha") or "").strip()
            if fecha_ef and f_lt >= fecha_ef:
                nuevos_ori.append(lt)
                continue

            if tipo_op_c == "SPINOFF":
                frac_dst = max(0.0, min(1.0, pct_coste / 100.0))
                frac_ori = 1.0 - frac_dst
                coste_orig = float(lt.get("coste_total") or 0.0)
                tit_orig = float(lt.get("titulos") or 0.0)

                lt_ori = dict(lt)
                lt_ori["coste_total"] = coste_orig * frac_ori
                nuevos_ori.append(lt_ori)

                nuevos_dst.append(
                    {
                        "fecha": lt.get("fecha"),
                        "titulos": tit_orig * factor,
                        "coste_total": coste_orig * frac_dst,
                        "origen": f"{lt.get('origen', '')} [SPINOFF]",
                    }
                )
            else:
                lt_conv = dict(lt)
                lt_conv["titulos"] = float(lt.get("titulos") or 0.0) * factor
                lt_conv["origen"] = f"{lt.get('origen', '')} [{tipo_op_c}]"
                if isin_dst == isin_ori:
                    nuevos_ori.append(lt_conv)
                else:
                    nuevos_dst.append(lt_conv)

        # En SPINOFF solo ajustamos si se solicita explícitamente en Notas o en el caso de NLOP
        if tipo_op_c == "SPINOFF" and nuevos_dst:
            total_dst = sum(lt["titulos"] for lt in nuevos_dst)
            modo_red = _modo_redondeo_spinoff(op)
            total_obj = None
            if modo_red == "ceil":
                total_obj = math.ceil(total_dst - 1e-9)
            elif modo_red == "round":
                total_obj = round(total_dst)
            elif modo_red == "floor":
                total_obj = math.floor(total_dst + 1e-9)

            if total_obj is not None and total_dst > 0 and abs(total_obj - total_dst) > 1e-9:
                factor_ajuste = total_obj / total_dst
                for lt in nuevos_dst:
                    lt["titulos"] *= factor_ajuste
        elif tipo_op_c == "CONTRASPLIT":
            lotes_cs = nuevos_ori if isin_dst == isin_ori else nuevos_dst
            if lotes_cs:
                total_cs = sum(lt["titulos"] for lt in lotes_cs)
                total_round = round(total_cs)
                if total_cs > 0 and total_round != total_cs:
                    factor_ajuste = total_round / total_cs
                    for lt in lotes_cs:
                        lt["titulos"] *= factor_ajuste

        lotes_por_isin[isin_ori] = nuevos_ori
        if nuevos_dst:
            lotes_por_isin.setdefault(isin_dst, []).extend(nuevos_dst)

    # Preparamos las OperacionesCorporativas ordenadas cronológicamente
    ops_ord = (
        sorted(ops_corp_data, key=lambda x: str(x.get(OC.FECHA_EFECTIVA) or ""))
        if ops_corp_data
        else []
    )
    idx_op = 0

    for _, row in df_movs.iterrows():
        fecha_str = (
            row["_fecha_dt"].strftime("%Y-%m-%d")
            if pd.notna(row["_fecha_dt"])
            else str(row.get(CV.FECHA_EJECUCION) or "")
        )

        # Antes de procesar el movimiento, aplicamos cualquier operación corporativa
        # cuya fecha efectiva sea anterior o igual a la fecha de este movimiento.
        while idx_op < len(ops_ord):
            f_ef_op = str(ops_ord[idx_op].get(OC.FECHA_EFECTIVA) or "").strip()
            if f_ef_op and fecha_str and f_ef_op <= fecha_str:
                _aplicar_op_corp(ops_ord[idx_op])
                idx_op += 1
            else:
                break

        isin = row["_isin"]
        if not isin or row["_titulos"] <= EPS:
            continue

        cat = row["_categoria"]
        titulos = float(row["_titulos"])
        imp_total = float(row["_imp_total"])
        tipo_raw = row["_tipo_raw"]

        emp_info = mapa_emp_isin.get(isin, {})
        nombre_emp = str(emp_info.get(E.NOMBRE_ING) or isin).strip()

        if isin not in lotes_por_isin:
            lotes_por_isin[isin] = []

        if cat == "COMPRA":
            coste = imp_total if imp_total > 0 else round(float(row["_imp_op"]) + float(row["_tot_com"]), 2)
            lotes_por_isin[isin].append(
                {
                    "fecha": fecha_str,
                    "titulos": titulos,
                    "coste_total": coste,
                    "origen": tipo_raw,
                }
            )

        elif cat == "LIBERADA":
            lotes_abiertos = [lt for lt in lotes_por_isin[isin] if lt["titulos"] > EPS]
            total_previo = sum(lt["titulos"] for lt in lotes_abiertos)
            if total_previo > EPS:
                for lt in lotes_abiertos:
                    peso = lt["titulos"] / total_previo
                    lt["titulos"] += titulos * peso
            else:
                lotes_por_isin[isin].append(
                    {
                        "fecha": fecha_str,
                        "titulos": titulos,
                        "coste_total": 0.0,
                        "origen": tipo_raw,
                    }
                )
                meta["avisos"].append(
                    f"Suscripción liberada de {nombre_emp} ({fecha_str}) sin compras previas registradas: añadida como lote a 0,00 €."
                )

        elif cat == "VENTA":
            valor_transmision = imp_total if imp_total > 0 else max(0.0, float(row["_imp_op"]) - float(row["_tot_com"]))
            restante_vender = titulos
            coste_adq_consumido = 0.0

            for lt in lotes_por_isin[isin]:
                if restante_vender <= EPS:
                    break
                if lt["titulos"] <= EPS:
                    continue

                if lt["titulos"] <= restante_vender + EPS:
                    coste_adq_consumido += lt["coste_total"]
                    restante_vender -= lt["titulos"]
                    lt["titulos"] = 0.0
                    lt["coste_total"] = 0.0
                else:
                    proporcion = restante_vender / lt["titulos"]
                    coste_parte = lt["coste_total"] * proporcion
                    coste_adq_consumido += coste_parte
                    lt["titulos"] -= restante_vender
                    lt["coste_total"] -= coste_parte
                    restante_vender = 0.0

            lotes_por_isin[isin] = [lt for lt in lotes_por_isin[isin] if lt["titulos"] > EPS]

            if restante_vender > 0.01:
                meta["avisos"].append(
                    f"Venta de {nombre_emp} ({fecha_str}): faltan {restante_vender:.2f} títulos en compras previas para cuadrar el FIFO."
                )

            plusvalia = valor_transmision - coste_adq_consumido
            pct_plus = (plusvalia / coste_adq_consumido * 100.0) if coste_adq_consumido > 0 else 0.0

            ventas_realizadas.append(
                {
                    "Fecha Venta": fecha_str,
                    "Empresa": nombre_emp,
                    "ISIN": isin,
                    "Títulos Vendidos": round(titulos, 4),
                    "Coste Adq. FIFO (€)": round(coste_adq_consumido, 2),
                    "Valor Transmisión (€)": round(valor_transmision, 2),
                    "Plusvalía Realizada (€)": round(plusvalia, 2),
                    "Rentabilidad (%)": round(pct_plus, 2),
                }
            )

    # 3b. Aplicamos las OperacionesCorporativas restantes (posteriores al último movimiento)
    while idx_op < len(ops_ord):
        _aplicar_op_corp(ops_ord[idx_op])
        idx_op += 1

    # 4. Agregación de dividendos históricos y últimos 12 meses (TTM) por ISIN
    divs_hist_neto = {}
    divs_hist_bruto = {}
    divs_12m_bruto = {}
    hace_12m = datetime.now() - timedelta(days=365)

    if divs_data:
        for d in divs_data:
            isin_d = str(d.get("isin") or "").strip().upper()
            if not isin_d:
                emp_d = str(d.get("empresa") or "").strip().upper()
                isin_d = mapa_nom_a_isin.get(emp_d, "")
            if not isin_d:
                continue

            bruto = float(d.get("bruto_ing") or 0.0)
            neto = float(d.get("neto_ing") or 0.0)
            divs_hist_bruto[isin_d] = divs_hist_bruto.get(isin_d, 0.0) + bruto
            divs_hist_neto[isin_d] = divs_hist_neto.get(isin_d, 0.0) + neto

            try:
                f_d = pd.to_datetime(d.get("fecha"), errors="coerce")
                if pd.notna(f_d) and f_d.to_pydatetime().replace(tzinfo=None) >= hace_12m:
                    divs_12m_bruto[isin_d] = divs_12m_bruto.get(isin_d, 0.0) + bruto
            except Exception:
                pass

    # 5. Consolidamos posiciones abiertas y lotes abiertos
    posiciones_por_empresa = {}
    filas_lotes = []
    tickers_a_consultar = []
    monedas_extra = []

    for isin, lotes in lotes_por_isin.items():
        lotes_vivos = [lt for lt in lotes if lt["titulos"] > EPS]
        if not lotes_vivos:
            continue

        tot_tit = sum(lt["titulos"] for lt in lotes_vivos)
        tot_coste = sum(lt["coste_total"] for lt in lotes_vivos)
        if tot_tit <= EPS:
            continue

        emp_info = mapa_emp_isin.get(isin, {})
        nombre_emp = str(emp_info.get(E.NOMBRE_ING) or isin).strip()
        pais = str(emp_info.get(E.PAIS) or "Desconocido").strip()
        sector = str(emp_info.get(E.SECTOR) or "Sin clasificar").strip()
        subsector = str(emp_info.get(E.SUBSECTOR) or "Sin clasificar").strip()
        ticker_y = str(emp_info.get(E.TICKER_YAHOO) or emp_info.get(E.TICKER) or "").strip()
        moneda_db = str(emp_info.get(E.MONEDA) or "EUR").strip().upper()

        if isin.startswith("ES06"):
            meta["avisos"].append(
                f"Posición con ISIN temporal de derecho ({isin} - {nombre_emp}): conviene actualizarlo al ISIN matriz en MovimientosCompraVenta."
            )

        if ticker_y:
            tickers_a_consultar.append(ticker_y)
        else:
            meta["sin_ticker"].append(f"{nombre_emp} ({isin})")

        if moneda_db and moneda_db != "EUR":
            monedas_extra.append(moneda_db)

        for lt in lotes_vivos:
            pm_lote = lt["coste_total"] / lt["titulos"] if lt["titulos"] > 0 else 0.0
            filas_lotes.append(
                {
                    "Empresa": nombre_emp,
                    "ISIN": isin,
                    "Fecha Lote": lt["fecha"],
                    "Origen": lt["origen"],
                    "Títulos": round(lt["titulos"], 4),
                    "Precio Medio Lote (€)": round(pm_lote, 4),
                    "Coste Lote (€)": round(lt["coste_total"], 2),
                }
            )

        clave_emp = nombre_emp.upper()
        if clave_emp not in posiciones_por_empresa:
            posiciones_por_empresa[clave_emp] = {
                "Empresa": nombre_emp,
                "ISIN": isin,
                "TickerYahoo": ticker_y,
                "País": pais,
                "Sector": sector,
                "Subsector": subsector,
                "Moneda_DB": moneda_db,
                "Títulos": tot_tit,
                "Invertido (€)": tot_coste,
                "Div. Netos Cobrados (€)": divs_hist_neto.get(isin, 0.0),
                "Div. Brutos Cobrados (€)": divs_hist_bruto.get(isin, 0.0),
                "Div. 12m Bruto (€)": divs_12m_bruto.get(isin, 0.0),
            }
        else:
            acc = posiciones_por_empresa[clave_emp]
            acc["Títulos"] += tot_tit
            acc["Invertido (€)"] += tot_coste
            acc["Div. Netos Cobrados (€)"] += divs_hist_neto.get(isin, 0.0)
            acc["Div. Brutos Cobrados (€)"] += divs_hist_bruto.get(isin, 0.0)
            acc["Div. 12m Bruto (€)"] += divs_12m_bruto.get(isin, 0.0)
            if not acc["TickerYahoo"] and ticker_y:
                acc["TickerYahoo"] = ticker_y
            if isin not in acc["ISIN"]:
                acc["ISIN"] = f"{acc['ISIN']} / {isin}"

    posiciones_base = []
    for p in posiciones_por_empresa.values():
        p["Títulos"] = round(p["Títulos"], 4)
        p["Invertido (€)"] = round(p["Invertido (€)"], 2)
        p["Precio Medio (€)"] = round(p["Invertido (€)"] / p["Títulos"], 4) if p["Títulos"] > 0 else 0.0
        p["Div. Netos Cobrados (€)"] = round(p["Div. Netos Cobrados (€)"], 2)
        p["Div. Brutos Cobrados (€)"] = round(p["Div. Brutos Cobrados (€)"], 2)
        p["Div. 12m Bruto (€)"] = round(p["Div. 12m Bruto (€)"], 2)
        posiciones_base.append(p)

    # 6. Descarga de cotizaciones en vivo y tipos de cambio (con caché de 15 min)
    cotizaciones, fx_a_eur, hora_precios = ({}, {"EUR": 1.0}, None)
    if cargar_cotizaciones and tickers_a_consultar:
        cotizaciones, fx_a_eur, hora_precios = obtener_cotizaciones_y_divisas(
            tuple(tickers_a_consultar), tuple(monedas_extra)
        )
        meta["fx_a_eur"] = fx_a_eur
        meta["hora_precios"] = hora_precios

    # 7. Enriquecemos posiciones con valoración de mercado en EUR
    filas_posiciones = []
    for p in posiciones_base:
        tk = p["TickerYahoo"]
        quote = cotizaciones.get(tk) if tk else None

        if quote:
            precio_orig = quote["precio"]
            cierre_ant_orig = quote["cierre_ant"]
            moneda_real = quote["moneda"] or p["Moneda_DB"] or "EUR"
            tasa_fx = fx_a_eur.get(moneda_real, 1.0)
            precio_eur = precio_orig * tasa_fx
            cierre_ant_eur = cierre_ant_orig * tasa_fx
            valor_actual = p["Títulos"] * precio_eur
            valor_ayer = p["Títulos"] * cierre_ant_eur
            var_hoy_eur = valor_actual - valor_ayer
            var_hoy_pct = quote["var_dia_pct"]
            estado_precio = "OK"
        else:
            precio_orig = p["Precio Medio (€)"]
            moneda_real = p["Moneda_DB"] or "EUR"
            precio_eur = p["Precio Medio (€)"]
            valor_actual = p["Invertido (€)"]
            var_hoy_eur = 0.0
            var_hoy_pct = 0.0
            estado_precio = "Sin precio"

        plusvalia_eur = valor_actual - p["Invertido (€)"]
        plusvalia_pct = (plusvalia_eur / p["Invertido (€)"] * 100.0) if p["Invertido (€)"] > 0 else 0.0
        rent_total_eur = plusvalia_eur + p["Div. Netos Cobrados (€)"]
        rent_total_pct = (rent_total_eur / p["Invertido (€)"] * 100.0) if p["Invertido (€)"] > 0 else 0.0
        yoc_12m = (p["Div. 12m Bruto (€)"] / p["Invertido (€)"] * 100.0) if p["Invertido (€)"] > 0 else 0.0

        filas_posiciones.append(
            {
                "Empresa": p["Empresa"],
                "ISIN": p["ISIN"],
                "Ticker": tk or "—",
                "País": p["País"],
                "Sector": p["Sector"],
                "Subsector": p["Subsector"],
                "Divisa": moneda_real,
                "Títulos": p["Títulos"],
                "Precio Medio (€)": p["Precio Medio (€)"],
                "Precio Actual (Orig.)": round(precio_orig, 4),
                "Precio Actual (€)": round(precio_eur, 4),
                "Invertido (€)": p["Invertido (€)"],
                "Valor Actual (€)": round(valor_actual, 2),
                "Plusvalía (€)": round(plusvalia_eur, 2),
                "Plusvalía (%)": round(plusvalia_pct, 2),
                "Hoy (€)": round(var_hoy_eur, 2),
                "Hoy (%)": round(var_hoy_pct, 2),
                "Div. Netos (€)": p["Div. Netos Cobrados (€)"],
                "Rent. Total (€)": round(rent_total_eur, 2),
                "Rent. Total (%)": round(rent_total_pct, 2),
                "YoC 12m (%)": round(yoc_12m, 2),
                "Estado Precio": estado_precio,
            }
        )

    df_posiciones = pd.DataFrame(filas_posiciones)
    if not df_posiciones.empty:
        total_valor = df_posiciones["Valor Actual (€)"].sum()
        df_posiciones["Peso (%)"] = (
            (df_posiciones["Valor Actual (€)"] / total_valor * 100.0).round(2) if total_valor > 0 else 0.0
        )
        df_posiciones = df_posiciones.sort_values(by="Valor Actual (€)", ascending=False).reset_index(drop=True)

    df_lotes = pd.DataFrame(filas_lotes)
    if not df_lotes.empty:
        df_lotes = df_lotes.sort_values(by=["Empresa", "Fecha Lote"], ascending=[True, True]).reset_index(drop=True)

    df_ventas = pd.DataFrame(ventas_realizadas)
    if not df_ventas.empty:
        df_ventas = df_ventas.sort_values(by="Fecha Venta", ascending=False).reset_index(drop=True)

    return df_posiciones, df_lotes, df_ventas, meta
