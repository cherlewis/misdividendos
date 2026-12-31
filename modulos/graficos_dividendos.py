from datetime import datetime
import pandas as pd
import plotly.express as px
import streamlit as st
from schema_db import Tablas
from utils import formatear_moneda, get_supabase


MESES_ES = [
    "Ene", "Feb", "Mar", "Abr", "May", "Jun",
    "Jul", "Ago", "Sep", "Oct", "Nov", "Dic",
]

# Unificación de nombres históricos / alias de una misma empresa
ALIAS_EMPRESAS = {
    "R.E.C.(RED)": "REDEIA",
    "RED ELECTRICA(RED)": "REDEIA",
    "RED ELECTRICA(REE)": "REDEIA",
    "RED ELECTRICA": "REDEIA",
    "RED ELÉCTRICA": "REDEIA",
}


@st.cache_data(ttl=300, show_spinner=False)
def _cargar_dividendos_supabase() -> pd.DataFrame:
    """Descarga todos los registros de MovimientosDividendos paginando de 1000 en 1000."""
    supabase = get_supabase()
    acumulado = []
    inicio = 0
    lote = 1000
    while True:
        res = (
            supabase.table(Tablas.DIVIDENDOS)
            .select("fecha, empresa, bruto_ing, neto_ing, ejercicio_fiscal")
            .range(inicio, inicio + lote - 1)
            .execute()
        )
        datos = res.data or []
        acumulado.extend(datos)
        if len(datos) < lote:
            break
        inicio += lote

    if not acumulado:
        return pd.DataFrame()

    df = pd.DataFrame(acumulado)
    df["fecha_dt"] = pd.to_datetime(df["fecha"], errors="coerce")
    df = df.dropna(subset=["fecha_dt"]).copy()
    df["anio"] = df["fecha_dt"].dt.year.astype(int)
    df["mes_num"] = df["fecha_dt"].dt.month.astype(int)
    df["mes_nombre"] = df["mes_num"].apply(lambda m: MESES_ES[m - 1])
    df["empresa"] = (
        df["empresa"]
        .fillna("Sin especificar")
        .astype(str)
        .str.strip()
        .str.upper()
        .replace(ALIAS_EMPRESAS)
    )
    df["bruto_ing"] = pd.to_numeric(df["bruto_ing"], errors="coerce").fillna(0.0)
    df["neto_ing"] = pd.to_numeric(df["neto_ing"], errors="coerce").fillna(0.0)
    return df


