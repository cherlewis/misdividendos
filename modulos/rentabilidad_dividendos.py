from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from modulos.evolucion_cartera import _construir_serie_diaria_cartera
from modulos.graficos_dividendos import _cargar_dividendos_supabase
from utils import formatear_moneda


def _tabla_anual(df_divs: pd.DataFrame, serie: pd.DataFrame, columna: str) -> pd.DataFrame:
    """Una fila por año desde la primera compra: cobrado, valor e invertido al cierre y ratios."""
    cierre = serie.sort_values("Fecha").groupby(serie["Fecha"].dt.year).last()
    divs = df_divs.groupby("anio")[columna].sum()

    t = pd.DataFrame(
        {
            "Dividendos (€)": divs.reindex(cierre.index, fill_value=0.0),
            "Invertido (€)": cierre["Invertido (€)"],
            "Valor cartera (€)": cierre["Valor Cartera (€)"],
        }
    )
    t["Rent. por dividendo (%)"] = t["Dividendos (€)"] / t["Valor cartera (€)"].where(t["Valor cartera (€)"] > 0) * 100
    t["Rent. sobre coste (%)"] = t["Dividendos (€)"] / t["Invertido (€)"].where(t["Invertido (€)"] > 0) * 100
    previo = t["Dividendos (€)"].shift()
    t["Crecimiento anual (%)"] = (t["Dividendos (€)"] / previo.where(previo > 0) - 1) * 100
    t.index.name = "Año"
    return t


def _crecimiento_5a(t: pd.DataFrame, inicio: pd.Timestamp):
    """CAGR de los dividendos en hasta 5 años, usando solo años completos."""
    primero = inicio.year if (inicio.month == 1) else inicio.year + 1
    completos = t[(t.index >= primero) & (t.index < date.today().year) & (t["Dividendos (€)"] > 0)]
    if completos.empty:
        return None
    fin = completos.index.max()
    base = completos[completos.index >= fin - 5].index.min()
    if fin == base:
        return None
    ratio = completos.at[fin, "Dividendos (€)"] / completos.at[base, "Dividendos (€)"]
    return (ratio ** (1 / (fin - base)) - 1) * 100, base, fin


def _pct(v) -> str:
    return "—" if pd.isna(v) else f"{v:.2f} %".replace(".", ",")


