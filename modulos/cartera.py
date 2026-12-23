import pandas as pd
import streamlit as st
from config_ui import PALETA_TWEENVEST
from modulos.evolucion_cartera import mostrar_evolucion_temporal
from modulos.graficos_dividendos import mostrar_graficos_dividendos_mensuales
from modulos.motor_cartera import (
    calcular_cartera_completa,
    obtener_cotizaciones_y_divisas,
    obtener_metricas_dividendos_5y,
)
from schema_db import Tablas
from utils import formatear_moneda, get_supabase

__all__ = ["mostrar_cartera"]


MESES_NOMBRES = [
    "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
    "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre",
]


def _mostrar_calendario_dividendos():
    """Muestra un calendario real (Ene-Dic) con los dividendos efectivamente cobrados en Supabase."""
    st.markdown("### 📆 Calendario Real de Dividendos Cobrados")
    st.caption("Solo importes reales registrados en `MovimientosDividendos`, sin estimaciones ni proyecciones.")

    try:
        supabase = get_supabase()
        acumulado = []
        inicio = 0
        lote = 1000
        while True:
            res = (
                supabase.table(Tablas.DIVIDENDOS)
                .select("fecha, empresa, bruto_ing, neto_ing, pais")
                .range(inicio, inicio + lote - 1)
                .execute()
            )
            datos = res.data or []
            acumulado.extend(datos)
            if len(datos) < lote:
                break
            inicio += lote
    except Exception as e:
        st.error(f"❌ Error al cargar `{Tablas.DIVIDENDOS}`: {e}")
        return

    if not acumulado:
        st.info("Todavía no hay dividendos registrados en `MovimientosDividendos`.")
        return

    df_cal = pd.DataFrame(acumulado)
    df_cal["fecha_dt"] = pd.to_datetime(df_cal["fecha"], errors="coerce")
    df_cal = df_cal.dropna(subset=["fecha_dt"]).copy()
    df_cal["anio"] = df_cal["fecha_dt"].dt.year.astype(int)
    df_cal["mes"] = df_cal["fecha_dt"].dt.month.astype(int)
    df_cal["dia"] = df_cal["fecha_dt"].dt.day.astype(int)
    df_cal["empresa"] = df_cal["empresa"].fillna("Sin especificar").astype(str).str.strip().str.upper()
    df_cal["bruto_ing"] = pd.to_numeric(df_cal["bruto_ing"], errors="coerce").fillna(0.0)
    df_cal["neto_ing"] = pd.to_numeric(df_cal["neto_ing"], errors="coerce").fillna(0.0)

    anios = sorted(df_cal["anio"].unique().tolist(), reverse=True)
    c1, c2 = st.columns([1.2, 1.8])
    with c1:
        anio_sel = st.selectbox("Año:", options=anios, index=0, key="cal_div_anio")
    with c2:
        tipo_imp = st.radio(
            "Mostrar importes en:",
            ["Neto (€)", "Bruto (€)"],
            horizontal=True,
            key="cal_div_tipo",
        )
    col_val = "neto_ing" if tipo_imp.startswith("Neto") else "bruto_ing"

    df_a = df_cal[df_cal["anio"] == anio_sel].copy()
    total_anio = float(df_a[col_val].sum())
    st.markdown(f"**Total cobrado en {anio_sel} ({tipo_imp}):** {formatear_moneda(total_anio)} · **{len(df_a)}** pagos")
    st.markdown("---")

    # Cuadrícula de 12 meses (3 filas x 4 columnas)
    for fila_idx in range(0, 12, 4):
        cols = st.columns(4)
        for j in range(4):
            mes_num = fila_idx + j + 1
            df_m = df_a[df_a["mes"] == mes_num].sort_values("dia")
            total_mes = float(df_m[col_val].sum())
            with cols[j]:
                with st.container(border=True):
                    st.markdown(f"**{MESES_NOMBRES[mes_num - 1]}**")
                    if df_m.empty:
                        st.caption("Sin cobros")
                    else:
                        st.markdown(
                            f"<span style='color:#00D4AA; font-size:1.05em; font-weight:700;'>{formatear_moneda(total_mes)}</span>",
                            unsafe_allow_html=True,
                        )
                        lineas = []
                        for _, r in df_m.iterrows():
                            lineas.append(f"`{int(r['dia']):02d}` · **{r['empresa']}** ({formatear_moneda(float(r[col_val]))})")
                        st.markdown("<br>".join(lineas), unsafe_allow_html=True)


