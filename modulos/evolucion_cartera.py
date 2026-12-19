from datetime import datetime
import math
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

from modulos.motor_cartera import _clasificar_tipo_operacion, _leer_tabla_completa
from schema_db import (
    Tablas,
    ColCompraVenta as CV,
    ColEmpresas as E,
    ColOperacionesCorp as OC,
)
from utils import formatear_moneda, get_supabase


@st.cache_data(ttl=3600, show_spinner=False)
def _descargar_historicos_mercado(tickers_tuple: tuple, divisas_tuple: tuple, fecha_inicio: str):
    """
    Descarga en bloque los precios diarios de cierre (Close) de Yahoo Finance
    para todos los tickers y pares de divisa a EUR desde `fecha_inicio` hasta hoy.
    Cacheado 1 hora (3600 s).
    """
    tickers = sorted({str(t).strip() for t in tickers_tuple if t and str(t).strip()})
    divisas = sorted({str(d).strip().upper() for d in divisas_tuple if d and str(d).strip().upper() != "EUR"})
    pares_fx = [f"{d}EUR=X" for d in divisas]

    precios_df = pd.DataFrame()
    fx_df = pd.DataFrame()

    if tickers:
        try:
            raw = yf.download(
                tickers,
                start=fecha_inicio,
                auto_adjust=False,
                progress=False,
                group_by="column",
            )
            if not raw.empty and "Close" in raw:
                precios_df = raw["Close"].copy()
                if isinstance(precios_df, pd.Series):
                    precios_df = precios_df.to_frame(name=tickers[0])
                precios_df.index = pd.to_datetime(precios_df.index).tz_localize(None)
                precios_df = precios_df.sort_index().ffill()
        except Exception:
            precios_df = pd.DataFrame()

    if pares_fx:
        try:
            raw_fx = yf.download(
                pares_fx,
                start=fecha_inicio,
                auto_adjust=False,
                progress=False,
                group_by="column",
            )
            if not raw_fx.empty and "Close" in raw_fx:
                fx_df = raw_fx["Close"].copy()
                if isinstance(fx_df, pd.Series):
                    fx_df = fx_df.to_frame(name=pares_fx[0])
                fx_df.index = pd.to_datetime(fx_df.index).tz_localize(None)
                fx_df = fx_df.sort_index().ffill()
        except Exception:
            fx_df = pd.DataFrame()

    return precios_df, fx_df


