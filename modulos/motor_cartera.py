import concurrent.futures
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st
import yfinance as yf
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

            try:
                fi = tk.fast_info
                precio = fi.get("lastPrice") or fi.get("last_price") or fi.get("regularMarketPrice")
                cierre_ant = fi.get("previousClose") or fi.get("previous_close")
                moneda = fi.get("currency")
            except Exception:
                pass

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


def _formatear_ratio_derechos(valor: float) -> str:
    """Formatea 20.0 -> '20' y 2.75 -> '2,75' para mostrar equivalencias limpias."""
    if abs(valor - round(valor)) < 1e-6:
        return str(int(round(valor)))
    return f"{valor:.4f}".rstrip("0").rstrip(".").replace(".", ",")


def obtener_equivalencia_derechos():
    """Descarga la tabla independiente EquivalenciaDerechos desde Supabase."""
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


def obtener_operaciones_corporativas():
    """
    Descarga la tabla OperacionesCorporativas desde Supabase.
    Si la tabla aún no existe, devuelve lista vacía sin romper la app.
    """
    try:
        supabase = get_supabase()
        datos = _leer_tabla_completa(supabase, Tablas.OPERACIONES_CORP)
    except Exception:
        return []

    ops = []
    for r in datos or []:
        f_ef = pd.to_datetime(r.get(OC.FECHA_EFECTIVA), errors="coerce")
        if pd.isna(f_ef):
            continue
        isin_ori = str(r.get(OC.ISIN_ORIGEN) or "").strip().upper()
        isin_dst = str(r.get(OC.ISIN_DESTINO) or isin_ori).strip().upper()
        ratio_n = float(r.get(OC.RATIO_NUEVO) or 1.0)
        ratio_a = float(r.get(OC.RATIO_ANTIGUO) or 1.0)
        pct_c = float(r.get(OC.PCT_COSTE) if r.get(OC.PCT_COSTE) is not None else 100.0)
        tipo_oc = str(r.get(OC.TIPO) or "CANJE").strip().upper()

        if not isin_ori or ratio_a <= 0 or ratio_n <= 0:
            continue

        ops.append(
            {
                "id": int(r.get(OC.ID) or 0),
                "fecha_dt": f_ef,
                "fecha_str": f_ef.strftime("%Y-%m-%d"),
                "tipo": tipo_oc,
                "empresa": str(r.get(OC.EMPRESA) or isin_ori).strip().upper(),
                "isin_origen": isin_ori,
                "isin_destino": isin_dst,
                "factor": ratio_n / ratio_a,
                "pct_coste": max(0.0, min(100.0, pct_c)),
                "notas": str(r.get(OC.NOTAS) or "").strip(),
            }
        )

    ops.sort(key=lambda x: (x["fecha_dt"], x["id"]))
    return ops


def _aplicar_operacion_corporativa(op: dict, lotes_por_isin: dict, EPS: float):
    """
    Aplica una operación corporativa sobre los lotes FIFO abiertos de isin_origen:
      - CANJE / SPLIT / CONTRASPLIT: traslada títulos * factor y 100% del coste a isin_destino.
      - SPINOFF: mantiene la matriz (con coste * (1 - pct_coste/100)) y crea lotes nuevos en
                 isin_destino (con títulos * factor y coste * (pct_coste/100)), conservando fecha FIFO.
    """
    isin_ori = op["isin_origen"]
    isin_dst = op["isin_destino"]
    factor = op["factor"]
    pct_coste = op["pct_coste"] / 100.0
    tipo_oc = op["tipo"]

    lotes_ori = [lt for lt in lotes_por_isin.get(isin_ori, []) if lt["titulos"] > EPS]
    if not lotes_ori:
        return

    lotes_por_isin.setdefault(isin_dst, [])

    if tipo_oc == "SPINOFF":
        nuevos_lotes_ori = []
        for lt in lotes_ori:
            coste_dst = lt["coste_total"] * pct_coste
            coste_ori = lt["coste_total"] - coste_dst
            tit_dst = lt["titulos"] * factor

            lt_mod = dict(lt)
            lt_mod["coste_total"] = coste_ori
            nuevos_lotes_ori.append(lt_mod)

            lotes_por_isin[isin_dst].append(
                {
                    "fecha": lt["fecha"],
                    "titulos": tit_dst,
                    "coste_total": coste_dst,
                    "origen": f"{lt['origen']} (Spin-off {op['fecha_str']})",
                }
            )
        lotes_por_isin[isin_ori] = nuevos_lotes_ori
    else:
        # CANJE / SPLIT / CONTRASPLIT
        if isin_ori == isin_dst:
            for lt in lotes_ori:
                lt["titulos"] = lt["titulos"] * factor
                lt["origen"] = f"{lt['origen']} ({tipo_oc.capitalize()} {op['fecha_str']})"
            lotes_por_isin[isin_ori] = lotes_ori
        else:
            for lt in lotes_ori:
                lotes_por_isin[isin_dst].append(
                    {
                        "fecha": lt["fecha"],
                        "titulos": lt["titulos"] * factor,
                        "coste_total": lt["coste_total"],
                        "origen": f"{lt['origen']} ({tipo_oc.capitalize()} {op['fecha_str']})",
                    }
                )
            lotes_por_isin[isin_ori] = []