def mostrar_graficos_dividendos_mensuales():
    """
    Muestra gráficos de dividendos con Plotly:
      1) Dividendos por mes del año en curso (Ene - Dic).
      2) Comparativa mensual de todos los años (barras agrupadas por mes).
      3) Comparativa anual + resumen CAGR/YoY.
      4) Dividendos anuales por empresa: barras (€ + %), gráfico Donut (%) y tabla pivotada.
    """
    st.markdown("### 📅 Evolución Mensual de Dividendos")

    try:
        df = _cargar_dividendos_supabase()
    except Exception as e:
        st.error(f"❌ Error al cargar `{Tablas.DIVIDENDOS}` para los gráficos: {e}")
        return

    if df.empty:
        st.info("Todavía no hay dividendos registrados en la base de datos para generar los gráficos.")
        return

    col_opt1, col_opt2, col_opt3 = st.columns([1.2, 1.2, 2.0])
    with col_opt1:
        tipo_importe = st.radio(
            "Mostrar importes en:",
            ["Neto (€)", "Bruto (€)"],
            horizontal=True,
            key="graf_div_tipo_importe",
        )
    col_val = "neto_ing" if tipo_importe.startswith("Neto") else "bruto_ing"
    etiqueta_val = "Dividendo Neto (€)" if tipo_importe.startswith("Neto") else "Dividendo Bruto (€)"

    anios_disponibles = sorted(df["anio"].unique().tolist(), reverse=True)
    anio_actual = datetime.now().year
    anio_default = anio_actual if anio_actual in anios_disponibles else anios_disponibles[0]

    with col_opt2:
        anio_sel = st.selectbox(
            "Año del primer gráfico:",
            options=anios_disponibles,
            index=anios_disponibles.index(anio_default),
            key="graf_div_anio_actual",
        )

    with col_opt3:
        anios_comp = st.multiselect(
            "Años a comparar (segundo gráfico):",
            options=sorted(anios_disponibles),
            default=sorted(anios_disponibles),
            key="graf_div_anios_comp",
        )

    # ---------------------------------------------------------
    # GRÁFICO 1: Dividendos por mes del año seleccionado (2026)
    # ---------------------------------------------------------
    df_anio = (
        df[df["anio"] == anio_sel]
        .groupby("mes_num", as_index=False)[col_val]
        .sum()
    )
    base_meses = pd.DataFrame({"mes_num": list(range(1, 13)), "mes_nombre": MESES_ES})
    df_g1 = base_meses.merge(df_anio, on="mes_num", how="left").fillna({col_val: 0.0})

    total_anio = df_g1[col_val].sum()
    media_mensual = total_anio / 12.0
    st.markdown(
        f"**{anio_sel}** · Total: **{formatear_moneda(total_anio)}** · Media mensual: **{formatear_moneda(media_mensual)}**"
    )

    fig1 = px.bar(
        df_g1,
        x="mes_nombre",
        y=col_val,
        text=df_g1[col_val].apply(lambda v: f"{v:,.0f} €".replace(",", ".") if v > 0 else ""),
        title=f"Dividendos por mes — {anio_sel} ({tipo_importe})",
        labels={"mes_nombre": "Mes", col_val: etiqueta_val},
        color_discrete_sequence=["#2E86DE"],
    )
    fig1.update_traces(textposition="outside", hovertemplate="<b>%{x}</b><br>%{y:,.2f} €<extra></extra>")
    fig1.update_layout(
        xaxis={"categoryorder": "array", "categoryarray": MESES_ES},
        yaxis_title=etiqueta_val,
        xaxis_title="",
        margin=dict(t=50, b=20, l=20, r=20),
        height=380,
    )
    st.plotly_chart(fig1, use_container_width=True)

    # ---------------------------------------------------------
    # GRÁFICO 2: Comparativa mensual de todos los años
    # ---------------------------------------------------------
    if anios_comp:
        df_comp = (
            df[df["anio"].isin(anios_comp)]
            .groupby(["anio", "mes_num"], as_index=False)[col_val]
            .sum()
        )
        grid = pd.MultiIndex.from_product(
            [sorted(anios_comp), list(range(1, 13))],
            names=["anio", "mes_num"],
        ).to_frame(index=False)
        grid["mes_nombre"] = grid["mes_num"].apply(lambda m: MESES_ES[m - 1])
        df_g2 = grid.merge(df_comp, on=["anio", "mes_num"], how="left").fillna({col_val: 0.0})
        df_g2["Año"] = df_g2["anio"].astype(str)

        fig2 = px.bar(
            df_g2,
            x="mes_nombre",
            y=col_val,
            color="Año",
            barmode="group",
            title=f"Comparativa mensual por año ({tipo_importe})",
            labels={"mes_nombre": "Mes", col_val: etiqueta_val, "Año": "Año"},
            color_discrete_sequence=px.colors.qualitative.Set2,
        )
        fig2.update_traces(hovertemplate="<b>%{x} (%{fullData.name})</b><br>%{y:,.2f} €<extra></extra>")
        fig2.update_layout(
            xaxis={"categoryorder": "array", "categoryarray": MESES_ES},
            yaxis_title=etiqueta_val,
            xaxis_title="",
            legend_title_text="Año",
            margin=dict(t=50, b=20, l=20, r=20),
            height=420,
        )
        st.plotly_chart(fig2, use_container_width=True)
    else:
        st.info("Selecciona al menos un año para ver la comparativa mensual.")

    # ---------------------------------------------------------
    # GRÁFICO 3: Comparativa anual (todos los años con datos)
    # ---------------------------------------------------------
    df_anual = (
        df.groupby("anio", as_index=False)[col_val]
        .sum()
        .sort_values("anio")
    )
    df_anual["Año"] = df_anual["anio"].astype(str)

    fig3 = px.bar(
        df_anual,
        x="Año",
        y=col_val,
        text=df_anual[col_val].apply(lambda v: f"{v:,.0f} €".replace(",", ".") if v > 0 else ""),
        title=f"Comparativa anual de dividendos — Todos los años ({tipo_importe})",
        labels={"Año": "Año", col_val: etiqueta_val},
        color_discrete_sequence=["#00B894"],
    )
    fig3.update_traces(textposition="outside", hovertemplate="<b>%{x}</b><br>%{y:,.2f} €<extra></extra>")
    fig3.update_layout(
        xaxis={"type": "category"},
        yaxis_title=etiqueta_val,
        xaxis_title="",
        margin=dict(t=50, b=20, l=20, r=20),
        height=380,
    )
    st.plotly_chart(fig3, use_container_width=True)

    # ---------------------------------------------------------
    # RESUMEN DE CRECIMIENTO: AÑO A AÑO Y CAGR (PRIMER -> ÚLTIMO)
    # ---------------------------------------------------------
    if len(df_anual) >= 2:
        df_anual_calc = df_anual.sort_values("anio").reset_index(drop=True).copy()
        df_anual_calc["Var. YoY (%)"] = df_anual_calc[col_val].pct_change() * 100.0

        anio_ini = int(df_anual_calc.loc[0, "anio"])
        anio_fin = int(df_anual_calc.loc[len(df_anual_calc) - 1, "anio"])
        val_ini = float(df_anual_calc.loc[0, col_val])
        val_fin = float(df_anual_calc.loc[len(df_anual_calc) - 1, col_val])
        n_periodos = anio_fin - anio_ini

        cagr_total = None
        if n_periodos > 0 and val_ini > 0 and val_fin > 0:
            cagr_total = ((val_fin / val_ini) ** (1.0 / n_periodos) - 1.0) * 100.0

        var_acum = ((val_fin - val_ini) / val_ini * 100.0) if val_ini > 0 else None

        m1, m2, m3 = st.columns(3)
        m1.metric(
            f"CAGR ({anio_ini} → {anio_fin})",
            f"{cagr_total:+.2f}%".replace(".", ",") if cagr_total is not None else "—",
            help=f"Tasa anual compuesta en {n_periodos} años ({formatear_moneda(val_ini)} → {formatear_moneda(val_fin)}).",
        )
        m2.metric(
            f"Variación acumulada ({anio_ini} → {anio_fin})",
            f"{var_acum:+.2f}%".replace(".", ",") if var_acum is not None else "—",
        )
        ultimo_yoy = df_anual_calc.loc[len(df_anual_calc) - 1, "Var. YoY (%)"]
        m3.metric(
            f"Último salto ({anio_fin - 1} → {anio_fin})",
            f"{ultimo_yoy:+.2f}%".replace(".", ",") if pd.notna(ultimo_yoy) else "—",
        )

        df_yoy_tbl = pd.DataFrame(
            {
                "Periodo": [
                    f"{int(df_anual_calc.loc[i - 1, 'anio'])} → {int(df_anual_calc.loc[i, 'anio'])}"
                    for i in range(1, len(df_anual_calc))
                ],
                "Anterior (€)": [
                    round(float(df_anual_calc.loc[i - 1, col_val]), 2)
                    for i in range(1, len(df_anual_calc))
                ],
                "Actual (€)": [
                    round(float(df_anual_calc.loc[i, col_val]), 2)
                    for i in range(1, len(df_anual_calc))
                ],
                "Variación (%)": [
                    round(float(df_anual_calc.loc[i, "Var. YoY (%)"]), 2)
                    if pd.notna(df_anual_calc.loc[i, "Var. YoY (%)"])
                    else None
                    for i in range(1, len(df_anual_calc))
                ],
            }
        )

        st.dataframe(
            df_yoy_tbl.style.format(
                {
                    "Anterior (€)": "{:,.2f} €",
                    "Actual (€)": "{:,.2f} €",
                    "Variación (%)": lambda v: "—" if pd.isna(v) else f"{v:+.2f}%",
                }
            ),
            use_container_width=True,
            hide_index=True,
        )

    # ---------------------------------------------------------
    # GRÁFICO Y TABLA: DIVIDENDOS ANUALES POR EMPRESA (€ y %)
    # ---------------------------------------------------------
    st.markdown("---")
    st.markdown(f"#### 🏢 Dividendos Anuales por Empresa ({tipo_importe})")
    st.caption(
        "Compara cuánto aporta cada empresa en euros y qué porcentaje representa sobre el total de dividendos."
    )

    fe1, fe2 = st.columns([1.2, 1.2])
    with fe1:
        anio_emp_sel = st.selectbox(
            "Año para los gráficos por empresa:",
            options=["Todos los años"] + [str(a) for a in anios_disponibles],
            key="graf_div_emp_anio",
        )
    with fe2:
        top_n_emp = st.slider(
            "Top empresas en los gráficos:",
            min_value=5,
            max_value=30,
            value=15,
            step=5,
            key="graf_div_emp_topn",
        )

    df_emp_base = df if anio_emp_sel == "Todos los años" else df[df["anio"] == int(anio_emp_sel)]
    df_emp_full = (
        df_emp_base.groupby("empresa", as_index=False)[col_val]
        .sum()
        .sort_values(col_val, ascending=False)
        .reset_index(drop=True)
    )
    total_periodo_emp = float(df_emp_full[col_val].sum())
    df_emp_full["pct"] = (
        (df_emp_full[col_val] / total_periodo_emp * 100.0) if total_periodo_emp > 0 else 0.0
    )

    df_emp_rank = df_emp_full.head(top_n_emp).copy()

    if not df_emp_rank.empty:
        col_g_bar, col_g_pie = st.columns([1.25, 1.0])

        with col_g_bar:
            df_bar_plot = df_emp_rank.sort_values(col_val, ascending=True).copy()
            fig_emp = px.bar(
                df_bar_plot,
                x=col_val,
                y="empresa",
                orientation="h",
                custom_data=["pct"],
                text=df_bar_plot.apply(
                    lambda r: f"{r[col_val]:,.0f} € ({r['pct']:.1f}%)".replace(",", ".")
                    if r[col_val] > 0
                    else "",
                    axis=1,
                ),
                title=f"Top {len(df_emp_rank)} empresas — {anio_emp_sel} ({tipo_importe})",
                labels={"empresa": "Empresa", col_val: etiqueta_val},
                color_discrete_sequence=["#60A5FA"],
            )
            fig_emp.update_traces(
                textposition="outside",
                hovertemplate="<b>%{y}</b><br>%{x:,.2f} €<br>Peso: <b>%{customdata[0]:.2f}%</b><extra></extra>",
            )
            fig_emp.update_layout(
                xaxis_title=etiqueta_val,
                yaxis_title="",
                margin=dict(t=50, b=20, l=20, r=55),
                height=max(360, 28 * len(df_emp_rank) + 90),
            )
            st.plotly_chart(fig_emp, use_container_width=True)

        with col_g_pie:
            df_pie_plot = df_emp_full.head(top_n_emp)[["empresa", col_val, "pct"]].copy()
            resto_df = df_emp_full.iloc[top_n_emp:]
            if not resto_df.empty and float(resto_df[col_val].sum()) > 0:
                val_resto = float(resto_df[col_val].sum())
                pct_resto = float(resto_df["pct"].sum())
                df_pie_plot = pd.concat(
                    [
                        df_pie_plot,
                        pd.DataFrame(
                            [{"empresa": "OTRAS", col_val: val_resto, "pct": pct_resto}]
                        ),
                    ],
                    ignore_index=True,
                )

            fig_pie = px.pie(
                df_pie_plot,
                names="empresa",
                values=col_val,
                hole=0.52,
                title=f"% sobre el total de dividendos — {anio_emp_sel}",
                color_discrete_sequence=px.colors.qualitative.Set3,
            )
            fig_pie.update_traces(
                textposition="inside",
                textinfo="percent",
                hovertemplate="<b>%{label}</b><br>%{value:,.2f} €<br>Porcentaje: <b>%{percent}</b><extra></extra>",
            )
            fig_pie.update_layout(
                margin=dict(t=50, b=20, l=10, r=10),
                height=max(360, 28 * len(df_emp_rank) + 90),
                legend=dict(orientation="v", yanchor="middle", y=0.5, font=dict(size=11)),
            )
            st.plotly_chart(fig_pie, use_container_width=True)

    # Tabla pivotada Empresa x Año
    piv = df.pivot_table(
        index="empresa",
        columns="anio",
        values=col_val,
        aggfunc="sum",
        fill_value=0.0,
    )
    cols_anios_ord = sorted(piv.columns.tolist())

    # Si se selecciona un año concreto, filtramos también la tabla a ese año
    if anio_emp_sel != "Todos los años":
        anio_obj = int(anio_emp_sel)
        if anio_obj in piv.columns:
            piv = piv[[anio_obj]].copy()
            cols_anios_ord = [anio_obj]
    else:
        piv = piv[cols_anios_ord]

    piv["Total (€)"] = piv.sum(axis=1)
    piv = piv.sort_values("Total (€)", ascending=False)

    total_global_emp = piv["Total (€)"].sum()
    piv["Peso (%)"] = (
        (piv["Total (€)"] / total_global_emp * 100.0) if total_global_emp > 0 else 0.0
    )

    fila_tot_emp = {c: piv[c].sum() for c in cols_anios_ord}
    fila_tot_emp["Total (€)"] = total_global_emp
    fila_tot_emp["Peso (%)"] = 100.0 if total_global_emp > 0 else 0.0

    piv_reset = piv.reset_index().rename(columns={"empresa": "Empresa"})
    piv_reset["Empresa"] = piv_reset["Empresa"].astype(str)
    cols_anio_str = [str(a) for a in cols_anios_ord]
    piv_reset.columns = ["Empresa"] + cols_anio_str + ["Total (€)", "Peso (%)"]

    fila_total_df = pd.DataFrame(
        [
            ["TOTAL"]
            + [fila_tot_emp[a] for a in cols_anios_ord]
            + [fila_tot_emp["Total (€)"], fila_tot_emp["Peso (%)"]]
        ],
        columns=piv_reset.columns,
    )
    df_piv_final = pd.concat([piv_reset, fila_total_df], ignore_index=True)

    formato_cols = {c: "{:,.2f} €" for c in cols_anio_str + ["Total (€)"]}
    formato_cols["Peso (%)"] = "{:.2f}%"

    st.dataframe(
        df_piv_final.style.format(formato_cols),
        use_container_width=True,
        hide_index=True,
    )