@st.cache_data(ttl=1800, show_spinner=False)
def _construir_serie_diaria_cartera():
    """
    Reconstruye día a día desde la primera compra:
      - Capital Invertido (€) (coste FIFO vivo en cartera)
      - Valor de Cartera (€) (precios de cierre en EUR)
      - Flujo neto del día (€) (compras - ventas, para cálculo exacto de TWR)
      - Rentabilidad no realizada (€ y %)
      - Rentabilidad simple (%)
      - Rentabilidad TWR (%)
    """
    supabase = get_supabase()
    movs_data = _leer_tabla_completa(supabase, Tablas.COMPRA_VENTA)
    emp_data = _leer_tabla_completa(supabase, Tablas.EMPRESAS)
    try:
        ops_corp_data = _leer_tabla_completa(supabase, Tablas.OPERACIONES_CORP)
    except Exception:
        ops_corp_data = []

    if not movs_data:
        return pd.DataFrame(), "No hay movimientos registrados."

    mapa_emp = {}
    for row in emp_data:
        isin_e = str(row.get(E.ISIN) or "").strip().upper()
        if isin_e:
            mapa_emp[isin_e] = {
                "ticker": str(row.get(E.TICKER_YAHOO) or row.get(E.TICKER) or "").strip(),
                "moneda": str(row.get(E.MONEDA) or "EUR").strip().upper(),
                "nombre": str(row.get(E.NOMBRE_ING) or isin_e).strip(),
            }

    df_m = pd.DataFrame(movs_data)
    df_m["_isin"] = df_m[CV.ISIN].fillna("").astype(str).str.strip().str.upper()
    df_m["_fecha_dt"] = pd.to_datetime(df_m[CV.FECHA_EJECUCION], errors="coerce")
    df_m = df_m.dropna(subset=["_fecha_dt"]).copy()
    df_m["_fecha_dt"] = df_m["_fecha_dt"].dt.normalize()
    df_m["_titulos"] = pd.to_numeric(df_m[CV.TITULOS], errors="coerce").fillna(0.0).abs()
    df_m["_imp_total"] = pd.to_numeric(df_m[CV.IMPORTE_TOTAL], errors="coerce").fillna(0.0).abs()
    df_m["_imp_op"] = pd.to_numeric(df_m[CV.IMPORTE_OP], errors="coerce").fillna(0.0).abs()
    df_m["_tot_com"] = pd.to_numeric(df_m[CV.TOTAL_COMISION], errors="coerce").fillna(0.0).abs()
    df_m["_tipo_raw"] = df_m[CV.TIPO_OPERACION].fillna("Compra").astype(str).str.strip()
    df_m["_cat"] = df_m.apply(lambda r: _clasificar_tipo_operacion(r["_tipo_raw"], r["_imp_total"]), axis=1)
    prioridad = {"LIBERADA": 0, "COMPRA": 1, "VENTA": 2}
    df_m["_prio"] = df_m["_cat"].map(prioridad).fillna(1)
    df_m = df_m.sort_values(by=["_fecha_dt", "_prio"]).reset_index(drop=True)

    fecha_ini = df_m["_fecha_dt"].min()
    fecha_fin = pd.Timestamp.now().normalize()

    # Tickers y divisas implicados (incluyendo ISIN destino de OperacionesCorporativas)
    isins_usados = set(df_m["_isin"].unique())
    for op in ops_corp_data:
        i_o = str(op.get(OC.ISIN_ORIGEN) or "").strip().upper()
        i_d = str(op.get(OC.ISIN_DESTINO) or "").strip().upper()
        if i_o:
            isins_usados.add(i_o)
        if i_d:
            isins_usados.add(i_d)

    tickers = [mapa_emp[i]["ticker"] for i in isins_usados if i in mapa_emp and mapa_emp[i]["ticker"]]
    divisas = [
        mapa_emp[i]["moneda"]
        for i in isins_usados
        if i in mapa_emp and mapa_emp[i]["moneda"] and mapa_emp[i]["moneda"] not in ("EUR", "GBX", "GBP")
    ]
    if any(i in mapa_emp and mapa_emp[i]["moneda"] in ("GBP", "GBX") for i in isins_usados):
        divisas.append("GBP")

    precios_df, fx_df = _descargar_historicos_mercado(
        tuple(tickers), tuple(divisas), fecha_ini.strftime("%Y-%m-%d")
    )

    # Agrupamos movimientos y operaciones corporativas por día
    movs_por_dia = {}
    for _, r in df_m.iterrows():
        movs_por_dia.setdefault(r["_fecha_dt"], []).append(r)

    ops_por_dia = {}
    for op in ops_corp_data:
        f_ef = pd.to_datetime(op.get(OC.FECHA_EFECTIVA), errors="coerce")
        if pd.notna(f_ef):
            ops_por_dia.setdefault(f_ef.normalize(), []).append(op)

    # Rango de días laborables desde primera compra hasta hoy
    dias = pd.date_range(start=fecha_ini, end=fecha_fin, freq="B")
    if len(dias) == 0:
        return pd.DataFrame(), "Rango de fechas vacío."

    if not precios_df.empty:
        precios_df = precios_df.reindex(dias, method="ffill").ffill()
    if not fx_df.empty:
        fx_df = fx_df.reindex(dias, method="ffill").ffill()

    lotes_por_isin = {}
    EPS = 1e-5
    filas_serie = []
    flujo_acumulado_neto = 0.0
    twr_factor = 1.0
    valor_previo = 0.0

    for d in dias:
        flujo_dia = 0.0

        # 1) Aplicar movimientos de compra/venta/liberada del día
        for r in movs_por_dia.get(d, []):
            isin = r["_isin"]
            cat = r["_cat"]
            tit = float(r["_titulos"])
            imp_t = float(r["_imp_total"])
            imp_op = float(r["_imp_op"])
            tot_com = float(r["_tot_com"])
            lotes_por_isin.setdefault(isin, [])

            if cat == "COMPRA":
                coste = imp_t if imp_t > 0 else round(imp_op + tot_com, 2)
                lotes_por_isin[isin].append({"titulos": tit, "coste_total": coste})
                flujo_dia += coste
                flujo_acumulado_neto += coste
            elif cat == "LIBERADA":
                vivos = [lt for lt in lotes_por_isin[isin] if lt["titulos"] > EPS]
                tot_prev = sum(lt["titulos"] for lt in vivos)
                if tot_prev > EPS:
                    for lt in vivos:
                        lt["titulos"] += tit * (lt["titulos"] / tot_prev)
                else:
                    lotes_por_isin[isin].append({"titulos": tit, "coste_total": 0.0})
            elif cat == "VENTA":
                val_tx = imp_t if imp_t > 0 else max(0.0, imp_op - tot_com)
                rest = tit
                for lt in lotes_por_isin[isin]:
                    if rest <= EPS:
                        break
                    if lt["titulos"] <= EPS:
                        continue
                    if lt["titulos"] <= rest + EPS:
                        rest -= lt["titulos"]
                        lt["titulos"] = 0.0
                        lt["coste_total"] = 0.0
                    else:
                        prop = rest / lt["titulos"]
                        lt["titulos"] -= rest
                        lt["coste_total"] -= lt["coste_total"] * prop
                        rest = 0.0
                lotes_por_isin[isin] = [lt for lt in lotes_por_isin[isin] if lt["titulos"] > EPS]
                flujo_dia -= val_tx
                flujo_acumulado_neto -= val_tx

        # 2) Aplicar OperacionesCorporativas cuya fecha efectiva sea hoy
        for op in ops_por_dia.get(d, []):
            tipo_c = str(op.get(OC.TIPO) or "CANJE").strip().upper()
            i_ori = str(op.get(OC.ISIN_ORIGEN) or "").strip().upper()
            i_dst = str(op.get(OC.ISIN_DESTINO) or i_ori).strip().upper()
            try:
                r_n = float(op.get(OC.RATIO_NUEVO) or 1.0)
                r_a = float(op.get(OC.RATIO_ANTIGUO) or 1.0)
                pct_c = float(op.get(OC.PCT_COSTE) if op.get(OC.PCT_COSTE) is not None else 100.0)
            except Exception:
                continue
            if not i_ori or r_a <= 0 or r_n <= 0 or i_ori not in lotes_por_isin:
                continue

            factor = r_n / r_a
            lotes_ori = lotes_por_isin[i_ori]
            if not lotes_ori:
                continue

            nuevos_ori = []
            nuevos_dst = []
            for lt in lotes_ori:
                if tipo_c == "SPINOFF":
                    f_dst = max(0.0, min(1.0, pct_c / 100.0))
                    f_ori = 1.0 - f_dst
                    nuevos_ori.append({"titulos": lt["titulos"], "coste_total": lt["coste_total"] * f_ori})
                    nuevos_dst.append({"titulos": lt["titulos"] * factor, "coste_total": lt["coste_total"] * f_dst})
                else:
                    lt_c = {"titulos": lt["titulos"] * factor, "coste_total": lt["coste_total"]}
                    if i_dst == i_ori:
                        nuevos_ori.append(lt_c)
                    else:
                        nuevos_dst.append(lt_c)

            if tipo_c == "SPINOFF" and nuevos_dst:
                tot_d = sum(lt["titulos"] for lt in nuevos_dst)
                tot_ceil = math.ceil(tot_d - 1e-9)
                if tot_ceil > tot_d > 0:
                    adj = tot_ceil / tot_d
                    for lt in nuevos_dst:
                        lt["titulos"] *= adj
            elif tipo_c == "CONTRASPLIT":
                l_cs = nuevos_ori if i_dst == i_ori else nuevos_dst
                if l_cs:
                    tot_cs = sum(lt["titulos"] for lt in l_cs)
                    tot_r = round(tot_cs)
                    if tot_cs > 0 and tot_r != tot_cs:
                        adj = tot_r / tot_cs
                        for lt in l_cs:
                            lt["titulos"] *= adj

            lotes_por_isin[i_ori] = nuevos_ori
            if nuevos_dst:
                lotes_por_isin.setdefault(i_dst, []).extend(nuevos_dst)

        # 3) Valorar la cartera al cierre del día `d`
        invertido_dia = 0.0
        valor_dia = 0.0

        for isin, lotes in lotes_por_isin.items():
            tit_tot = sum(lt["titulos"] for lt in lotes if lt["titulos"] > EPS)
            coste_tot = sum(lt["coste_total"] for lt in lotes if lt["titulos"] > EPS)
            if tit_tot <= EPS:
                continue

            invertido_dia += coste_tot
            info_e = mapa_emp.get(isin, {})
            tk = info_e.get("ticker", "")
            mon = info_e.get("moneda", "EUR")

            precio_eur = None
            if tk and not precios_df.empty and tk in precios_df.columns:
                p_raw = precios_df.at[d, tk]
                if pd.notna(p_raw) and float(p_raw) > 0:
                    p_val = float(p_raw)
                    # En Yahoo Finance, los tickers de Londres (.L) cotizan casi siempre en peniques (GBp)
                    if tk.upper().endswith(".L") or mon in ("GBX", "GBP", "GBP "):
                        if tk.upper().endswith(".L"):
                            p_val = p_val / 100.0
                        mon_fx = "GBP"
                    else:
                        mon_fx = mon

                    tasa = 1.0
                    par_fx = f"{mon_fx}EUR=X"
                    if mon_fx != "EUR" and not fx_df.empty and par_fx in fx_df.columns:
                        fx_raw = fx_df.at[d, par_fx]
                        if pd.notna(fx_raw) and float(fx_raw) > 0:
                            tasa = float(fx_raw)
                    precio_eur = p_val * tasa

            if precio_eur is not None:
                valor_dia += tit_tot * precio_eur
            else:
                # Si aún no hay precio en Yahoo para esa fecha, valoramos a coste
                valor_dia += coste_tot

        # 4) Cálculo de TWR diario encadenado
        if valor_previo > 0:
            r_t = (valor_dia - flujo_dia - valor_previo) / valor_previo
            # Protegemos ante saltos extremos si algún ticker nuevo entra sin histórico
            if -0.5 < r_t < 0.5:
                twr_factor *= (1.0 + r_t)
        valor_previo = valor_dia

        rent_no_real_eur = valor_dia - invertido_dia
        rent_no_real_pct = (rent_no_real_eur / invertido_dia * 100.0) if invertido_dia > 0 else 0.0
        rent_simple_pct = (
            ((valor_dia - flujo_acumulado_neto) / flujo_acumulado_neto * 100.0)
            if flujo_acumulado_neto > 0
            else 0.0
        )

        filas_serie.append(
            {
                "Fecha": d,
                "Invertido (€)": round(invertido_dia, 2),
                "Valor Cartera (€)": round(valor_dia, 2),
                "Flujo (€)": round(flujo_dia, 2),
                "No Realizada (€)": round(rent_no_real_eur, 2),
                "No Realizada (%)": round(rent_no_real_pct, 2),
                "Rent. Simple (%)": round(rent_simple_pct, 2),
                "TWR (%)": round((twr_factor - 1.0) * 100.0, 2),
                "TWR_Factor": twr_factor,
            }
        )

    return pd.DataFrame(filas_serie), None


