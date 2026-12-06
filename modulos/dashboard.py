
import pandas as pd
import streamlit as st
from config_ui import PALETA_TWEENVEST
from utils import get_supabase, formatear_moneda


def mostrar_dashboard():
    st.markdown("## Cuadro de Mando · MiCartera")
    st.markdown(
        "<p style='color: #94A8C7; margin-top:-10px;'>Visualización interactiva de tu diversificación y evolución histórica de dividendos.</p>",
        unsafe_allow_html=True,
    )

    try:
        supabase = get_supabase()

        with st.spinner("Sincronizando datos estratégicos..."):
            res_emp = (
                supabase.table("Empresas")
                .select("Sector, Subsector, Pais, NombreING, TickerYahoo")
                .execute()
            )
            df_dash = pd.DataFrame(res_emp.data) if res_emp.data else pd.DataFrame()

            try:
                res_div = (
                    supabase.table("MovimientosDividendos")
                    .select("fecha, empresa, bruto_ing, neto_ing, ejercicio_fiscal")
                    .execute()
                )
                df_divs_dash = pd.DataFrame(res_div.data) if res_div.data else pd.DataFrame()
            except Exception:
                df_divs_dash = pd.DataFrame()

        tab_resumen, tab_div, tab_pos = st.tabs(
            ["Resumen", "Dividendos Históricos", "Listado de Activos"]
        )

        # -------------------------------------------------------------
        # TAB 1: RESUMEN GENERAL
        # -------------------------------------------------------------
        with tab_resumen:
            if not df_dash.empty:
                total_div_hist = (
                    pd.to_numeric(df_divs_dash["bruto_ing"], errors="coerce").sum()
                    if not df_divs_dash.empty and "bruto_ing" in df_divs_dash.columns
                    else 0.0
                )

                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Total Empresas", len(df_dash))
                c2.metric("Sectores Diversificados", df_dash["Sector"].nunique())
                c3.metric("Países en Cartera", df_dash["Pais"].nunique())
                c4.metric("Dividendos Brutos (Hist.)", formatear_moneda(total_div_hist))

                st.markdown("<br>", unsafe_allow_html=True)
                col_g1, col_g2 = st.columns(2)

                with col_g1:
                    with st.container(border=True):
                        st.subheader("Diversificación por País")
                        df_pais = df_dash["Pais"].value_counts().reset_index()
                        df_pais.columns = ["País", "Cantidad"]
                        df_pais["Porcentaje"] = (
                            df_pais["Cantidad"] / df_pais["Cantidad"].sum() * 100
                        ).round(1)
                        st.vega_lite_chart(
                            df_pais,
                            {
                                "background": "transparent",
                                "height": 280,
                                "mark": {"type": "arc", "innerRadius": 65, "cornerRadius": 4, "tooltip": True},
                                "encoding": {
                                    "theta": {"field": "Cantidad", "type": "quantitative"},
                                    "color": {
                                        "field": "País",
                                        "type": "nominal",
                                        "scale": {"range": PALETA_TWEENVEST},
                                        "legend": {
                                            "orient": "right",
                                            "labelColor": "#E2E8F0",
                                            "labelFontSize": 12,
                                            "title": None,
                                        },
                                    },
                                    "tooltip": [
                                        {"field": "País", "type": "nominal"},
                                        {"field": "Cantidad", "type": "quantitative"},
                                        {"field": "Porcentaje", "type": "quantitative", "title": "% Cartera"},
                                    ],
                                },
                                "config": {"view": {"stroke": "transparent"}},
                            },
                            use_container_width=True,
                            theme=None,
                        )

                with col_g2:
                    with st.container(border=True):
                        st.subheader("Diversificación por Sector")
                        df_sect = df_dash["Sector"].value_counts().reset_index()
                        df_sect.columns = ["Sector", "Cantidad"]
                        df_sect["Porcentaje"] = (
                            df_sect["Cantidad"] / df_sect["Cantidad"].sum() * 100
                        ).round(1)
                        st.vega_lite_chart(
                            df_sect,
                            {
                                "background": "transparent",
                                "height": 280,
                                "mark": {"type": "arc", "innerRadius": 65, "cornerRadius": 4, "tooltip": True},
                                "encoding": {
                                    "theta": {"field": "Cantidad", "type": "quantitative"},
                                    "color": {
                                        "field": "Sector",
                                        "type": "nominal",
                                        "scale": {"range": PALETA_TWEENVEST},
                                        "legend": {
                                            "orient": "right",
                                            "labelColor": "#E2E8F0",
                                            "labelFontSize": 12,
                                            "title": None,
                                        },
                                    },
                                    "tooltip": [
                                        {"field": "Sector", "type": "nominal"},
                                        {"field": "Cantidad", "type": "quantitative"},
                                        {"field": "Porcentaje", "type": "quantitative", "title": "% Cartera"},
                                    ],
                                },
                                "config": {"view": {"stroke": "transparent"}},
                            },
                            use_container_width=True,
                            theme=None,
                        )

                with st.container(border=True):
                    st.subheader("Análisis Detallado de Subsectores (Top 15)")
                    df_sub = df_dash["Subsector"].value_counts().reset_index()
                    df_sub.columns = ["Subsector", "Empresas"]
                    df_sub = df_sub.sort_values("Empresas", ascending=False).head(15)
                    st.vega_lite_chart(
                        df_sub,
                        {
                            "background": "transparent",
                            "height": 320,
                            "mark": {
                                "type": "bar",
                                "cornerRadiusTopLeft": 6,
                                "cornerRadiusTopRight": 6,
                                "color": "#0088E8",
                                "tooltip": True,
                            },
                            "encoding": {
                                "x": {
                                    "field": "Subsector",
                                    "type": "nominal",
                                    "sort": "-y",
                                    "axis": {
                                        "labelColor": "#CBD5E1",
                                        "domainColor": "#1A315B",
                                        "tickColor": "#1A315B",
                                        "title": None,
                                        "labelAngle": -35,
                                    },
                                },
                                "y": {
                                    "field": "Empresas",
                                    "type": "quantitative",
                                    "axis": {
                                        "labelColor": "#CBD5E1",
                                        "gridColor": "#1A315B",
                                        "domainColor": "#1A315B",
                                        "tickColor": "#1A315B",
                                        "title": None,
                                    },
                                },
                            },
                            "config": {"view": {"stroke": "transparent"}},
                        },
                        use_container_width=True,
                        theme=None,
                    )
            else:
                st.info("Aún no tienes empresas en tu base de datos. Ve a 'Gestor de Empresas' para añadir las primeras.")

        # -------------------------------------------------------------
        # TAB 2: DIVIDENDOS HISTÓRICOS
        # -------------------------------------------------------------
        with tab_div:
            if not df_divs_dash.empty and "ejercicio_fiscal" in df_divs_dash.columns:
                df_divs_dash["bruto_ing"] = pd.to_numeric(df_divs_dash["bruto_ing"], errors="coerce").fillna(0)
                df_divs_dash["neto_ing"] = pd.to_numeric(df_divs_dash["neto_ing"], errors="coerce").fillna(0)
                df_anual = (
                    df_divs_dash.groupby("ejercicio_fiscal", as_index=False)[["bruto_ing", "neto_ing"]]
                    .sum()
                    .sort_values("ejercicio_fiscal")
                )
                df_anual["Año"] = df_anual["ejercicio_fiscal"].astype(str)

                with st.container(border=True):
                    col_t1, col_t2 = st.columns([3, 1])
                    col_t1.subheader("Dividendos Históricos por Año")
                    tipo_importe = col_t2.radio(
                        "Vista", ["Bruto (€)", "Neto (€)"], horizontal=True, label_visibility="collapsed"
                    )
                    campo_y = "bruto_ing" if tipo_importe == "Bruto (€)" else "neto_ing"

                    st.vega_lite_chart(
                        df_anual,
                        {
                            "background": "transparent",
                            "height": 320,
                            "mark": {
                                "type": "bar",
                                "width": 48,
                                "cornerRadiusTopLeft": 6,
                                "cornerRadiusTopRight": 6,
                                "color": "#0088E8",
                                "tooltip": True,
                            },
                            "encoding": {
                                "x": {
                                    "field": "Año",
                                    "type": "ordinal",
                                    "axis": {
                                        "labelColor": "#CBD5E1",
                                        "domainColor": "#1A315B",
                                        "tickColor": "#1A315B",
                                        "title": None,
                                        "labelAngle": 0,
                                    },
                                },
                                "y": {
                                    "field": campo_y,
                                    "type": "quantitative",
                                    "axis": {
                                        "labelColor": "#CBD5E1",
                                        "gridColor": "#1A315B",
                                        "domainColor": "#1A315B",
                                        "tickColor": "#1A315B",
                                        "title": None,
                                        "format": ",.0f",
                                    },
                                },
                                "tooltip": [
                                    {"field": "Año", "type": "ordinal"},
                                    {"field": campo_y, "type": "quantitative", "title": tipo_importe, "format": ",.2f"},
                                ],
                            },
                            "config": {"view": {"stroke": "transparent"}},
                        },
                        use_container_width=True,
                        theme=None,
                    )

                st.subheader("Últimos Dividendos Registrados")
                df_ultimos = df_divs_dash.sort_values(by="fecha", ascending=False).head(15)
                st.dataframe(df_ultimos, use_container_width=True, hide_index=True)
            else:
                st.info("Aún no hay movimientos de dividendos guardados en `MovimientosDividendos`.")

        # -------------------------------------------------------------
        # TAB 3: LISTADO DE ACTIVOS
        # -------------------------------------------------------------
        with tab_pos:
            if not df_dash.empty:
                filtro_txt = st.text_input(
                    "Buscar acción, sector o país...", placeholder="Ej. USA, Iberdrola, Salud..."
                )
                df_filtrado = df_dash.copy()
                if filtro_txt:
                    mask = df_filtrado.apply(lambda r: filtro_txt.lower() in str(r.values).lower(), axis=1)
                    df_filtrado = df_filtrado[mask]
                st.dataframe(df_filtrado.sort_values(by="Sector"), use_container_width=True, hide_index=True)
            else:
                st.info("No hay activos registrados todavía.")

    except Exception as e:
        st.error(f"⚠️ Error al cargar el Dashboard: {e}")