def _grafico(t: pd.DataFrame, inicio: pd.Timestamp) -> go.Figure:
    """Arriba las rentabilidades; abajo lo cobrado cada año con su crecimiento encima."""
    hoy = date.today().year
    x = [f"{a} (en curso)" if a == hoy else str(a) for a in t.index]
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, row_heights=[0.55, 0.45], vertical_spacing=0.12,
        subplot_titles=("Rentabilidad (%)", "Dividendos cobrados y crecimiento"),
    )

    coste, div = t["Rent. sobre coste (%)"], t["Rent. por dividendo (%)"]
    for col, otra, nombre, color, relleno in (
        ("Rent. sobre coste (%)", div, "Sobre coste", "#22c55e", "rgba(34,197,94,0.10)"),
        ("Rent. por dividendo (%)", coste, "Por dividendo", "#00aaff", "rgba(0,170,255,0.12)"),
    ):
        # La etiqueta de la línea más alta va encima; si coinciden, se escribe una sola vez
        es_coste = nombre == "Sobre coste"
        arriba = [(v >= o) if es_coste else (v > o) for v, o in zip(t[col], otra)]
        textos = ["" if not es_coste and _pct(v) == _pct(o) else _pct(v) for v, o in zip(t[col], otra)]
        fig.add_trace(
            go.Scatter(
                x=x, y=t[col], name=nombre, mode="lines+markers+text",
                line=dict(color=color, width=3, shape="spline", smoothing=0.6),
                marker=dict(size=9, color="#061024", line=dict(color=color, width=3)),
                fill="tozeroy", fillcolor=relleno,
                text=textos, textposition=["top center" if a else "bottom center" for a in arriba], textfont=dict(color=color, size=12),
                hovertemplate="%{y:.2f} %",
            ),
            row=1, col=1,
        )

    # El primer año completo no se compara con un año de inicio parcial
    etiquetas = []
    for anio, fila in t.iterrows():
        texto = formatear_moneda(fila["Dividendos (€)"])
        crec = fila["Crecimiento anual (%)"]
        parcial = inicio.month > 1 and anio == inicio.year + 1
        if pd.notna(crec) and not parcial:
            color = "#4ade80" if crec >= 0 else "#f87171"
            signo = "▲" if crec >= 0 else "▼"
            texto += f"<br><span style='color:{color}'>{signo} {abs(crec):.0f} %</span>"
        etiquetas.append(texto)

    fig.add_trace(
        go.Bar(
            x=x, y=t["Dividendos (€)"], name="Cobrado", width=0.45, showlegend=False,
            marker=dict(
                color=["rgba(143,87,255,0.45)" if a == hoy else "#8f57ff" for a in t.index],
                cornerradius=8,
            ),
            text=etiquetas, textposition="outside", cliponaxis=False, hovertemplate="%{y:,.2f} €",
        ),
        row=2, col=1,
    )

    fig.update_yaxes(visible=False)
    fig.update_yaxes(range=[0, float(t[["Rent. sobre coste (%)", "Rent. por dividendo (%)"]].max().max()) * 1.25], row=1, col=1)
    fig.update_yaxes(range=[0, float(t["Dividendos (€)"].max()) * 1.35], row=2, col=1)
    fig.update_xaxes(type="category", showgrid=False)
    fig.update_layout(
        template="plotly_dark", height=580, hovermode="x unified",
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        legend=dict(orientation="h", y=1.1, x=0), margin=dict(l=10, r=10, t=60, b=10),
    )
    return fig


def mostrar_rentabilidad_dividendos():
    st.markdown("### 💶 Rentabilidad por dividendo de la cartera")
    try:
        df_divs = _cargar_dividendos_supabase()
        serie, error = _construir_serie_diaria_cartera()
    except Exception as e:
        st.error(f"❌ No se pudieron cargar los datos: {e}")
        return
    if df_divs.empty or error or serie.empty:
        st.info(error or "Faltan dividendos o movimientos para calcularlo.")
        return

    tipo = st.radio("Dividendos:", ["Brutos", "Netos"], horizontal=True, key="rent_div_tipo")
    t = _tabla_anual(df_divs, serie, "bruto_ing" if tipo == "Brutos" else "neto_ing")
    anio = int(t.index.max())
    actual = t.loc[anio]
    crecimiento = _crecimiento_5a(t, serie["Fecha"].min())

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(f"Cobrado en {anio}", formatear_moneda(actual["Dividendos (€)"]))
    k2.metric("Rent. por dividendo", _pct(actual["Rent. por dividendo (%)"]))
    k3.metric("Rent. sobre coste", _pct(actual["Rent. sobre coste (%)"]))
    if crecimiento:
        cagr, base, fin = crecimiento
        k4.metric(f"Crecimiento anual {base}–{fin}", _pct(cagr))
    else:
        k4.metric("Crecimiento anual (5 años)", "—", help="Hacen falta dos años completos.")

    fig = _grafico(t, serie["Fecha"].min())
    st.plotly_chart(fig, use_container_width=True)

    formato = {c: "{:,.2f} €" for c in ("Dividendos (€)", "Invertido (€)", "Valor cartera (€)")}
    formato.update({c: _pct for c in t.columns if "(%)" in c})
    st.dataframe(t.reset_index().style.format(formato), use_container_width=True, hide_index=True)
    st.caption(
        "Rentabilidades = dividendos cobrados en el año / valor o coste al cierre de ese año (hoy, el año en curso)."
    )