def _calcular_metricas_anuales_y_riesgo(df_plot: pd.DataFrame):
    """Calcula KPIs de riesgo/retorno y la tabla de rentabilidad anual a partir de la serie diaria."""
    df = df_plot.sort_values("Fecha").reset_index(drop=True).copy()
    df["Año"] = df["Fecha"].dt.year.astype(int)

    # Factor TWR re-basado a 1.0 al inicio del periodo seleccionado
    f_ini_glob = float(df.loc[0, "TWR_Factor"]) if df.loc[0, "TWR_Factor"] > 0 else 1.0
    df["_twr_rel"] = df["TWR_Factor"] / f_ini_glob
    df["_ret_diario"] = df["_twr_rel"].pct_change().fillna(0.0)

    # Drawdown global basado en la curva TWR
    df["_pico_glob"] = df["_twr_rel"].cummax()
    df["_dd_glob"] = (df["_twr_rel"] / df["_pico_glob"] - 1.0) * 100.0
    idx_min_dd = df["_dd_glob"].idxmin()
    max_dd_hist = float(df.loc[idx_min_dd, "_dd_glob"])
    fecha_dd_hist = df.loc[idx_min_dd, "Fecha"].strftime("%d/%m/%Y")

    # CAGR (TWR anualizado) y volatilidad anualizada
    dias_tot = (df["Fecha"].iloc[-1] - df["Fecha"].iloc[0]).days
    anios_tot = dias_tot / 365.25 if dias_tot > 0 else 0.0
    twr_fin_rel = float(df["_twr_rel"].iloc[-1])
    cagr = ((twr_fin_rel ** (1.0 / anios_tot)) - 1.0) * 100.0 if (anios_tot >= 0.25 and twr_fin_rel > 0) else None
    volatilidad = float(df["_ret_diario"].std() * math.sqrt(252) * 100.0) if len(df) > 2 else 0.0

    # Tabla anual
    filas_anuales = []
    anios = sorted(df["Año"].unique().tolist())
    for i, anio in enumerate(anios):
        df_a = df[df["Año"] == anio].copy()
        if df_a.empty:
            continue

        if i == 0:
            val_ini = float(df_a["Valor Cartera (€)"].iloc[0])
            f_prev = float(df_a["TWR_Factor"].iloc[0])
            aport_neta = float(df_a["Flujo (€)"].iloc[1:].sum()) if len(df_a) > 1 else 0.0
        else:
            df_prev = df[df["Año"] == anios[i - 1]]
            val_ini = float(df_prev["Valor Cartera (€)"].iloc[-1])
            f_prev = float(df_prev["TWR_Factor"].iloc[-1])
            aport_neta = float(df_a["Flujo (€)"].sum())

        val_fin = float(df_a["Valor Cartera (€)"].iloc[-1])
        f_fin = float(df_a["TWR_Factor"].iloc[-1])
        ganancia_eur = (val_fin - val_ini) - aport_neta
        twr_anual = ((f_fin / f_prev) - 1.0) * 100.0 if f_prev > 0 else 0.0

        # Máximo drawdown dentro del año
        twr_a_rel = df_a["TWR_Factor"] / (f_prev if f_prev > 0 else 1.0)
        dd_a = ((twr_a_rel / twr_a_rel.cummax()) - 1.0) * 100.0
        max_dd_a = float(dd_a.min())

        filas_anuales.append(
            {
                "Año": anio,
                "Valor Inicial (€)": round(val_ini, 2),
                "Aportación Neta (€)": round(aport_neta, 2),
                "Ganancia / Pérdida (€)": round(ganancia_eur, 2),
                "Valor Final (€)": round(val_fin, 2),
                "TWR Anual (%)": round(twr_anual, 2),
                "Máx. Drawdown (%)": round(max_dd_a, 2),
            }
        )

    df_anual = pd.DataFrame(filas_anuales)
    kpis = {
        "cagr": cagr,
        "max_dd": max_dd_hist,
        "fecha_dd": fecha_dd_hist,
        "volatilidad": volatilidad,
        "anios_tot": anios_tot,
    }
    return df_anual, kpis