def calcular_cartera_completa(cargar_cotizaciones: bool = True):
    """
    Lee MovimientosCompraVenta, Empresas, OperacionesCorporativas y MovimientosDividendos
    desde Supabase, ejecuta el motor FIFO + Scrips Liberados (AL) + Operaciones Corporativas
    (splits, contrasplits, canjes de ISIN y spin-offs).
    """
    supabase = get_supabase()

    movs_data = _leer_tabla_completa(supabase, Tablas.COMPRA_VENTA)
    emp_data = _leer_tabla_completa(supabase, Tablas.EMPRESAS)
    ops_corp = obtener_operaciones_corporativas()
    try:
        divs_data = _leer_tabla_completa(
            supabase,
            Tablas.DIVIDENDOS,
            "fecha, isin, empresa, bruto_ing, neto_ing, ejercicio_fiscal",
        )
    except Exception:
        divs_data = []

    meta = {
        "fx_a_eur": {"EUR": 1.0},
        "hora_precios": None,
        "avisos": [],
        "sin_ticker": [],
        "tipos_operacion_detectados": [],
        "total_movimientos": len(movs_data),
        "operaciones_corporativas": len(ops_corp),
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

    # 3. Motor FIFO por ISIN intercalando OperacionesCorporativas en su fecha efectiva
    lotes_por_isin = {}
    ventas_realizadas = []
    EPS = 1e-5
    idx_oc = 0

    for _, row in df_movs.iterrows():
        fecha_mov_dt = row["_fecha_dt"]

        # Aplicamos cualquier operación corporativa cuya fecha sea <= fecha del movimiento actual
        if pd.notna(fecha_mov_dt):
            while idx_oc < len(ops_corp) and ops_corp[idx_oc]["fecha_dt"] <= fecha_mov_dt:
                _aplicar_operacion_corporativa(ops_corp[idx_oc], lotes_por_isin, EPS)
                idx_oc += 1

        isin = row["_isin"]
        if not isin or row["_titulos"] <= EPS:
            continue

        cat = row["_categoria"]
        titulos = float(row["_titulos"])
        fecha_str = (
            fecha_mov_dt.strftime("%Y-%m-%d")
            if pd.notna(fecha_mov_dt)
            else str(row.get(CV.FECHA_EJECUCION) or "")
        )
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

    # Aplicamos operaciones corporativas posteriores al último movimiento registrado
    while idx_oc < len(ops_corp):
        _aplicar_operacion_corporativa(ops_corp[idx_oc], lotes_por_isin, EPS)
        idx_oc += 1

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
    posiciones_base = []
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

        posiciones_base.append(
            {
                "Empresa": nombre_emp,
                "ISIN": isin,
                "TickerYahoo": ticker_y,
                "País": pais,
                "Sector": sector,
                "Subsector": subsector,
                "Moneda_DB": moneda_db,
                "Títulos": round(tot_tit, 4),
                "Invertido (€)": round(tot_coste, 2),
                "Precio Medio (€)": round(tot_coste / tot_tit, 4) if tot_tit > 0 else 0.0,
                "Div. Netos Cobrados (€)": round(divs_hist_neto.get(isin, 0.0), 2),
                "Div. Brutos Cobrados (€)": round(divs_hist_bruto.get(isin, 0.0), 2),
                "Div. 12m Bruto (€)": round(divs_12m_bruto.get(isin, 0.0), 2),
            }
        )

    # 6. Descarga de cotizaciones en vivo y tipos de cambio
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
