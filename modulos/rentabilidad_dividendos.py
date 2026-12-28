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

    x = [f"{a} (en curso)" if a == date.today().year else str(a) for a in t.index]
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(
        go.Bar(x=x, y=t["Crecimiento anual (%)"], name="Crecimiento anual", marker_color="#8f57ff", opacity=0.55),
        secondary_y=True,
    )
    for col, nombre, color in (
        ("Rent. por dividendo (%)", "Rent. por dividendo", "#00aaff"),
        ("Rent. sobre coste (%)", "Rent. sobre coste", "#22c55e"),
    ):
        fig.add_trace(go.Scatter(x=x, y=t[col], name=nombre, mode="lines+markers", line=dict(color=color, width=3)))
    fig.update_yaxes(title_text="Rentabilidad (%)", rangemode="tozero", secondary_y=False)
    fig.update_yaxes(title_text="Crecimiento (%)", showgrid=False, secondary_y=True)
    fig.update_layout(
        template="plotly_dark", height=420, hovermode="x unified", xaxis_type="category",
        legend=dict(orientation="h", y=1.12), margin=dict(l=10, r=10, t=40, b=10),
    )
    st.plotly_chart(fig, use_container_width=True)

    formato = {c: "{:,.2f} €" for c in ("Dividendos (€)", "Invertido (€)", "Valor cartera (€)")}
    formato.update({c: _pct for c in t.columns if "(%)" in c})
    st.dataframe(t.reset_index().style.format(formato), use_container_width=True, hide_index=True)
    st.caption(
        "Rentabilidades = dividendos cobrados en el año / valor o coste al cierre de ese año (hoy, el año en curso)."
    )