def _color_positivo_negativo(val):
    """Aplica color verde a valores positivos y rojo a negativos en tablas pandas Styler."""
    try:
        n = float(val)
        if n > 0.005:
            return "color: #4ade80; font-weight: 600;"
        if n < -0.005:
            return "color: #f87171; font-weight: 600;"
    except Exception:
        pass
    return ""


def mostrar_cartera():
    """Vista principal de Mi Cartera con KPIs, posiciones activas, evolución, distribución, lotes, ventas y dividendos."""
    col_tit, col_btn = st.columns([4, 1])
    with col_tit:
        st.markdown("## Mi Cartera")
        st.markdown(
            "<p style='color: #8FA3C2; margin-top:-10px;'>Seguimiento en tiempo real con cálculo FIFO, scrips liberados y operaciones corporativas.</p>",
            unsafe_allow_html=True,
        )
    with col_btn:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("🔄 Actualizar precios", use_container_width=True):
            obtener_cotizaciones_y_divisas.clear()
            obtener_metricas_dividendos_5y.clear()
            st.rerun()

    with st.spinner("Calculando cartera y descargando cotizaciones en vivo..."):
        df_pos, df_lotes, df_ventas, meta = calcular_cartera_completa(cargar_cotizaciones=True)

    if meta.get("hora_precios"):
        st.caption(f"Precios actualizados a las **{meta['hora_precios']}** (caché 15 min).")

    for aviso in meta.get("avisos", []):
        st.warning(f"⚠️ {aviso}")

    if meta.get("sin_ticker"):
        with st.expander(f"ℹ️ {len(meta['sin_ticker'])} empresa(s) sin Ticker Yahoo configurado"):
            st.write(", ".join(meta["sin_ticker"]))

    if df_pos.empty:
        invertido_total = 0.0
        valor_total = 0.0
        plusvalia_latente = 0.0
        plusvalia_lat_pct = 0.0
        divs_netos_activas = 0.0
        rent_total_eur = 0.0
        rent_total_pct = 0.0
        hoy_eur = 0.0
        hoy_pct = 0.0
    else:
        invertido_total = float(df_pos["Invertido (€)"].sum())
        valor_total = float(df_pos["Valor Actual (€)"].sum())
        plusvalia_latente = valor_total - invertido_total
        plusvalia_lat_pct = (plusvalia_latente / invertido_total * 100.0) if invertido_total > 0 else 0.0
        divs_netos_activas = float(df_pos["Div. Netos (€)"].sum())
        rent_total_eur = plusvalia_latente + divs_netos_activas
        rent_total_pct = (rent_total_eur / invertido_total * 100.0) if invertido_total > 0 else 0.0
        hoy_eur = float(df_pos["Hoy (€)"].sum())
        valor_ayer = valor_total - hoy_eur
        hoy_pct = (hoy_eur / valor_ayer * 100.0) if valor_ayer > 0 else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        "Valor Total Cartera",
        formatear_moneda(valor_total),
        delta=f"Hoy: {formatear_moneda(hoy_eur)} ({hoy_pct:+.2f}%)".replace(".", ","),
    )
    k2.metric(
        "Capital Invertido",
        formatear_moneda(invertido_total),
        delta=f"{len(df_pos)} empresas activas",
        delta_color="off",
    )
    k3.metric(
        "Plusvalía Latente",
        formatear_moneda(plusvalia_latente),
        delta=f"{plusvalia_lat_pct:+.2f}%".replace(".", ","),
    )
    k4.metric(
        "Rentabilidad Total (con Divs)",
        formatear_moneda(rent_total_eur),
        delta=f"{rent_total_pct:+.2f}% (Divs: {formatear_moneda(divs_netos_activas)})",
    )

    st.markdown("<br>", unsafe_allow_html=True)

    # ==========================================
    # 📑 PESTAÑAS DE MI CARTERA
    # ==========================================
    tab_pos, tab_evo, tab_dist, tab_lotes, tab_ventas, tab_divs, tab_cal = st.tabs(
        [
            "📊 Posiciones Activas",
            "📈 Evolución Temporal",
            "🥧 Distribución por Peso Real",
            "🔍 Lotes FIFO (Auditoría)",
            "💰 Ventas Realizadas",
            "📅 Dividendos Mensuales",
            "📆 Calendario",
        ]
    )

    # -------------------------------------------------------------
    # TAB 1: POSICIONES ACTIVAS
    # -------------------------------------------------------------
    with tab_pos:
        if df_pos.empty:
            st.info("No tienes posiciones abiertas actualmente.")
        else:
            f1, f2, f3 = st.columns([2, 1, 1])
            busqueda = f1.text_input("🔍 Buscar empresa, ISIN o ticker...", placeholder="Ej. Iberdrola, PEP, ES01...")
            sectores_disp = ["Todos"] + sorted(df_pos["Sector"].dropna().unique().tolist())
            paises_disp = ["Todos"] + sorted(df_pos["País"].dropna().unique().tolist())
            filtro_sector = f2.selectbox("Sector", sectores_disp)
            filtro_pais = f3.selectbox("País", paises_disp)

            df_ver = df_pos.copy()
            if busqueda:
                q = busqueda.strip().lower()
                df_ver = df_ver[
                    df_ver["Empresa"].str.lower().str.contains(q, na=False)
                    | df_ver["ISIN"].str.lower().str.contains(q, na=False)
                    | df_ver["Ticker"].str.lower().str.contains(q, na=False)
                ]
            if filtro_sector != "Todos":
                df_ver = df_ver[df_ver["Sector"] == filtro_sector]
            if filtro_pais != "Todos":
                df_ver = df_ver[df_ver["País"] == filtro_pais]

            cols_tabla = [
                "Empresa",
                "Ticker",
                "Títulos",
                "Precio Medio (€)",
                "Precio Actual (€)",
                "Invertido (€)",
                "Valor Actual (€)",
                "Plusvalía (€)",
                "Plusvalía (%)",
                "Hoy (%)",
                "Peso (%)",
                "Div. Netos (€)",
                "Rent. Total (€)",
                "YoC 12m (%)",
            ]
            df_tabla = df_ver[cols_tabla].copy()

            estilo = (
                df_tabla.style.format(
                    {
                        "Títulos": "{:,.2f}",
                        "Precio Medio (€)": "{:,.2f} €",
                        "Precio Actual (€)": "{:,.2f} €",
                        "Invertido (€)": "{:,.2f} €",
                        "Valor Actual (€)": "{:,.2f} €",
                        "Plusvalía (€)": "{:+,.2f} €",
                        "Plusvalía (%)": "{:+.2f}%",
                        "Hoy (%)": "{:+.2f}%",
                        "Peso (%)": "{:.2f}%",
                        "Div. Netos (€)": "{:,.2f} €",
                        "Rent. Total (€)": "{:+,.2f} €",
                        "YoC 12m (%)": "{:.2f}%",
                    }
                )
                .map(
                    _color_positivo_negativo,
                    subset=["Plusvalía (€)", "Plusvalía (%)", "Hoy (%)", "Rent. Total (€)"],
                )
            )
            st.dataframe(estilo, use_container_width=True, hide_index=True, height=560)

            csv_cartera = df_ver.to_csv(index=False, sep=";").encode("utf-8-sig")
            st.download_button(
                label="⬇️ Descargar Cartera Actual (CSV)",
                data=csv_cartera,
                file_name="Mi_Cartera_Actual.csv",
                mime="text/csv",
            )

    # -------------------------------------------------------------
    # TAB 2: EVOLUCIÓN TEMPORAL (VALOR, SIMPLE, NO REALIZADA, TWR)
    # -------------------------------------------------------------
    with tab_evo:
        mostrar_evolucion_temporal()

    # -------------------------------------------------------------
    # TAB 3: DISTRIBUCIÓN POR PESO REAL EN €
    # -------------------------------------------------------------
    with tab_dist:
        if df_pos.empty:
            st.info("No hay posiciones activas para graficar.")
        else:
            modo_dist = st.radio(
                "Calcular distribución por:",
                ["Valor Actual (€)", "Capital Invertido (€)"],
                horizontal=True,
                key="dist_modo_calculo",
            )
            col_metrica = "Valor Actual (€)" if modo_dist == "Valor Actual (€)" else "Invertido (€)"
            etiqueta_modo = "Peso Real" if modo_dist == "Valor Actual (€)" else "Peso Invertido"

            with st.container(border=True):
                st.subheader(f"Top 15 Empresas en Cartera ({etiqueta_modo})")
                tot_top15 = df_pos[col_metrica].sum()
                df_top15 = (
                    df_pos.sort_values(col_metrica, ascending=False)
                    .head(15)[["Empresa", col_metrica]]
                    .copy()
                )
                df_top15["Peso (%)"] = (
                    (df_top15[col_metrica] / tot_top15 * 100).round(2) if tot_top15 > 0 else 0.0
                )
                st.vega_lite_chart(
                    df_top15,
                    {
                        "background": "transparent",
                        "height": 310,
                        "mark": {
                            "type": "bar",
                            "cornerRadiusTopLeft": 6,
                            "cornerRadiusTopRight": 6,
                            "color": "#00D4AA",
                            "tooltip": True,
                        },
                        "encoding": {
                            "x": {
                                "field": "Empresa",
                                "type": "nominal",
                                "sort": "-y",
                                "axis": {
                                    "labelColor": "#CBD5E1",
                                    "domainColor": "#1A315B",
                                    "tickColor": "#1A315B",
                                    "title": None,
                                    "labelAngle": -25,
                                },
                            },
                            "y": {
                                "field": col_metrica,
                                "type": "quantitative",
                                "axis": {
                                    "labelColor": "#CBD5E1",
                                    "gridColor": "#1A315B",
                                    "domainColor": "#1A315B",
                                    "tickColor": "#1A315B",
                                    "title": col_metrica,
                                    "titleColor": "#94A8C7",
                                    "format": ",.0f",
                                },
                            },
                            "tooltip": [
                                {"field": "Empresa", "type": "nominal"},
                                {"field": col_metrica, "type": "quantitative", "format": ",.2f"},
                                {"field": "Peso (%)", "type": "quantitative", "title": "% Cartera", "format": ".2f"},
                            ],
                        },
                        "config": {"view": {"stroke": "transparent"}},
                    },
                    use_container_width=True,
                    theme=None,
                )

                df_top10 = df_pos.sort_values(col_metrica, ascending=False).head(10)
                val_top10 = float(df_top10[col_metrica].sum())
                pct_top10 = (val_top10 / tot_top15 * 100.0) if tot_top15 > 0 else 0.0
                pct_resto = max(0.0, 100.0 - pct_top10)

                ct1, ct2, ct3 = st.columns(3)
                ct1.metric(
                    "Concentración Top 10",
                    f"{pct_top10:.2f}%".replace(".", ","),
                    help="Porcentaje acumulado que representan las 10 mayores posiciones sobre el total de la cartera.",
                )
                ct2.metric(f"Importe Top 10 ({etiqueta_modo})", formatear_moneda(val_top10))
                ct3.metric("Resto de la cartera", f"{pct_resto:.2f}%".replace(".", ","))

            col_g1, col_g2 = st.columns(2)

            with col_g1:
                with st.container(border=True):
                    st.subheader(f"{etiqueta_modo} por País (€)")
                    df_pais = df_pos.groupby("País", as_index=False)[col_metrica].sum()
                    tot_pais = df_pais[col_metrica].sum()
                    df_pais["Peso (%)"] = (df_pais[col_metrica] / tot_pais * 100).round(1) if tot_pais > 0 else 0.0
                    st.vega_lite_chart(
                        df_pais,
                        {
                            "background": "transparent",
                            "height": 290,
                            "mark": {"type": "arc", "innerRadius": 68, "cornerRadius": 4, "tooltip": True},
                            "encoding": {
                                "theta": {"field": col_metrica, "type": "quantitative"},
                                "color": {
                                    "field": "País",
                                    "type": "nominal",
                                    "scale": {"range": PALETA_TWEENVEST},
                                    "legend": {"orient": "right", "labelColor": "#E2E8F0", "labelFontSize": 12, "title": None},
                                },
                                "tooltip": [
                                    {"field": "País", "type": "nominal"},
                                    {"field": col_metrica, "type": "quantitative", "format": ",.2f"},
                                    {"field": "Peso (%)", "type": "quantitative", "title": "% Cartera"},
                                ],
                            },
                            "config": {"view": {"stroke": "transparent"}},
                        },
                        use_container_width=True,
                        theme=None,
                    )

            with col_g2:
                with st.container(border=True):
                    st.subheader(f"{etiqueta_modo} por Sector (€)")
                    df_sect = df_pos.groupby("Sector", as_index=False)[col_metrica].sum()
                    tot_sect = df_sect[col_metrica].sum()
                    df_sect["Peso (%)"] = (df_sect[col_metrica] / tot_sect * 100).round(1) if tot_sect > 0 else 0.0
                    st.vega_lite_chart(
                        df_sect,
                        {
                            "background": "transparent",
                            "height": 290,
                            "mark": {"type": "arc", "innerRadius": 68, "cornerRadius": 4, "tooltip": True},
                            "encoding": {
                                "theta": {"field": col_metrica, "type": "quantitative"},
                                "color": {
                                    "field": "Sector",
                                    "type": "nominal",
                                    "scale": {"range": PALETA_TWEENVEST},
                                    "legend": {"orient": "right", "labelColor": "#E2E8F0", "labelFontSize": 12, "title": None},
                                },
                                "tooltip": [
                                    {"field": "Sector", "type": "nominal"},
                                    {"field": col_metrica, "type": "quantitative", "format": ",.2f"},
                                    {"field": "Peso (%)", "type": "quantitative", "title": "% Cartera"},
                                ],
                            },
                            "config": {"view": {"stroke": "transparent"}},
                        },
                        use_container_width=True,
                        theme=None,
                    )

            with st.container(border=True):
                st.subheader(f"Análisis Detallado de Subsectores (Top 15 · {etiqueta_modo})")
                df_sub = df_pos.groupby("Subsector", as_index=False)[col_metrica].sum()
                tot_sub = df_sub[col_metrica].sum()
                df_sub["Peso (%)"] = (df_sub[col_metrica] / tot_sub * 100).round(2) if tot_sub > 0 else 0.0
                df_sub = df_sub.sort_values(col_metrica, ascending=False).head(15)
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
                                "field": "Peso (%)",
                                "type": "quantitative",
                                "axis": {
                                    "labelColor": "#CBD5E1",
                                    "gridColor": "#1A315B",
                                    "domainColor": "#1A315B",
                                    "tickColor": "#1A315B",
                                    "title": "% Cartera",
                                    "titleColor": "#94A8C7",
                                },
                            },
                            "tooltip": [
                                {"field": "Subsector", "type": "nominal"},
                                {"field": "Peso (%)", "type": "quantitative", "format": ".2f"},
                                {"field": col_metrica, "type": "quantitative", "format": ",.2f"},
                            ],
                        },
                        "config": {"view": {"stroke": "transparent"}},
                    },
                    use_container_width=True,
                    theme=None,
                )

            with st.container(border=True):
                st.subheader(f"Exposición por Divisa ({etiqueta_modo})")
                df_div = df_pos.groupby("Divisa", as_index=False)[col_metrica].sum()
                tot_div = df_div[col_metrica].sum()
                df_div["Peso (%)"] = (df_div[col_metrica] / tot_div * 100).round(1) if tot_div > 0 else 0.0
                st.vega_lite_chart(
                    df_div,
                    {
                        "background": "transparent",
                        "height": 330,
                        "mark": {"type": "arc", "innerRadius": 55, "cornerRadius": 4, "tooltip": True},
                        "encoding": {
                            "theta": {"field": col_metrica, "type": "quantitative"},
                            "color": {
                                "field": "Divisa",
                                "type": "nominal",
                                "scale": {"range": PALETA_TWEENVEST},
                                "legend": {"orient": "bottom", "labelColor": "#E2E8F0", "labelFontSize": 12, "title": None},
                            },
                            "tooltip": [
                                {"field": "Divisa", "type": "nominal"},
                                {"field": col_metrica, "type": "quantitative", "format": ",.2f"},
                                {"field": "Peso (%)", "type": "quantitative", "title": "% Cartera"},
                            ],
                        },
                        "config": {"view": {"stroke": "transparent"}},
                    },
                    use_container_width=True,
                    theme=None,
                )

    # -------------------------------------------------------------
    # TAB 3: INSPECTOR DE LOTES FIFO ABIERTOS
    # -------------------------------------------------------------
    with tab_lotes:
        st.subheader("Desglose Fiscal de Lotes Abiertos (FIFO + Scrips AL)")
        st.caption(
            "Aquí puedes verificar cómo cada compra y cada suscripción liberada a 0 € modifica los títulos y el precio medio de cada lote abierto."
        )
        if df_lotes.empty:
            st.info("No hay lotes abiertos.")
        else:
            empresas_lotes = ["Todas"] + sorted(df_lotes["Empresa"].unique().tolist())
            sel_emp_lote = st.selectbox("🏢 Filtrar lotes por empresa:", empresas_lotes)
            df_lotes_ver = df_lotes if sel_emp_lote == "Todas" else df_lotes[df_lotes["Empresa"] == sel_emp_lote]

            if sel_emp_lote != "Todas" and not df_lotes_ver.empty:
                tot_t = df_lotes_ver["Títulos"].sum()
                tot_c = df_lotes_ver["Coste Lote (€)"].sum()
                l1, l2, l3 = st.columns(3)
                l1.metric("Títulos Totales", f"{tot_t:,.4f}".rstrip("0").rstrip("."))
                l2.metric("Coste Total FIFO", formatear_moneda(tot_c))
                l3.metric("Precio Medio", formatear_moneda(tot_c / tot_t if tot_t > 0 else 0.0))

            st.dataframe(
                df_lotes_ver.style.format(
                    {
                        "Títulos": "{:,.4f}",
                        "Precio Medio Lote (€)": "{:,.4f} €",
                        "Coste Lote (€)": "{:,.2f} €",
                    }
                ),
                use_container_width=True,
                hide_index=True,
            )

    # -------------------------------------------------------------
    # TAB 4: HISTORIAL DE VENTAS REALIZADAS (FIFO)
    # -------------------------------------------------------------
    with tab_ventas:
        st.subheader("Ventas Realizadas y Plusvalías / Minusvalías (FIFO)")
        st.info(
            "📝 **Equivalencia de casillas en la Renta (Renta Web):**\n"
            "- **Casilla 0328** (*Importe global de las transmisiones efectuadas*) equivale al **Valor de transmisión (€)**.\n"
            "- **Casilla 0331** (*Valor de adquisición global de los valores transmitidos*) equivale al **Coste adquisición FIFO (€)**.\n"
            "- **Casillas 0332, 0336, 0339** (*Ganancias patrimoniales*) equivalen a la **Plusvalía realizada (€)**."
        )
        if df_ventas.empty:
            st.info("Todavía no hay ventas registradas en `MovimientosCompraVenta`.")
        else:
            tot_coste_v = float(df_ventas["Coste Adq. FIFO (€)"].sum())
            tot_trans_v = float(df_ventas["Valor Transmisión (€)"].sum())
            tot_plus_v = float(df_ventas["Plusvalía Realizada (€)"].sum())

            v1, v2, v3 = st.columns(3)
            v1.metric("Coste Adq. FIFO (Cas. 0331)", formatear_moneda(tot_coste_v))
            v2.metric("Valor Transmisión (Cas. 0328)", formatear_moneda(tot_trans_v))
            v3.metric(
                "Plusvalía Realizada (Cas. 0332/0336/0339)",
                formatear_moneda(tot_plus_v),
                delta=f"{(tot_plus_v / tot_coste_v * 100.0):+.2f}%" if tot_coste_v > 0 else "0,00%",
            )

            st.markdown("<br>", unsafe_allow_html=True)
            df_ventas_ver = df_ventas.rename(
                columns={
                    "Coste Adq. FIFO (€)": "Coste Adq. FIFO · Cas. 0331 (€)",
                    "Valor Transmisión (€)": "Valor Transmisión · Cas. 0328 (€)",
                    "Plusvalía Realizada (€)": "Plusvalía Realizada · Cas. 0332/36/39 (€)",
                }
            )
            st.dataframe(
                df_ventas_ver.style.format(
                    {
                        "Títulos Vendidos": "{:,.2f}",
                        "Coste Adq. FIFO · Cas. 0331 (€)": "{:,.2f} €",
                        "Valor Transmisión · Cas. 0328 (€)": "{:,.2f} €",
                        "Plusvalía Realizada · Cas. 0332/36/39 (€)": "{:+,.2f} €",
                        "Rentabilidad (%)": "{:+.2f}%",
                    }
                ).map(
                    _color_positivo_negativo,
                    subset=["Plusvalía Realizada · Cas. 0332/36/39 (€)", "Rentabilidad (%)"],
                ),
                use_container_width=True,
                hide_index=True,
            )

            csv_v = df_ventas_ver.to_csv(index=False, sep=";").encode("utf-8-sig")
            st.download_button(
                label="⬇️ Descargar Ventas FIFO (CSV)",
                data=csv_v,
                file_name="Ventas_Realizadas_FIFO.csv",
                mime="text/csv",
            )

    # -------------------------------------------------------------
    # TAB 5: EVOLUCIÓN Y COMPARATIVA MENSUAL DE DIVIDENDOS
    # -------------------------------------------------------------
    with tab_divs:
        mostrar_graficos_dividendos_mensuales()

        st.markdown("---")
        st.markdown("### 📊 Rentabilidad y Crecimiento de Dividendos por Acción")
        st.caption(
            "Estimación anual basada en los últimos 12 meses de Yahoo Finance (`Dividendo/Año`, `Dividendo/Mes`, `Crec. 5Y`) y tu coste real FIFO (`Rent. sobre Coste`)."
        )

        if df_pos.empty:
            st.info("No hay posiciones activas para mostrar la tabla de dividendos.")
        else:
            tickers_pos = tuple(df_pos["Ticker"].dropna().unique().tolist())
            with st.spinner("Calculando crecimiento de dividendo 5Y (Yahoo Finance)..."):
                metricas_div = obtener_metricas_dividendos_5y(tickers_pos)

            fx_map = meta.get("fx_a_eur", {"EUR": 1.0})
            filas_div_tbl = []

            for _, r in df_pos.iterrows():
                tk = str(r.get("Ticker") or "").strip()
                tit = float(r.get("Títulos") or 0.0)
                val_act = float(r.get("Valor Actual (€)") or 0.0)
                inv = float(r.get("Invertido (€)") or 0.0)
                info_d = metricas_div.get(tk, {})

                div_acc_orig = float(info_d.get("div_anual_accion") or 0.0)
                moneda_d = info_d.get("moneda") or str(r.get("Divisa") or "EUR").upper()
                tasa_fx = float(fx_map.get(moneda_d, 1.0))

                div_anio_eur = div_acc_orig * tasa_fx * tit
                div_mes_eur = div_anio_eur / 12.0
                yield_actual = (div_anio_eur / val_act * 100.0) if val_act > 0 else 0.0
                yoc_est = (div_anio_eur / inv * 100.0) if inv > 0 else 0.0
                cagr_5y = info_d.get("cagr_5y")

                filas_div_tbl.append(
                    {
                        "Acción": f"{r['Empresa']} ({tk})" if tk and tk != "—" else r["Empresa"],
                        "Rent. por Dividendo (%)": round(yield_actual, 2),
                        "Crec. Dividendo 5Y (%)": cagr_5y,
                        "Dividendo/Mes (€)": round(div_mes_eur, 2),
                        "Dividendo/Año (€)": round(div_anio_eur, 2),
                        "Rent. sobre Coste (%)": round(yoc_est, 2),
                    }
                )

            df_div_tbl = pd.DataFrame(filas_div_tbl).sort_values(
                by="Rent. sobre Coste (%)", ascending=False
            ).reset_index(drop=True)

            # Fila de totales ponderados de la cartera
            tot_div_anio = df_div_tbl["Dividendo/Año (€)"].sum()
            tot_div_mes = tot_div_anio / 12.0
            tot_yield = (tot_div_anio / valor_total * 100.0) if valor_total > 0 else 0.0
            tot_yoc = (tot_div_anio / invertido_total * 100.0) if invertido_total > 0 else 0.0

            df_cagr_val = df_div_tbl.dropna(subset=["Crec. Dividendo 5Y (%)"])
            if not df_cagr_val.empty and df_cagr_val["Dividendo/Año (€)"].sum() > 0:
                tot_cagr = (
                    (df_cagr_val["Crec. Dividendo 5Y (%)"] * df_cagr_val["Dividendo/Año (€)"]).sum()
                    / df_cagr_val["Dividendo/Año (€)"].sum()
                )
            else:
                tot_cagr = None

            fila_total = pd.DataFrame(
                [
                    {
                        "Acción": "Total de la cartera",
                        "Rent. por Dividendo (%)": round(tot_yield, 2),
                        "Crec. Dividendo 5Y (%)": round(tot_cagr, 2) if tot_cagr is not None else None,
                        "Dividendo/Mes (€)": round(tot_div_mes, 2),
                        "Dividendo/Año (€)": round(tot_div_anio, 2),
                        "Rent. sobre Coste (%)": round(tot_yoc, 2),
                    }
                ]
            )

            df_div_final = pd.concat([df_div_tbl, fila_total], ignore_index=True)

            st.dataframe(
                df_div_final.style.format(
                    {
                        "Rent. por Dividendo (%)": "{:.2f}%",
                        "Crec. Dividendo 5Y (%)": lambda v: "—" if pd.isna(v) else f"{v:+.2f}%",
                        "Dividendo/Mes (€)": "{:,.2f} €",
                        "Dividendo/Año (€)": "{:,.2f} €",
                        "Rent. sobre Coste (%)": "{:.2f}%",
                    }
                ).map(_color_positivo_negativo, subset=["Crec. Dividendo 5Y (%)"]),
                use_container_width=True,
                hide_index=True,
            )

    # -------------------------------------------------------------
    # TAB 7: CALENDARIO REAL DE DIVIDENDOS
    # -------------------------------------------------------------
    with tab_cal:
        _mostrar_calendario_dividendos()
