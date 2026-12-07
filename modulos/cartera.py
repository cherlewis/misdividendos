import pandas as pd
import streamlit as st
from config_ui import PALETA_TWEENVEST
from modulos.motor_cartera import (
    calcular_cartera_completa,
    obtener_cotizaciones_y_divisas,
)
from utils import formatear_moneda


def _color_positivo_negativo(val):
    try:
        num = float(val)
        if num > 0.005:
            return "color: #4ade80; font-weight: 600;"
        if num < -0.005:
            return "color: #f87171; font-weight: 600;"
    except Exception:
        pass
    return "color: #94A8C7;"


def mostrar_cartera():
    # Cabecera + botón de refresco rápido de Yahoo Finance
    col_head, col_btn = st.columns([3.5, 1])
    with col_head:
        st.markdown("## Mi Cartera · Posiciones en Tiempo Real")
        st.markdown(
            "<p style='color: #94A8C7; margin-top:-10px;'>Calculada automáticamente desde <code>MovimientosCompraVenta</code> con motor FIFO y reparto proporcional de scrips liberados.</p>",
            unsafe_allow_html=True,
        )
    with col_btn:
        st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)
        if st.button("🔄 Actualizar precios", type="primary", use_container_width=True):
            obtener_cotizaciones_y_divisas.clear()
            st.rerun()

    try:
        with st.spinner("Calculando posiciones FIFO y sincronizando cotizaciones..."):
            df_pos, df_lotes, df_ventas, meta = calcular_cartera_completa(cargar_cotizaciones=True)
    except Exception as e:
        st.error(f"❌ Error al calcular la cartera: {e}")
        return

    if df_pos.empty and df_ventas.empty:
        st.info(
            "Todavía no hay movimientos en `MovimientosCompraVenta`. Sube tus PDFs en **Compras y Ventas** o cierra una ampliación en **Gestor de Derechos** para ver tus posiciones aquí."
        )

    # Barra informativa discreta (hora de cotización + tipos de cambio aplicados)
    fx_chips = []
    for div, tasa in sorted(meta.get("fx_a_eur", {}).items()):
        if div != "EUR" and tasa > 0:
            fx_chips.append(f"1 {div} = {tasa:.4f} €")
    info_bar = f"🕒 Cotizaciones en caché: **{meta.get('hora_precios') or 'Sin precios'}**"
    if fx_chips:
        info_bar += " · 💱 " + " | ".join(fx_chips)
    info_bar += f" · 📄 {meta.get('total_movimientos', 0)} movimientos procesados"
    st.caption(info_bar)

    # Avisos de control (tickers faltantes o descuadres FIFO)
    if meta.get("sin_ticker"):
        with st.expander(
            f"⚠️ {len(meta['sin_ticker'])} posición(es) sin TickerYahoo (valoradas al precio de coste)"
        ):
            st.write(
                "Añade su `TickerYahoo` en **Gestor de Empresas** para ver su cotización en vivo:"
            )
            st.write(", ".join(meta["sin_ticker"]))

    if meta.get("avisos"):
        with st.expander(f"ℹ️ Avisos del motor FIFO ({len(meta['avisos'])})"):
            for av in meta["avisos"]:
                st.write(f"- {av}")

    # ==========================================
    # 🎯 KPIs PRINCIPALES (ESTILO TWEENVEST)
    # ==========================================
    valor_total = float(df_pos["Valor Actual (€)"].sum()) if not df_pos.empty else 0.0
    invertido_total = float(df_pos["Invertido (€)"].sum()) if not df_pos.empty else 0.0
    plusvalia_latente = valor_total - invertido_total
    plusvalia_lat_pct = (plusvalia_latente / invertido_total * 100.0) if invertido_total > 0 else 0.0

    hoy_eur = float(df_pos["Hoy (€)"].sum()) if not df_pos.empty else 0.0
    valor_ayer = valor_total - hoy_eur
    hoy_pct = (hoy_eur / valor_ayer * 100.0) if valor_ayer > 0 else 0.0

    divs_netos_activas = float(df_pos["Div. Netos (€)"].sum()) if not df_pos.empty else 0.0
    rent_total_eur = plusvalia_latente + divs_netos_activas
    rent_total_pct = (rent_total_eur / invertido_total * 100.0) if invertido_total > 0 else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        "Valor de Mercado",
        formatear_moneda(valor_total),
        delta=f"{hoy_eur:+,.2f} € ({hoy_pct:+.2f}%) hoy".replace(",", "X").replace(".", ",").replace("X", "."),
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
    tab_pos, tab_dist, tab_lotes, tab_ventas = st.tabs(
        [
            "📊 Posiciones Activas",
            "🥧 Distribución por Peso Real",
            "🔍 Lotes FIFO (Auditoría)",
            "💰 Ventas Realizadas",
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
    # TAB 2: DISTRIBUCIÓN POR PESO REAL EN €
    # -------------------------------------------------------------
    with tab_dist:
        if df_pos.empty:
            st.info("No hay posiciones activas para graficar.")
        else:
            col_g1, col_g2 = st.columns(2)

            with col_g1:
                with st.container(border=True):
                    st.subheader("Peso Real por País (€)")
                    df_pais = df_pos.groupby("País", as_index=False)["Valor Actual (€)"].sum()
                    df_pais["Peso (%)"] = (df_pais["Valor Actual (€)"] / df_pais["Valor Actual (€)"].sum() * 100).round(1)
                    st.vega_lite_chart(
                        df_pais,
                        {
                            "background": "transparent",
                            "height": 290,
                            "mark": {"type": "arc", "innerRadius": 68, "cornerRadius": 4, "tooltip": True},
                            "encoding": {
                                "theta": {"field": "Valor Actual (€)", "type": "quantitative"},
                                "color": {
                                    "field": "País",
                                    "type": "nominal",
                                    "scale": {"range": PALETA_TWEENVEST},
                                    "legend": {"orient": "right", "labelColor": "#E2E8F0", "labelFontSize": 12, "title": None},
                                },
                                "tooltip": [
                                    {"field": "País", "type": "nominal"},
                                    {"field": "Valor Actual (€)", "type": "quantitative", "format": ",.2f"},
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
                    st.subheader("Peso Real por Sector (€)")
                    df_sect = df_pos.groupby("Sector", as_index=False)["Valor Actual (€)"].sum()
                    df_sect["Peso (%)"] = (df_sect["Valor Actual (€)"] / df_sect["Valor Actual (€)"].sum() * 100).round(1)
                    st.vega_lite_chart(
                        df_sect,
                        {
                            "background": "transparent",
                            "height": 290,
                            "mark": {"type": "arc", "innerRadius": 68, "cornerRadius": 4, "tooltip": True},
                            "encoding": {
                                "theta": {"field": "Valor Actual (€)", "type": "quantitative"},
                                "color": {
                                    "field": "Sector",
                                    "type": "nominal",
                                    "scale": {"range": PALETA_TWEENVEST},
                                    "legend": {"orient": "right", "labelColor": "#E2E8F0", "labelFontSize": 12, "title": None},
                                },
                                "tooltip": [
                                    {"field": "Sector", "type": "nominal"},
                                    {"field": "Valor Actual (€)", "type": "quantitative", "format": ",.2f"},
                                    {"field": "Peso (%)", "type": "quantitative", "title": "% Cartera"},
                                ],
                            },
                            "config": {"view": {"stroke": "transparent"}},
                        },
                        use_container_width=True,
                        theme=None,
                    )

            col_g3, col_g4 = st.columns([2, 1])
            with col_g3:
                with st.container(border=True):
                    st.subheader("Top 15 Posiciones por Peso (%)")
                    df_top = df_pos.head(15)[["Empresa", "Valor Actual (€)", "Peso (%)"]].copy()
                    st.vega_lite_chart(
                        df_top,
                        {
                            "background": "transparent",
                            "height": 330,
                            "mark": {
                                "type": "bar",
                                "cornerRadiusTopLeft": 6,
                                "cornerRadiusTopRight": 6,
                                "color": "#0088E8",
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
                                    {"field": "Empresa", "type": "nominal"},
                                    {"field": "Peso (%)", "type": "quantitative", "format": ".2f"},
                                    {"field": "Valor Actual (€)", "type": "quantitative", "format": ",.2f"},
                                ],
                            },
                            "config": {"view": {"stroke": "transparent"}},
                        },
                        use_container_width=True,
                        theme=None,
                    )

            with col_g4:
                with st.container(border=True):
                    st.subheader("Exposición por Divisa")
                    df_div = df_pos.groupby("Divisa", as_index=False)["Valor Actual (€)"].sum()
                    df_div["Peso (%)"] = (df_div["Valor Actual (€)"] / df_div["Valor Actual (€)"].sum() * 100).round(1)
                    st.vega_lite_chart(
                        df_div,
                        {
                            "background": "transparent",
                            "height": 330,
                            "mark": {"type": "arc", "innerRadius": 55, "cornerRadius": 4, "tooltip": True},
                            "encoding": {
                                "theta": {"field": "Valor Actual (€)", "type": "quantitative"},
                                "color": {
                                    "field": "Divisa",
                                    "type": "nominal",
                                    "scale": {"range": PALETA_TWEENVEST},
                                    "legend": {"orient": "bottom", "labelColor": "#E2E8F0", "labelFontSize": 12, "title": None},
                                },
                                "tooltip": [
                                    {"field": "Divisa", "type": "nominal"},
                                    {"field": "Valor Actual (€)", "type": "quantitative", "format": ",.2f"},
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
        if df_ventas.empty:
            st.info("Todavía no hay ventas registradas en `MovimientosCompraVenta`.")
        else:
            tot_coste_v = float(df_ventas["Coste Adq. FIFO (€)"].sum())
            tot_trans_v = float(df_ventas["Valor Transmisión (€)"].sum())
            tot_plus_v = float(df_ventas["Plusvalía Realizada (€)"].sum())

            v1, v2, v3 = st.columns(3)
            v1.metric("Coste Adquisición (FIFO)", formatear_moneda(tot_coste_v))
            v2.metric("Valor Transmisión Total", formatear_moneda(tot_trans_v))
            v3.metric(
                "Resultado Realizado Neto",
                formatear_moneda(tot_plus_v),
                delta=f"{(tot_plus_v / tot_coste_v * 100.0):+.2f}%" if tot_coste_v > 0 else "0,00%",
            )

            st.markdown("<br>", unsafe_allow_html=True)
            st.dataframe(
                df_ventas.style.format(
                    {
                        "Títulos Vendidos": "{:,.2f}",
                        "Coste Adq. FIFO (€)": "{:,.2f} €",
                        "Valor Transmisión (€)": "{:,.2f} €",
                        "Plusvalía Realizada (€)": "{:+,.2f} €",
                        "Rentabilidad (%)": "{:+.2f}%",
                    }
                ).map(_color_positivo_negativo, subset=["Plusvalía Realizada (€)", "Rentabilidad (%)"]),
                use_container_width=True,
                hide_index=True,
            )

            csv_v = df_ventas.to_csv(index=False, sep=";").encode("utf-8-sig")
            st.download_button(
                label="⬇️ Descargar Ventas FIFO (CSV)",
                data=csv_v,
                file_name="Ventas_Realizadas_FIFO.csv",
                mime="text/csv",
            )import pandas as pd
import streamlit as st
from config_ui import PALETA_TWEENVEST
from modulos.motor_cartera import (
    calcular_cartera_completa,
    obtener_cotizaciones_y_divisas,
)
from utils import formatear_moneda


def _color_positivo_negativo(val):
    try:
        num = float(val)
        if num > 0.005:
            return "color: #4ade80; font-weight: 600;"
        if num < -0.005:
            return "color: #f87171; font-weight: 600;"
    except Exception:
        pass
    return "color: #94A8C7;"


def mostrar_cartera():
    # Cabecera + botón de refresco rápido de Yahoo Finance
    col_head, col_btn = st.columns([3.5, 1])
    with col_head:
        st.markdown("## Mi Cartera · Posiciones en Tiempo Real")
        st.markdown(
            "<p style='color: #94A8C7; margin-top:-10px;'>Calculada automáticamente desde <code>MovimientosCompraVenta</code> con motor FIFO y reparto proporcional de scrips liberados.</p>",
            unsafe_allow_html=True,
        )
    with col_btn:
        st.markdown("<div style='height: 12px;'></div>", unsafe_allow_html=True)
        if st.button("🔄 Actualizar precios", type="primary", use_container_width=True):
            obtener_cotizaciones_y_divisas.clear()
            st.rerun()

    try:
        with st.spinner("Calculando posiciones FIFO y sincronizando cotizaciones..."):
            df_pos, df_lotes, df_ventas, meta = calcular_cartera_completa(cargar_cotizaciones=True)
    except Exception as e:
        st.error(f"❌ Error al calcular la cartera: {e}")
        return

    if df_pos.empty and df_ventas.empty:
        st.info(
            "Todavía no hay movimientos en `MovimientosCompraVenta`. Sube tus PDFs en **Compras y Ventas** o cierra una ampliación en **Gestor de Derechos** para ver tus posiciones aquí."
        )

    # Barra informativa discreta (hora de cotización + tipos de cambio aplicados)
    fx_chips = []
    for div, tasa in sorted(meta.get("fx_a_eur", {}).items()):
        if div != "EUR" and tasa > 0:
            fx_chips.append(f"1 {div} = {tasa:.4f} €")
    info_bar = f"🕒 Cotizaciones en caché: **{meta.get('hora_precios') or 'Sin precios'}**"
    if fx_chips:
        info_bar += " · 💱 " + " | ".join(fx_chips)
    info_bar += f" · 📄 {meta.get('total_movimientos', 0)} movimientos procesados"
    st.caption(info_bar)

    # Avisos de control (tickers faltantes o descuadres FIFO)
    if meta.get("sin_ticker"):
        with st.expander(
            f"⚠️ {len(meta['sin_ticker'])} posición(es) sin TickerYahoo (valoradas al precio de coste)"
        ):
            st.write(
                "Añade su `TickerYahoo` en **Gestor de Empresas** para ver su cotización en vivo:"
            )
            st.write(", ".join(meta["sin_ticker"]))

    if meta.get("avisos"):
        with st.expander(f"ℹ️ Avisos del motor FIFO ({len(meta['avisos'])})"):
            for av in meta["avisos"]:
                st.write(f"- {av}")

    # ==========================================
    # 🎯 KPIs PRINCIPALES (ESTILO TWEENVEST)
    # ==========================================
    valor_total = float(df_pos["Valor Actual (€)"].sum()) if not df_pos.empty else 0.0
    invertido_total = float(df_pos["Invertido (€)"].sum()) if not df_pos.empty else 0.0
    plusvalia_latente = valor_total - invertido_total
    plusvalia_lat_pct = (plusvalia_latente / invertido_total * 100.0) if invertido_total > 0 else 0.0

    hoy_eur = float(df_pos["Hoy (€)"].sum()) if not df_pos.empty else 0.0
    valor_ayer = valor_total - hoy_eur
    hoy_pct = (hoy_eur / valor_ayer * 100.0) if valor_ayer > 0 else 0.0

    divs_netos_activas = float(df_pos["Div. Netos (€)"].sum()) if not df_pos.empty else 0.0
    rent_total_eur = plusvalia_latente + divs_netos_activas
    rent_total_pct = (rent_total_eur / invertido_total * 100.0) if invertido_total > 0 else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        "Valor de Mercado",
        formatear_moneda(valor_total),
        delta=f"{hoy_eur:+,.2f} € ({hoy_pct:+.2f}%) hoy".replace(",", "X").replace(".", ",").replace("X", "."),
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
    tab_pos, tab_dist, tab_lotes, tab_ventas = st.tabs(
        [
            "📊 Posiciones Activas",
            "🥧 Distribución por Peso Real",
            "🔍 Lotes FIFO (Auditoría)",
            "💰 Ventas Realizadas",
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
    # TAB 2: DISTRIBUCIÓN POR PESO REAL EN €
    # -------------------------------------------------------------
    with tab_dist:
        if df_pos.empty:
            st.info("No hay posiciones activas para graficar.")
        else:
            col_g1, col_g2 = st.columns(2)

            with col_g1:
                with st.container(border=True):
                    st.subheader("Peso Real por País (€)")
                    df_pais = df_pos.groupby("País", as_index=False)["Valor Actual (€)"].sum()
                    df_pais["Peso (%)"] = (df_pais["Valor Actual (€)"] / df_pais["Valor Actual (€)"].sum() * 100).round(1)
                    st.vega_lite_chart(
                        df_pais,
                        {
                            "background": "transparent",
                            "height": 290,
                            "mark": {"type": "arc", "innerRadius": 68, "cornerRadius": 4, "tooltip": True},
                            "encoding": {
                                "theta": {"field": "Valor Actual (€)", "type": "quantitative"},
                                "color": {
                                    "field": "País",
                                    "type": "nominal",
                                    "scale": {"range": PALETA_TWEENVEST},
                                    "legend": {"orient": "right", "labelColor": "#E2E8F0", "labelFontSize": 12, "title": None},
                                },
                                "tooltip": [
                                    {"field": "País", "type": "nominal"},
                                    {"field": "Valor Actual (€)", "type": "quantitative", "format": ",.2f"},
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
                    st.subheader("Peso Real por Sector (€)")
                    df_sect = df_pos.groupby("Sector", as_index=False)["Valor Actual (€)"].sum()
                    df_sect["Peso (%)"] = (df_sect["Valor Actual (€)"] / df_sect["Valor Actual (€)"].sum() * 100).round(1)
                    st.vega_lite_chart(
                        df_sect,
                        {
                            "background": "transparent",
                            "height": 290,
                            "mark": {"type": "arc", "innerRadius": 68, "cornerRadius": 4, "tooltip": True},
                            "encoding": {
                                "theta": {"field": "Valor Actual (€)", "type": "quantitative"},
                                "color": {
                                    "field": "Sector",
                                    "type": "nominal",
                                    "scale": {"range": PALETA_TWEENVEST},
                                    "legend": {"orient": "right", "labelColor": "#E2E8F0", "labelFontSize": 12, "title": None},
                                },
                                "tooltip": [
                                    {"field": "Sector", "type": "nominal"},
                                    {"field": "Valor Actual (€)", "type": "quantitative", "format": ",.2f"},
                                    {"field": "Peso (%)", "type": "quantitative", "title": "% Cartera"},
                                ],
                            },
                            "config": {"view": {"stroke": "transparent"}},
                        },
                        use_container_width=True,
                        theme=None,
                    )

            col_g3, col_g4 = st.columns([2, 1])
            with col_g3:
                with st.container(border=True):
                    st.subheader("Top 15 Posiciones por Peso (%)")
                    df_top = df_pos.head(15)[["Empresa", "Valor Actual (€)", "Peso (%)"]].copy()
                    st.vega_lite_chart(
                        df_top,
                        {
                            "background": "transparent",
                            "height": 330,
                            "mark": {
                                "type": "bar",
                                "cornerRadiusTopLeft": 6,
                                "cornerRadiusTopRight": 6,
                                "color": "#0088E8",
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
                                    {"field": "Empresa", "type": "nominal"},
                                    {"field": "Peso (%)", "type": "quantitative", "format": ".2f"},
                                    {"field": "Valor Actual (€)", "type": "quantitative", "format": ",.2f"},
                                ],
                            },
                            "config": {"view": {"stroke": "transparent"}},
                        },
                        use_container_width=True,
                        theme=None,
                    )

            with col_g4:
                with st.container(border=True):
                    st.subheader("Exposición por Divisa")
                    df_div = df_pos.groupby("Divisa", as_index=False)["Valor Actual (€)"].sum()
                    df_div["Peso (%)"] = (df_div["Valor Actual (€)"] / df_div["Valor Actual (€)"].sum() * 100).round(1)
                    st.vega_lite_chart(
                        df_div,
                        {
                            "background": "transparent",
                            "height": 330,
                            "mark": {"type": "arc", "innerRadius": 55, "cornerRadius": 4, "tooltip": True},
                            "encoding": {
                                "theta": {"field": "Valor Actual (€)", "type": "quantitative"},
                                "color": {
                                    "field": "Divisa",
                                    "type": "nominal",
                                    "scale": {"range": PALETA_TWEENVEST},
                                    "legend": {"orient": "bottom", "labelColor": "#E2E8F0", "labelFontSize": 12, "title": None},
                                },
                                "tooltip": [
                                    {"field": "Divisa", "type": "nominal"},
                                    {"field": "Valor Actual (€)", "type": "quantitative", "format": ",.2f"},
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
        if df_ventas.empty:
            st.info("Todavía no hay ventas registradas en `MovimientosCompraVenta`.")
        else:
            tot_coste_v = float(df_ventas["Coste Adq. FIFO (€)"].sum())
            tot_trans_v = float(df_ventas["Valor Transmisión (€)"].sum())
            tot_plus_v = float(df_ventas["Plusvalía Realizada (€)"].sum())

            v1, v2, v3 = st.columns(3)
            v1.metric("Coste Adquisición (FIFO)", formatear_moneda(tot_coste_v))
            v2.metric("Valor Transmisión Total", formatear_moneda(tot_trans_v))
            v3.metric(
                "Resultado Realizado Neto",
                formatear_moneda(tot_plus_v),
                delta=f"{(tot_plus_v / tot_coste_v * 100.0):+.2f}%" if tot_coste_v > 0 else "0,00%",
            )

            st.markdown("<br>", unsafe_allow_html=True)
            st.dataframe(
                df_ventas.style.format(
                    {
                        "Títulos Vendidos": "{:,.2f}",
                        "Coste Adq. FIFO (€)": "{:,.2f} €",
                        "Valor Transmisión (€)": "{:,.2f} €",
                        "Plusvalía Realizada (€)": "{:+,.2f} €",
                        "Rentabilidad (%)": "{:+.2f}%",
                    }
                ).map(_color_positivo_negativo, subset=["Plusvalía Realizada (€)", "Rentabilidad (%)"]),
                use_container_width=True,
                hide_index=True,
            )

            csv_v = df_ventas.to_csv(index=False, sep=";").encode("utf-8-sig")
            st.download_button(
                label="⬇️ Descargar Ventas FIFO (CSV)",
                data=csv_v,
                file_name="Ventas_Realizadas_FIFO.csv",
                mime="text/csv",
            )