def mostrar_evolucion_temporal():
    """Renderiza la pestaña interactiva de evolución temporal de la cartera."""
    st.markdown("### 📈 Evolución Temporal de la Cartera")
    st.caption(
        "Reconstrucción diaria desde tu primera compra con Yahoo Finance (precios ajustados por splits/contrasplits y tipo de cambio histórico a EUR)."
    )

    with st.spinner("Descargando históricos diarios y calculando evolución de la cartera..."):
        df_evo, err = _construir_serie_diaria_cartera()

    if err or df_evo.empty:
        st.info(err or "No hay datos suficientes para dibujar la evolución temporal.")
        return

    c_opt1, c_opt2 = st.columns([2.2, 1])
    with c_opt1:
        modo = st.radio(
            "Selecciona qué quieres visualizar:",
            [
                "Valor absoluto (€)",
                "Rentabilidad no realizada",
                "Rentabilidad simple (%)",
                "Rentabilidad TWR (%)",
            ],
            horizontal=True,
            key="evo_modo_grafico",
        )
    with c_opt2:
        rango = st.selectbox(
            "Periodo:",
            ["Todo", "YTD (Año actual)", "Último año", "Últimos 3 años"],
            key="evo_rango_fechas",
        )

    hoy = df_evo["Fecha"].max()
    if rango == "YTD (Año actual)":
        df_plot = df_evo[df_evo["Fecha"] >= pd.Timestamp(year=hoy.year, month=1, day=1)].copy()
    elif rango == "Último año":
        df_plot = df_evo[df_evo["Fecha"] >= hoy - pd.Timedelta(days=365)].copy()
    elif rango == "Últimos 3 años":
        df_plot = df_evo[df_evo["Fecha"] >= hoy - pd.Timedelta(days=365 * 3)].copy()
    else:
        df_plot = df_evo.copy()

    if df_plot.empty:
        df_plot = df_evo.copy()

    ult = df_plot.iloc[-1]
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Invertido actual", formatear_moneda(ult["Invertido (€)"]))
    k2.metric("Valor actual", formatear_moneda(ult["Valor Cartera (€)"]))
    k3.metric(
        "No realizada",
        formatear_moneda(ult["No Realizada (€)"]),
        delta=f"{ult['No Realizada (%)']:+.2f}%",
    )
    k4.metric("TWR acumulado", f"{ult['TWR (%)']:+.2f}%".replace(".", ","))

    fig = go.Figure()

    if modo == "Valor absoluto (€)":
        fig.add_trace(
            go.Scatter(
                x=df_plot["Fecha"],
                y=df_plot["Invertido (€)"],
                name="Capital Invertido (€)",
                mode="lines",
                line=dict(color="#60A5FA", width=2.5, dash="dash"),
                hovertemplate="%{x|%d/%m/%Y}<br>Invertido: <b>%{y:,.2f} €</b><extra></extra>",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=df_plot["Fecha"],
                y=df_plot["Valor Cartera (€)"],
                name="Valor en Cartera (€)",
                mode="lines",
                line=dict(color="#00D4AA", width=2.8),
                fill="tonexty",
                fillcolor="rgba(0, 212, 170, 0.14)",
                hovertemplate="%{x|%d/%m/%Y}<br>Valor: <b>%{y:,.2f} €</b><extra></extra>",
            )
        )
        fig.update_layout(yaxis_title="Euros (€)")

    elif modo == "Rentabilidad no realizada":
        sub_unidad = st.radio(
            "Mostrar en:", ["Euros (€)", "Porcentaje (%)"], horizontal=True, key="evo_noreal_unidad"
        )
        col_y = "No Realizada (€)" if sub_unidad == "Euros (€)" else "No Realizada (%)"
        suf = " €" if sub_unidad == "Euros (€)" else "%"
        fig.add_trace(
            go.Scatter(
                x=df_plot["Fecha"],
                y=df_plot[col_y],
                name=col_y,
                mode="lines",
                line=dict(color="#38BDF8", width=2.2),
                fill="tozeroy",
                fillcolor="rgba(56, 189, 248, 0.12)",
                hovertemplate=f"%{{x|%d/%m/%Y}}<br>{col_y}: <b>%{{y:+,.2f}}{suf}</b><extra></extra>",
            )
        )
        fig.add_hline(y=0, line_dash="dot", line_color="#64748B")
        fig.update_layout(yaxis_title=col_y)

    elif modo == "Rentabilidad simple (%)":
        fig.add_trace(
            go.Scatter(
                x=df_plot["Fecha"],
                y=df_plot["Rent. Simple (%)"],
                name="Rentabilidad Simple (%)",
                mode="lines",
                line=dict(color="#A78BFA", width=2.2),
                fill="tozeroy",
                fillcolor="rgba(167, 139, 250, 0.12)",
                hovertemplate="%{x|%d/%m/%Y}<br>Simple: <b>%{y:+.2f}%</b><extra></extra>",
            )
        )
        fig.add_hline(y=0, line_dash="dot", line_color="#64748B")
        fig.update_layout(yaxis_title="Rentabilidad Simple (%)")

    else:  # Rentabilidad TWR (%)
        fig.add_trace(
            go.Scatter(
                x=df_plot["Fecha"],
                y=df_plot["TWR (%)"],
                name="TWR (%)",
                mode="lines",
                line=dict(color="#FBBF24", width=2.4),
                fill="tozeroy",
                fillcolor="rgba(251, 191, 36, 0.12)",
                hovertemplate="%{x|%d/%m/%Y}<br>TWR: <b>%{y:+.2f}%</b><extra></extra>",
            )
        )
        fig.add_hline(y=0, line_dash="dot", line_color="#64748B")
        fig.update_layout(yaxis_title="TWR (%)")

    fig.update_layout(
        template="plotly_dark",
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=20, r=20, t=40, b=20),
        height=460,
        xaxis_title="",
    )
    st.plotly_chart(fig, use_container_width=True)

    # ---------------------------------------------------------
    # 📊 RENTABILIDAD ANUAL Y MÉTRICAS DE RIESGO
    # ---------------------------------------------------------
    st.markdown("---")
    st.markdown("#### 📊 Rentabilidad Anual y Métricas de Riesgo")

    df_anual, kpis = _calcular_metricas_anuales_y_riesgo(df_plot)

    if not df_anual.empty:
        mejor_fila = df_anual.loc[df_anual["TWR Anual (%)"].idxmax()]
        peor_fila = df_anual.loc[df_anual["TWR Anual (%)"].idxmin()]

        mk1, mk2, mk3, mk4 = st.columns(4)
        mk1.metric(
            "CAGR (TWR anualizado)",
            f"{kpis['cagr']:+.2f}%".replace(".", ",") if kpis["cagr"] is not None else "—",
            help="Rentabilidad media anual compuesta eliminando el efecto de aportaciones/retiradas.",
        )
        mk2.metric(
            "Máx. Drawdown histórico",
            f"{kpis['max_dd']:.2f}%".replace(".", ","),
            delta=f"el {kpis['fecha_dd']}",
            delta_color="off",
        )
        mk3.metric(
            "Mejor / Peor año (TWR)",
            f"{int(mejor_fila['Año'])}: {mejor_fila['TWR Anual (%)']:+.1f}%".replace(".", ","),
            delta=f"{int(peor_fila['Año'])}: {peor_fila['TWR Anual (%)']:+.1f}%".replace(".", ","),
            delta_color="off",
        )
        mk4.metric(
            "Volatilidad anualizada",
            f"{kpis['volatilidad']:.2f}%".replace(".", ","),
            help="Desviación típica diaria anualizada (×√252) de la rentabilidad TWR.",
        )

        col_tbl, col_bar = st.columns([1.8, 1.0])
        with col_tbl:
            def _color_pnl(val):
                try:
                    n = float(val)
                    if n > 0.005:
                        return "color: #4ade80; font-weight: 600;"
                    if n < -0.005:
                        return "color: #f87171; font-weight: 600;"
                except Exception:
                    pass
                return ""

            st.dataframe(
                df_anual.style.format(
                    {
                        "Valor Inicial (€)": "{:,.2f} €",
                        "Aportación Neta (€)": "{:+,.2f} €",
                        "Ganancia / Pérdida (€)": "{:+,.2f} €",
                        "Valor Final (€)": "{:,.2f} €",
                        "TWR Anual (%)": "{:+.2f}%",
                        "Máx. Drawdown (%)": "{:.2f}%",
                    }
                ).map(_color_pnl, subset=["Ganancia / Pérdida (€)", "TWR Anual (%)"]),
                use_container_width=True,
                hide_index=True,
            )

        with col_bar:
            colores = ["#00D4AA" if v >= 0 else "#F87171" for v in df_anual["TWR Anual (%)"]]
            fig_anual = go.Figure(
                go.Bar(
                    x=df_anual["Año"].astype(str),
                    y=df_anual["TWR Anual (%)"],
                    marker_color=colores,
                    text=[f"{v:+.1f}%" for v in df_anual["TWR Anual (%)"]],
                    textposition="outside",
                    hovertemplate="<b>%{x}</b><br>TWR: <b>%{y:+.2f}%</b><extra></extra>",
                )
            )
            fig_anual.add_hline(y=0, line_dash="dot", line_color="#64748B")
            fig_anual.update_layout(
                template="plotly_dark",
                title="TWR Anual (%)",
                margin=dict(l=10, r=10, t=35, b=10),
                height=260,
                xaxis=dict(type="category", title=""),
                yaxis=dict(title=""),
                showlegend=False,
            )
            st.plotly_chart(fig_anual, use_container_width=True)

    with st.expander("📋 Ver serie histórica diaria (datos)"):
        st.dataframe(
            df_plot.drop(columns=["TWR_Factor", "Flujo (€)"], errors="ignore").sort_values("Fecha", ascending=False),
            use_container_width=True,
            hide_index=True,
        )
