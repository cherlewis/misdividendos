import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

from modulos.motor_cartera import _clasificar_tipo_operacion, _leer_tabla_completa
from schema_db import ColCompraVenta as CV, ColEmpresas as E, Tablas
from utils import formatear_moneda, get_supabase


@st.cache_data(ttl=900, show_spinner=False)
def _cargar_operaciones() -> pd.DataFrame:
    """Movimientos de compra/venta con el nombre y ticker de cada empresa."""
    supabase = get_supabase()
    empresas = {
        str(r.get(E.ISIN) or "").strip().upper(): r for r in _leer_tabla_completa(supabase, Tablas.EMPRESAS)
    }
    filas = []
    for r in _leer_tabla_completa(supabase, Tablas.COMPRA_VENTA):
        isin = str(r.get(CV.ISIN) or "").strip().upper()
        emp = empresas.get(isin, {})
        titulos = abs(float(r.get(CV.TITULOS) or 0))
        total = abs(float(r.get(CV.IMPORTE_TOTAL) or 0))
        filas.append(
            {
                "empresa": str(emp.get(E.NOMBRE_ING) or isin).strip(),
                "ticker": str(emp.get(E.TICKER_YAHOO) or emp.get(E.TICKER) or "").strip(),
                "fecha": pd.to_datetime(r.get(CV.FECHA_EJECUCION), errors="coerce"),
                "tipo": _clasificar_tipo_operacion(r.get(CV.TIPO_OPERACION), total),
                "titulos": titulos,
                "total": total,
            }
        )
    return pd.DataFrame(filas).dropna(subset=["fecha"])


@st.cache_data(ttl=3600, show_spinner=False)
def _cotizacion_eur(ticker: str, desde: str) -> pd.Series:
    """Cierres diarios convertidos a euros con el cambio de cada día."""
    tk = yf.Ticker(ticker)
    precios = tk.history(start=desde, auto_adjust=False)["Close"].dropna()
    if precios.empty:
        return precios
    precios.index = precios.index.tz_localize(None).normalize()

    divisa = str(tk.fast_info.get("currency") or "EUR")
    if divisa in ("GBp", "GBX"):  # Londres cotiza en peniques
        precios, divisa = precios / 100, "GBP"
    if divisa.upper() != "EUR":
        cambio = yf.Ticker(f"{divisa.upper()}EUR=X").history(start=desde)["Close"].dropna()
        cambio.index = cambio.index.tz_localize(None).normalize()
        precios = (precios * cambio.reindex(precios.index, method="ffill").bfill()).dropna()
    return precios


def mostrar_grafico_operaciones(df_lotes: pd.DataFrame):
    st.markdown("---")
    st.subheader("📈 Cotización y mis operaciones")

    try:
        ops = _cargar_operaciones()
    except Exception as e:
        st.error(f"❌ No se pudieron cargar los movimientos: {e}")
        return
    if ops.empty:
        st.info("No hay movimientos registrados.")
        return

    c1, c2 = st.columns([3, 1])
    vendidas = c2.checkbox("Incluir ya vendidas", key="graf_ops_vendidas")
    abiertas = set(df_lotes["Empresa"]) if not df_lotes.empty else set()
    opciones = sorted(set(ops["empresa"]) if vendidas else abiertas)
    if not opciones:
        return
    empresa = c1.selectbox("🏢 Acción:", opciones, key="graf_ops_empresa")

    mias = ops[ops["empresa"] == empresa].sort_values("fecha")
    ticker = next((t for t in mias["ticker"][::-1] if t), "")
    if not ticker:
        st.info("Esta empresa no tiene TickerYahoo en el Gestor de Empresas.")
        return

    desde = (mias["fecha"].min() - pd.DateOffset(months=3)).strftime("%Y-%m-%d")
    try:
        precios = _cotizacion_eur(ticker, desde)
    except Exception as e:
        st.error(f"❌ Error al consultar Yahoo Finance: {e}")
        return
    if precios.empty:
        st.info(f"Yahoo Finance no devuelve cotización para {ticker}.")
        return

    fig = go.Figure(
        go.Scatter(
            x=precios.index, y=precios, name="Precio", mode="lines",
            line=dict(color="#00aaff", width=2), fill="tozeroy", fillcolor="rgba(0,170,255,0.10)",
            hovertemplate="%{y:,.2f} €",
        )
    )

    for tipo, nombre, simbolo, color in (
        ("COMPRA", "Compra", "triangle-up", "#22c55e"),
        ("LIBERADA", "Acciones liberadas", "triangle-up-open", "#22c55e"),
        ("VENTA", "Venta", "triangle-down", "#ef4444"),
    ):
        sel = mias[mias["tipo"] == tipo]
        if sel.empty:
            continue
        # El triángulo va sobre la línea, en el cierre de ese día (o el anterior si fue festivo)
        y = precios.reindex(sel["fecha"].dt.normalize(), method="ffill").fillna(precios.iloc[0])
        textos = []
        for _, o in sel.iterrows():
            texto = f"{nombre}: {o['titulos']:g} títulos"
            if o["total"] > 0 and o["titulos"] > 0:
                texto += f" a {formatear_moneda(o['total'] / o['titulos'])} (con gastos)"
            textos.append(texto)
        fig.add_trace(
            go.Scatter(
                x=sel["fecha"], y=y.values, name=nombre, mode="markers",
                marker=dict(symbol=simbolo, size=10, color=color, line=dict(width=1.5, color=color)),
                text=textos, hovertemplate="%{text}",
            )
        )

    lotes = df_lotes[df_lotes["Empresa"] == empresa] if not df_lotes.empty else df_lotes
    medio = 0.0
    if not lotes.empty and lotes["Títulos"].sum() > 0:
        medio = float(lotes["Coste Lote (€)"].sum() / lotes["Títulos"].sum())
        fig.add_hline(
            y=medio, line_dash="dash", line_color="#94A8C7",
            annotation_text=f"Precio medio {formatear_moneda(medio)}", annotation_position="top left",
        )

    valores = [precios.min(), precios.max()] + ([medio] if medio else [])
    fig.update_layout(
        template="plotly_dark", height=520, hovermode="x unified",
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        legend=dict(orientation="h", y=1.14, x=1, xanchor="right"), margin=dict(l=10, r=10, t=70, b=10),
    )
    fig.update_yaxes(range=[min(valores) * 0.9, max(valores) * 1.1], ticksuffix=" €")
    fig.update_xaxes(
        rangeslider_visible=True,
        rangeselector=dict(
            bgcolor="#0B1830", activecolor="#0088E8",
            buttons=[
                dict(count=3, label="3M", step="month", stepmode="backward"),
                dict(count=6, label="6M", step="month", stepmode="backward"),
                dict(count=1, label="1A", step="year", stepmode="backward"),
                dict(count=3, label="3A", step="year", stepmode="backward"),
                dict(step="all", label="Todo"),
            ],
        ),
    )
    st.plotly_chart(fig, use_container_width=True)
