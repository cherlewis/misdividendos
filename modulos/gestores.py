
import time
from datetime import datetime
import pandas as pd
import streamlit as st
from utils import get_supabase, formatear_moneda


# ==========================================
# 🏢 GESTOR DE EMPRESAS (DB)
# ==========================================
def mostrar_gestor_empresas():
    st.markdown("## Gestor de Base de Datos de Empresas")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Conectado a tu base de datos Supabase en tiempo real.</p>",
        unsafe_allow_html=True,
    )

    try:
        supabase = get_supabase()
    except Exception as e:
        st.error(f"⚠️ Error de conexión: {e}")
        st.stop()

    def cargar_empresas():
        respuesta = supabase.table("Empresas").select("*").order("NombreING").execute()
        return pd.DataFrame(respuesta.data)

    df_empresas = cargar_empresas()
    tab1, tab2, tab3, tab4, tab5 = st.tabs(
        ["➕ Añadir", "✏️ Editar", "📋 Ver Tabla", "🔄 Importar / Exportar", "🚨 Peligro"]
    )

    # --- PESTAÑA 1: AÑADIR ---
    with tab1:
        st.subheader("Añadir una nueva empresa")
        with st.form("form_add", clear_on_submit=True):
            col1, col2, col3 = st.columns(3)
            with col1:
                isin_add = st.text_input("ISIN (ej. US7134481081)")
                nombre_add = st.text_input("Nombre en ING")
                nombre_hac_add = st.text_input("Nombre en Hacienda")
            with col2:
                pais_add = st.text_input("País (ej. 🇺🇸 USA)")
                sector_add = st.text_input("Sector")
                subsector_add = st.text_input("Subsector")
            with col3:
                cap_add = st.text_input("Capitalización (ej. Large CAP)")
                ticker_add = st.text_input("Ticker (Google, ej. NASDAQ:PEP)")
                ticker_y_add = st.text_input("Ticker Yahoo (ej. PEP)")
                moneda_add = st.text_input("Moneda (ej. USD, EUR)")

            if st.form_submit_button("💾 Guardar Empresa", type="primary"):
                if nombre_add and isin_add:
                    nueva_empresa = {
                        "ISIN": isin_add,
                        "NombreING": nombre_add,
                        "NombreHacienda": nombre_hac_add,
                        "Pais": pais_add,
                        "Sector": sector_add,
                        "Subsector": subsector_add,
                        "Capitalizacion": cap_add,
                        "Ticker": ticker_add,
                        "TickerYahoo": ticker_y_add,
                        "MonedaCotizacion": moneda_add,
                    }
                    supabase.table("Empresas").insert(nueva_empresa).execute()
                    st.success(f"✅ ¡{nombre_add} guardada correctamente!")
                    time.sleep(1.5)
                    st.rerun()
                else:
                    st.warning("⚠️ El Nombre en ING y el ISIN son obligatorios.")

    # --- PESTAÑA 2: EDITAR ---
    with tab2:
        st.subheader("Editar datos de una empresa")
        if not df_empresas.empty:
            empresa_seleccionada = st.selectbox("Selecciona la empresa:", df_empresas["NombreING"].tolist())
            datos_actuales = df_empresas[df_empresas["NombreING"] == empresa_seleccionada].iloc[0]

            with st.form("form_edit"):
                col1, col2, col3 = st.columns(3)
                with col1:
                    isin_ed = st.text_input("ISIN", value=datos_actuales.get("ISIN", ""))
                    nombre_ed = st.text_input("Nombre en ING", value=datos_actuales.get("NombreING", ""))
                    nombre_hac_ed = st.text_input("Nombre Hacienda", value=datos_actuales.get("NombreHacienda", "") or "")
                with col2:
                    pais_ed = st.text_input("País", value=datos_actuales.get("Pais", "") or "")
                    sector_ed = st.text_input("Sector", value=datos_actuales.get("Sector", "") or "")
                    subsector_ed = st.text_input("Subsector", value=datos_actuales.get("Subsector", "") or "")
                with col3:
                    cap_ed = st.text_input("Capitalización", value=datos_actuales.get("Capitalizacion", "") or "")
                    ticker_ed = st.text_input("Ticker (Google)", value=datos_actuales.get("Ticker", "") or "")
                    ticker_y_ed = st.text_input("Ticker Yahoo", value=datos_actuales.get("TickerYahoo", "") or "")
                    moneda_ed = st.text_input("Moneda", value=datos_actuales.get("MonedaCotizacion", "") or "")

                if st.form_submit_button("🔄 Actualizar Cambios", type="primary"):
                    cambios = {
                        "ISIN": isin_ed,
                        "NombreING": nombre_ed,
                        "NombreHacienda": nombre_hac_ed,
                        "Pais": pais_ed,
                        "Sector": sector_ed,
                        "Subsector": subsector_ed,
                        "Capitalizacion": cap_ed,
                        "Ticker": ticker_ed,
                        "TickerYahoo": ticker_y_ed,
                        "MonedaCotizacion": moneda_ed,
                    }
                    supabase.table("Empresas").update(cambios).eq("id", str(datos_actuales["id"])).execute()
                    st.success(f"✅ ¡Datos de {nombre_ed} actualizados!")
                    time.sleep(1.5)
                    st.rerun()
        else:
            st.info("No hay empresas en la base de datos todavía.")

    # --- PESTAÑA 3: VER TABLA Y PRECIOS EN VIVO ---
    with tab3:
        st.subheader("Base de Datos Actual")
        if not df_empresas.empty:
            columnas_mostrar = ["ISIN", "NombreING", "Ticker", "TickerYahoo", "Pais", "Sector", "Capitalizacion"]
            cols_existentes = [col for col in columnas_mostrar if col in df_empresas.columns]
            st.dataframe(df_empresas[cols_existentes], use_container_width=True, hide_index=True)

            st.markdown("---")
            st.write("📈 **Añadir datos del mercado en tiempo real**")
            if st.button("🔄 Cargar Cotizaciones en Vivo", type="primary"):
                if "TickerYahoo" not in df_empresas.columns:
                    st.error("Necesitas asegurar que la columna 'TickerYahoo' esté cargada desde Supabase.")
                else:
                    import yfinance as yf

                    with st.spinner("Conectando con Wall Street para descargar precios..."):
                        precios_actuales, variaciones = [], []
                        for _, row in df_empresas.iterrows():
                            ticker_bursatil = row.get("TickerYahoo", "")
                            if pd.isna(ticker_bursatil) or str(ticker_bursatil).strip() == "":
                                ticker_bursatil = row.get("Ticker", "")

                            if pd.notna(ticker_bursatil) and str(ticker_bursatil).strip() != "":
                                try:
                                    info = yf.Ticker(str(ticker_bursatil).strip()).info
                                    precio = info.get("currentPrice", info.get("regularMarketPrice", 0))
                                    moneda = info.get("currency", row.get("MonedaCotizacion", "EUR"))
                                    cierre_ant = info.get("previousClose", 0)
                                    if precio > 0:
                                        precios_actuales.append(f"{precio:.2f} {moneda}")
                                        var_pct = ((precio - cierre_ant) / cierre_ant) * 100 if cierre_ant > 0 else 0
                                        variaciones.append(f"{var_pct:+.2f}%")
                                    else:
                                        precios_actuales.append("No disp.")
                                        variaciones.append("-")
                                except Exception:
                                    precios_actuales.append("Error Ticker")
                                    variaciones.append("-")
                            else:
                                precios_actuales.append("Sin Ticker")
                                variaciones.append("-")

                        df_empresas_vivo = df_empresas.copy()
                        df_empresas_vivo["Precio Actual"] = precios_actuales
                        df_empresas_vivo["Variación Hoy"] = variaciones

                        st.success("¡Cotizaciones actualizadas al segundo!")
                        cols_finales = [
                            c
                            for c in ["NombreING", "TickerYahoo", "Precio Actual", "Variación Hoy", "Sector"]
                            if c in df_empresas_vivo.columns
                        ]
                        st.dataframe(df_empresas_vivo[cols_finales], use_container_width=True, hide_index=True)

            st.metric("Total de Empresas", len(df_empresas))
        else:
            st.write("La base de datos está vacía.")

    # --- PESTAÑA 4: IMPORTAR / EXPORTAR ---
    with tab4:
        col_imp, col_exp = st.columns(2)
        with col_exp:
            st.subheader("📤 Copia de Seguridad")
            st.write("Descarga todas tus empresas en formato Excel/CSV.")
            if not df_empresas.empty:
                columnas_export = [
                    "ISIN",
                    "NombreING",
                    "NombreHacienda",
                    "Pais",
                    "Sector",
                    "Subsector",
                    "Capitalizacion",
                    "Ticker",
                    "TickerYahoo",
                    "MonedaCotizacion",
                ]
                cols_exp_existentes = [c for c in columnas_export if c in df_empresas.columns]
                csv_export = df_empresas[cols_exp_existentes].to_csv(index=False, sep=";").encode("utf-8-sig")
                st.download_button(
                    label="⬇️ Descargar CSV", data=csv_export, file_name="BaseDatos_Empresas.csv", mime="text/csv"
                )
            else:
                st.warning("No hay datos para exportar.")

        with col_imp:
            st.subheader("📥 Carga Masiva (Anti-Duplicados)")
            st.write("Sube tu CSV con tus datos. **Asegúrate de que los nombres de las columnas coincidan con la base de datos**.")
            archivo_csv = st.file_uploader("Sube tu archivo CSV", type=["csv"])

            if archivo_csv:
                try:
                    df_import = pd.read_csv(archivo_csv, sep=None, engine="python", encoding="utf-8-sig").fillna("")
                    st.write(f"📊 Detectadas {len(df_import)} filas:")
                    st.dataframe(df_import, use_container_width=True)

                    if st.button("🚀 Confirmar e Importar / Actualizar", type="primary"):
                        empresas_existentes = (
                            dict(zip(df_empresas["NombreING"], df_empresas["id"])) if not df_empresas.empty else {}
                        )
                        registros_preparados, nuevos, actualizados = [], 0, 0

                        for _, row in df_import.iterrows():
                            nombre = row.get("NombreING", "")
                            registro = row.to_dict()
                            registro.pop("id", None)
                            if nombre in empresas_existentes:
                                registro["id"] = int(empresas_existentes[nombre])
                                actualizados += 1
                            else:
                                nuevos += 1
                            registros_preparados.append(registro)

                        supabase.table("Empresas").upsert(registros_preparados).execute()
                        st.success(f"✅ ¡Proceso completado! {nuevos} nuevas empresas y {actualizados} actualizadas.")
                        time.sleep(3)
                        st.rerun()
                except Exception as e:
                    st.error(f"❌ Error al leer o importar. Detalles: {e}")

    # --- PESTAÑA 5: ZONA DE PELIGRO ---
    with tab5:
        st.subheader("⚠️ Zona de Peligro")
        st.write("Opciones destructivas para el mantenimiento de tu base de datos.")
        with st.expander("Desplegar opciones para borrar la base de datos"):
            st.warning(
                "🚨 ¡ATENCIÓN! Si pulsas este botón, se borrarán absolutamente todos los registros de la tabla `Empresas`."
            )
            if st.button("🗑️ SÍ, BORRAR TODA LA BASE DE DATOS", type="primary"):
                try:
                    supabase.table("Empresas").delete().gt("id", 0).execute()
                    st.success("✅ ¡Base de datos vaciada por completo!")
                    time.sleep(2.5)
                    st.rerun()
                except Exception as e:
                    st.error(f"❌ Error al intentar borrar: {e}")


# ==========================================
# 🎟️ GESTOR DE DERECHOS (SCRIP DIVIDENDS)
# ==========================================
def mostrar_gestor_derechos():
    st.markdown("## Gestor de Derechos y Scrip Dividends")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Controla tus ampliaciones de capital (Iberdrola, ACS, Viscofan, Vidrala...) en dos pasos y envíalas limpias a tu cartera.</p>",
        unsafe_allow_html=True,
    )

    try:
        supabase = get_supabase()
    except Exception as e:
        st.error(f"⚠️ Error de conexión con Supabase: {e}")
        st.stop()

    try:
        res_emp_db = supabase.table("Empresas").select("ISIN, NombreING").order("NombreING").execute()
        df_emp_sel = pd.DataFrame(res_emp_db.data) if res_emp_db.data else pd.DataFrame()
    except Exception:
        df_emp_sel = pd.DataFrame()

    try:
        res_der = supabase.table("GestionDerechos").select("*").order("created_at", desc=True).execute()
        df_der = pd.DataFrame(res_der.data) if res_der.data else pd.DataFrame()
    except Exception as e:
        st.warning("⚠️ Todavía no existe la tabla `GestionDerechos` en tu Supabase (o no se ha podido leer).")
        st.info("Ejecuta el script SQL de creación de `GestionDerechos` en el SQL Editor de Supabase y recarga esta página.")
        st.caption(f"Detalle técnico: {e}")
        st.stop()

    df_pend = df_der[df_der["estado"] == "PENDIENTE"].copy() if not df_der.empty else pd.DataFrame()
    df_cerr = df_der[df_der["estado"] == "CERRADO"].copy() if not df_der.empty else pd.DataFrame()

    capital_pendiente = pd.to_numeric(df_pend["coste_comprados"], errors="coerce").sum() if not df_pend.empty else 0.0
    acciones_scrip_tot = pd.to_numeric(df_cerr["acciones_obtenidas"], errors="coerce").sum() if not df_cerr.empty else 0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Compras Pendientes", len(df_pend))
    k2.metric("Capital en Tránsito", formatear_moneda(capital_pendiente))
    k3.metric("Ampliaciones Cerradas", len(df_cerr))
    k4.metric("Acciones por Scrip", int(acciones_scrip_tot))

    st.markdown("<br>", unsafe_allow_html=True)

    tab_pend, tab_reg, tab_hist = st.tabs(
        [
            "⏳ Pendientes (Cerrar y pasar a Cartera)",
            "➕ Registrar Manualmente / Scrip Gratis",
            "📜 Histórico Completo",
        ]
    )

    with tab_pend:
        if df_pend.empty:
            st.info(
                "🎉 No tienes compras de derechos pendientes de canje. Cuando subas un PDF de derechos en 'Compras y Ventas' y lo envíes a la bandeja, aparecerá aquí."
            )
        else:
            st.subheader("Compras de derechos en curso")
            cols_p = [
                c
                for c in [
                    "id",
                    "fecha_compra_der",
                    "empresa",
                    "isin_matriz",
                    "nombre_ampliacion",
                    "num_derechos_comprados",
                    "coste_comprados",
                    "comision",
                    "gastos",
                ]
                if c in df_pend.columns
            ]
            st.dataframe(df_pend[cols_p], use_container_width=True, hide_index=True)

            st.markdown("---")
            st.subheader("Cerrar Ampliación y Generar Movimientos en Cartera")
            st.caption("Puedes seleccionar una o varias compras de derechos de la misma empresa si compraste en días distintos.")

            empresas_pend = sorted(df_pend["empresa"].dropna().unique().tolist())
            emp_cerrar = st.selectbox("🏢 Selecciona la empresa a cerrar:", empresas_pend)
            df_pend_emp = df_pend[df_pend["empresa"] == emp_cerrar].copy()

            opciones_ids = {
                f"ID {int(r['id'])} | {r.get('fecha_compra_der', '')} | {int(r.get('num_derechos_comprados') or 0)} der. | {formatear_moneda(float(r.get('coste_comprados') or 0))} ({r.get('nombre_ampliacion') or 'Sin nombre'})": int(r["id"])
                for _, r in df_pend_emp.iterrows()
            }

            seleccion_etiquetas = st.multiselect(
                "🎟️ Selecciona las compras de derechos incluidas en este canje:",
                list(opciones_ids.keys()),
                default=list(opciones_ids.keys()),
            )

            if seleccion_etiquetas:
                ids_seleccionados = [opciones_ids[lbl] for lbl in seleccion_etiquetas]
                df_sel = df_pend_emp[df_pend_emp["id"].isin(ids_seleccionados)]

                isin_matriz_sel = str(df_sel.iloc[0]["isin_matriz"]).strip().upper()
                tot_der_comp = int(pd.to_numeric(df_sel["num_derechos_comprados"], errors="coerce").fillna(0).sum())
                tot_imp_op = round(float(pd.to_numeric(df_sel["importe_operacion"], errors="coerce").fillna(0).sum()), 2)
                tot_com = round(float(pd.to_numeric(df_sel["comision"], errors="coerce").fillna(0).sum()), 2)
                tot_gastos = round(float(pd.to_numeric(df_sel["gastos"], errors="coerce").fillna(0).sum()), 2)
                tot_coste = round(float(pd.to_numeric(df_sel["coste_comprados"], errors="coerce").fillna(0).sum()), 2)

                with st.container(border=True):
                    st.markdown(f"**Resumen consolidado para `{emp_cerrar}` (`{isin_matriz_sel}`):**")
                    s1, s2, s3 = st.columns(3)
                    s1.metric("Derechos Comprados", f"{tot_der_comp:,}".replace(",", "."))
                    s2.metric("Coste Total (con comisiones)", formatear_moneda(tot_coste))
                    s3.metric("Comisiones + Gastos", formatear_moneda(tot_com + tot_gastos))

                c_f1, c_f2, c_f3 = st.columns(3)
                fecha_entrega = c_f1.date_input("📅 Fecha entrega acciones (ING)", value=datetime.now().date())
                acc_gratis = c_f2.number_input(
                    "🆓 Acciones GRATIS (Liberadas a 0 €)",
                    min_value=0,
                    value=0,
                    step=1,
                    help="Acciones conseguidas únicamente con los derechos gratuitos de tu cartera.",
                )
                acc_redondeo = c_f3.number_input(
                    "🛒 Acciones por REDONDEO / Derechos comprados",
                    min_value=0,
                    value=1,
                    step=1,
                    help="Acciones obtenidas gracias a los derechos comprados (asumen el coste pagado).",
                )

                with st.expander("⚙️ Datos opcionales de control (proporción, derechos gratis y sobrantes)"):
                    o1, o2, o3, o4 = st.columns(4)
                    prop_canje = o1.number_input("Proporción canje (der./acc.)", min_value=0, value=0, step=1)
                    der_gratis = o2.number_input("Derechos gratis recibidos", min_value=0, value=0, step=1)
                    der_vendidos = o3.number_input("Derechos sobrantes vendidos", min_value=0, value=0, step=1)
                    imp_venta_der = o4.number_input("Importe venta sobrantes (€)", min_value=0.0, value=0.0, step=0.01)

                    if prop_canje > 0 and (der_gratis + tot_der_comp) > 0:
                        total_derechos_disp = der_gratis + tot_der_comp - der_vendidos
                        acciones_teoricas = total_derechos_disp // prop_canje
                        sobrantes = total_derechos_disp % prop_canje
                        st.info(
                            f"🧮 Comprobación: Con **{total_derechos_disp}** derechos netos y proporción **{prop_canje}x1**, corresponden **{acciones_teoricas} acciones** y sobran **{sobrantes} derechos**."
                        )

                filas_preview = []
                fecha_sql = fecha_entrega.strftime("%Y-%m-%d")
                if acc_gratis > 0:
                    filas_preview.append(
                        {
                            "ISIN": isin_matriz_sel,
                            "Titulos": float(acc_gratis),
                            "TipoOperacion": "Suscripción Liberada (Scrip)",
                            "Precio": 0.0,
                            "ImporteOperacion": 0.0,
                            "Comision": 0.0,
                            "Gastos": 0.0,
                            "TotalComision": 0.0,
                            "ImporteTotal": 0.0,
                            "FechaEjecucion": fecha_sql,
                            "ComisionCambioDivisa": 0.0,
                        }
                    )
                if acc_redondeo > 0:
                    precio_unit = round(tot_coste / acc_redondeo, 4)
                    imp_op_final = tot_imp_op if tot_imp_op > 0 else round(tot_coste - tot_com - tot_gastos, 2)
                    filas_preview.append(
                        {
                            "ISIN": isin_matriz_sel,
                            "Titulos": float(acc_redondeo),
                            "TipoOperacion": "Compra (Derechos Scrip)",
                            "Precio": precio_unit,
                            "ImporteOperacion": round(imp_op_final, 2),
                            "Comision": tot_com,
                            "Gastos": tot_gastos,
                            "TotalComision": round(tot_com + tot_gastos, 2),
                            "ImporteTotal": tot_coste,
                            "FechaEjecucion": fecha_sql,
                            "ComisionCambioDivisa": 0.0,
                        }
                    )

                if filas_preview:
                    st.markdown("##### Vista previa exacta que se guardará en `MovimientosCompraVenta`:")
                    st.dataframe(pd.DataFrame(filas_preview), use_container_width=True, hide_index=True)

                    if st.button("✅ Cerrar ampliación y registrar en MovimientosCompraVenta", type="primary", use_container_width=True):
                        with st.spinner("Registrando acciones en Cartera y cerrando ampliación..."):
                            try:
                                supabase.table("MovimientosCompraVenta").insert(filas_preview).execute()
                                primer_id = ids_seleccionados[0]
                                for idx_id in ids_seleccionados:
                                    upd_payload = {
                                        "estado": "CERRADO",
                                        "fecha_entrega": fecha_sql,
                                        "proporcion_canje": int(prop_canje),
                                    }
                                    if idx_id == primer_id:
                                        upd_payload.update(
                                            {
                                                "derechos_gratis": int(der_gratis),
                                                "acciones_gratis": int(acc_gratis),
                                                "acciones_redondeo": int(acc_redondeo),
                                                "acciones_obtenidas": int(acc_gratis + acc_redondeo),
                                                "derechos_vendidos": int(der_vendidos),
                                                "importe_venta_der": float(imp_venta_der),
                                            }
                                        )
                                    else:
                                        upd_payload.update({"notas": f"Consolidado en cierre con ID {primer_id}"})
                                    supabase.table("GestionDerechos").update(upd_payload).eq("id", idx_id).execute()

                                st.success(
                                    f"🎉 ¡Ampliación de {emp_cerrar} cerrada! Registradas {acc_gratis + acc_redondeo} acciones bajo el ISIN `{isin_matriz_sel}`."
                                )
                                st.balloons()
                                time.sleep(1.5)
                                st.rerun()
                            except Exception as e:
                                st.error(f"❌ Error al cerrar la ampliación: {e}")
                else:
                    st.warning("Indica al menos 1 acción (gratis o por redondeo) para poder cerrar la ampliación.")

    with tab_reg:
        modo_reg = st.radio(
            "¿Qué quieres registrar?",
            [
                "🎟️ Compra de derechos pendiente de canje",
                "🎁 Scrip 100% Liberado (Acciones gratis a 0 € sin comprar derechos)",
            ],
            horizontal=True,
        )

        mapa_emp_opciones = {}
        if not df_emp_sel.empty:
            for _, r in df_emp_sel.iterrows():
                nom = str(r.get("NombreING", "")).strip()
                isn = str(r.get("ISIN", "")).strip()
                if nom and isn:
                    mapa_emp_opciones[f"{nom} ({isn})"] = (nom.upper(), isn.upper())
        for nom_f, isin_f in [
            ("IBERDROLA", "ES0144580Y14"),
            ("ACS", "ES0167050915"),
            ("VISCOFAN", "ES0184262212"),
            ("VIDRALA", "ES0183746314"),
        ]:
            etq = f"{nom_f} ({isin_f})"
            if not any(v[1] == isin_f for v in mapa_emp_opciones.values()):
                mapa_emp_opciones[etq] = (nom_f, isin_f)

        lista_emp_keys = sorted(list(mapa_emp_opciones.keys()))

        if modo_reg.startswith("🎟️"):
            st.subheader("Registrar compra de derechos (Estado: PENDIENTE)")
            with st.form("form_manual_derechos", clear_on_submit=True):
                c1, c2 = st.columns(2)
                sel_emp = c1.selectbox("🏢 Empresa matriz", lista_emp_keys)
                ampliacion_m = c2.text_input("🏷️ Nombre de la ampliación", value=f"Ampliación {datetime.now().year}")
                fecha_c = c1.date_input("📅 Fecha compra derechos", value=datetime.now().date())
                der_comp_m = c2.number_input("🎟️ Nº de derechos comprados", min_value=1, value=10, step=1)
                imp_op_m = c1.number_input("💶 Importe derechos sin comisiones (€)", min_value=0.0, step=0.01, format="%.2f")
                com_m = c2.number_input("🏦 Comisión ING (€)", min_value=0.0, step=0.01, format="%.2f")
                gastos_m = c1.number_input("📑 Gastos bolsa / impuestos (€)", min_value=0.0, step=0.01, format="%.2f")
                isin_der_m = c2.text_input("🆔 ISIN del derecho (opcional, ej. ES06...)", value="")
                notas_m = st.text_input("📝 Notas (opcional)")

                if st.form_submit_button("💾 Guardar en Bandeja Pendiente", type="primary"):
                    nom_sel, isin_sel = mapa_emp_opciones[sel_emp]
                    coste_tot_m = round(imp_op_m + com_m + gastos_m, 2)
                    supabase.table("GestionDerechos").insert(
                        {
                            "empresa": nom_sel,
                            "isin_matriz": isin_sel,
                            "isin_derecho": isin_der_m.strip().upper(),
                            "nombre_ampliacion": ampliacion_m.strip(),
                            "estado": "PENDIENTE",
                            "fecha_compra_der": fecha_c.strftime("%Y-%m-%d"),
                            "num_derechos_comprados": int(der_comp_m),
                            "importe_operacion": round(float(imp_op_m), 2),
                            "comision": round(float(com_m), 2),
                            "gastos": round(float(gastos_m), 2),
                            "coste_comprados": coste_tot_m,
                            "notas": notas_m.strip(),
                        }
                    ).execute()
                    st.success(f"✅ Compra de {der_comp_m} derechos de {nom_sel} guardada como PENDIENTE.")
                    time.sleep(1.2)
                    st.rerun()
        else:
            st.subheader("Registrar Scrip 100% Liberado (Acciones gratis directo a Cartera)")
            st.caption("Ideal cuando no compraste derechos y simplemente recibiste acciones nuevas gratis en ING.")
            with st.form("form_scrip_gratis", clear_on_submit=True):
                c1, c2 = st.columns(2)
                sel_emp_g = c1.selectbox("🏢 Empresa matriz", lista_emp_keys)
                ampliacion_g = c2.text_input("🏷️ Nombre de la ampliación", value=f"Ampliación Liberada {datetime.now().year}")
                fecha_ent_g = c1.date_input("📅 Fecha entrega acciones (ING)", value=datetime.now().date())
                acc_g = c2.number_input("🎁 Acciones recibidas (a 0,00 €)", min_value=1, value=1, step=1)
                der_g = c1.number_input("🎟️ Derechos gratuitos usados (opcional)", min_value=0, value=0, step=1)
                prop_g = c2.number_input("⚖️ Proporción del canje (opcional)", min_value=0, value=0, step=1)

                if st.form_submit_button("✅ Registrar en Cartera y Histórico", type="primary"):
                    nom_sel, isin_sel = mapa_emp_opciones[sel_emp_g]
                    f_sql = fecha_ent_g.strftime("%Y-%m-%d")

                    supabase.table("MovimientosCompraVenta").insert(
                        {
                            "ISIN": isin_sel,
                            "Titulos": float(acc_g),
                            "TipoOperacion": "Suscripción Liberada (Scrip)",
                            "Precio": 0.0,
                            "ImporteOperacion": 0.0,
                            "Comision": 0.0,
                            "Gastos": 0.0,
                            "TotalComision": 0.0,
                            "ImporteTotal": 0.0,
                            "FechaEjecucion": f_sql,
                            "ComisionCambioDivisa": 0.0,
                        }
                    ).execute()

                    supabase.table("GestionDerechos").insert(
                        {
                            "empresa": nom_sel,
                            "isin_matriz": isin_sel,
                            "nombre_ampliacion": ampliacion_g.strip(),
                            "estado": "CERRADO",
                            "proporcion_canje": int(prop_g),
                            "derechos_gratis": int(der_g),
                            "num_derechos_comprados": 0,
                            "coste_comprados": 0.0,
                            "acciones_gratis": int(acc_g),
                            "acciones_redondeo": 0,
                            "acciones_obtenidas": int(acc_g),
                            "fecha_entrega": f_sql,
                            "notas": "Scrip 100% liberado sin compra de derechos",
                        }
                    ).execute()

                    st.success(f"🎉 ¡{acc_g} acciones liberadas de {nom_sel} añadidas a `MovimientosCompraVenta` a 0,00 €!")
                    st.balloons()
                    time.sleep(1.2)
                    st.rerun()

    with tab_hist:
        if df_der.empty:
            st.info("Todavía no hay historial en `GestionDerechos`.")
        else:
            filtro_est = st.selectbox("Filtrar por estado:", ["Todos", "PENDIENTE", "CERRADO"])
            df_h = df_der if filtro_est == "Todos" else df_der[df_der["estado"] == filtro_est]
            cols_h = [
                c
                for c in [
                    "id",
                    "estado",
                    "empresa",
                    "isin_matriz",
                    "nombre_ampliacion",
                    "fecha_compra_der",
                    "num_derechos_comprados",
                    "coste_comprados",
                    "acciones_gratis",
                    "acciones_redondeo",
                    "acciones_obtenidas",
                    "fecha_entrega",
                    "notas",
                ]
                if c in df_h.columns
            ]
            st.dataframe(df_h[cols_h], use_container_width=True, hide_index=True)

            st.markdown("---")
            with st.expander("🗑️ Eliminar un registro erróneo de GestionDerechos"):
                st.caption("Si borras un registro ya CERRADO aquí, recuerda revisar también `MovimientosCompraVenta`.")
                opts_del = [
                    f"ID {int(r['id'])} | {r['estado']} | {r['empresa']} | {r.get('nombre_ampliacion') or ''} | {formatear_moneda(float(r.get('coste_comprados') or 0))}"
                    for _, r in df_der.iterrows()
                ]
                sel_del_d = st.selectbox("Selecciona registro a eliminar:", opts_del)
                if st.button("❌ Borrar registro de derechos"):
                    id_borrar = int(sel_del_d.split(" | ")[0].replace("ID ", ""))
                    supabase.table("GestionDerechos").delete().eq("id", id_borrar).execute()
                    st.success("🗑️ Registro eliminado.")
                    time.sleep(1)
                    st.rerun()


# ==========================================
# ✍️ GESTOR MANUAL DE MOVIMIENTOS
# ==========================================
def mostrar_gestor_manual():
    st.markdown("## Gestor Manual de Movimientos")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Gestiona tus dividendos manualmente. Selecciona un año para filtrar la vista y los totales.</p>",
        unsafe_allow_html=True,
    )

    try:
        supabase = get_supabase()
        res_all = supabase.table("MovimientosDividendos").select("ejercicio_fiscal").execute()

        if res_all.data:
            años_disponibles = sorted(
                list({row["ejercicio_fiscal"] for row in res_all.data if row["ejercicio_fiscal"]}),
                reverse=True,
            )
        else:
            años_disponibles = [datetime.now().year]

        col_f1, _ = st.columns([1, 2])
        año_seleccionado = col_f1.selectbox("📅 Filtrar por Año Fiscal:", ["Todos"] + años_disponibles)

        query = supabase.table("MovimientosDividendos").select("*").order("fecha", desc=True)
        if año_seleccionado != "Todos":
            query = query.eq("ejercicio_fiscal", año_seleccionado)

        res = query.execute()
        df_movs = pd.DataFrame(res.data) if res.data else pd.DataFrame()
        st.markdown("---")

        tab1, tab2, tab3, tab4 = st.tabs(["👀 Ver Datos", "➕ Añadir", "✏️ Editar", "🗑️ Borrar"])

        with tab1:
            st.subheader(f"Movimientos registrados: {año_seleccionado}")
            if not df_movs.empty:
                cols_orden = [
                    "id",
                    "fecha",
                    "empresa",
                    "concepto",
                    "pais",
                    "isin",
                    "bruto_ing",
                    "ret_origen_ing",
                    "ret_destino_ing",
                    "neto_ing",
                    "Bruto_Extranjero",
                    "Recupera_ret_origen",
                    "ejercicio_fiscal",
                ]
                cols_mostrar = [c for c in cols_orden if c in df_movs.columns]
                df_display = df_movs[cols_mostrar].copy()

                fila_totales = {col: "" for col in df_display.columns}
                fila_totales["fecha"] = "TOTALES"
                cols_a_sumar = [
                    "bruto_ing",
                    "ret_origen_ing",
                    "ret_destino_ing",
                    "neto_ing",
                    "Bruto_Extranjero",
                    "Recupera_ret_origen",
                ]
                for col in cols_a_sumar:
                    if col in df_display.columns:
                        fila_totales[col] = round(pd.to_numeric(df_display[col], errors="coerce").sum(), 2)

                df_final = pd.concat([df_display, pd.DataFrame([fila_totales])], ignore_index=True)
                st.dataframe(df_final, use_container_width=True, hide_index=True)
            else:
                st.info(f"ℹ️ No hay datos para el año {año_seleccionado}.")

        with tab2:
            st.subheader("➕ Añadir Nuevo Movimiento")
            with st.form("form_add_movimiento", clear_on_submit=True):
                col1, col2 = st.columns(2)
                f_fecha = col1.date_input("📅 Fecha de abono")
                f_empresa = col2.text_input("🏢 Empresa")
                f_isin = col1.text_input("🆔 ISIN")
                f_concepto = col2.text_input("📝 Concepto", value="DIVIDENDO")
                f_bruto = col1.number_input("💰 Importe Bruto (€)", step=0.01, format="%.2f")
                f_ret_ori = col2.number_input("🌍 Retención Origen (€)", min_value=0.0, step=0.01, format="%.2f")
                f_ret_des = col1.number_input("🇪🇸 Retención Destino (€)", min_value=0.0, step=0.01, format="%.2f")
                f_neto = col2.number_input("💶 Importe Neto (€)", step=0.01, format="%.2f")

                if st.form_submit_button("Guardar Nuevo Movimiento", type="primary"):
                    supabase.table("MovimientosDividendos").insert(
                        {
                            "fecha": f_fecha.strftime("%Y-%m-%d"),
                            "empresa": f_empresa.strip().upper(),
                            "isin": f_isin.strip().upper(),
                            "concepto": f_concepto.strip().upper(),
                            "bruto_ing": float(f_bruto),
                            "ret_origen_ing": float(f_ret_ori),
                            "ret_destino_ing": float(f_ret_des),
                            "neto_ing": float(f_neto),
                            "ejercicio_fiscal": f_fecha.year,
                        }
                    ).execute()
                    st.success("✅ Añadido correctamente.")
                    time.sleep(1)
                    st.rerun()

        with tab3:
            st.subheader(f"✏️ Editar Movimiento ({año_seleccionado})")
            if not df_movs.empty:
                opciones_edit = df_movs.apply(
                    lambda x: f"ID: {x['id']} | {x['fecha']} | {x['empresa']} | {x['bruto_ing']}€", axis=1
                ).tolist()
                seleccion_edit = st.selectbox("📌 Selecciona para editar:", opciones_edit)

                if seleccion_edit:
                    id_sel = int(seleccion_edit.split(" | ")[0].replace("ID: ", ""))
                    fila = df_movs[df_movs["id"] == id_sel].iloc[0]

                    with st.form("form_edit_movimiento"):
                        f_def = (
                            datetime.strptime(fila["fecha"], "%Y-%m-%d").date()
                            if fila["fecha"]
                            else datetime.now().date()
                        )
                        c1, c2 = st.columns(2)
                        e_fecha = c1.date_input("📅 Fecha", value=f_def)
                        e_empresa = c2.text_input("🏢 Empresa", value=str(fila.get("empresa", "")))
                        e_isin = c1.text_input("🆔 ISIN", value=str(fila.get("isin", "")))
                        e_concepto = c2.text_input("📝 Concepto", value=str(fila.get("concepto", "DIVIDENDO")))
                        e_bruto = c1.number_input("💰 Bruto (€)", value=float(fila.get("bruto_ing", 0.0)), step=0.01, format="%.2f")
                        e_ret_ori = c2.number_input("🌍 Ret. Origen (€)", value=float(fila.get("ret_origen_ing", 0.0)), step=0.01, format="%.2f")
                        e_ret_des = c1.number_input("🇪🇸 Ret. Destino (€)", value=float(fila.get("ret_destino_ing", 0.0)), step=0.01, format="%.2f")
                        e_neto = c2.number_input("💶 Neto (€)", value=float(fila.get("neto_ing", 0.0)), step=0.01, format="%.2f")

                        if st.form_submit_button("💾 Guardar Cambios", type="primary"):
                            supabase.table("MovimientosDividendos").update(
                                {
                                    "fecha": e_fecha.strftime("%Y-%m-%d"),
                                    "empresa": e_empresa.strip().upper(),
                                    "isin": e_isin.strip().upper(),
                                    "concepto": e_concepto.strip().upper(),
                                    "bruto_ing": float(e_bruto),
                                    "ret_origen_ing": float(e_ret_ori),
                                    "ret_destino_ing": float(e_ret_des),
                                    "neto_ing": float(e_neto),
                                    "ejercicio_fiscal": e_fecha.year,
                                }
                            ).eq("id", id_sel).execute()
                            st.success("✅ Actualizado.")
                            time.sleep(1)
                            st.rerun()
            else:
                st.info("ℹ️ Nada que editar aquí.")

        with tab4:
            st.subheader(f"🗑️ Borrar Movimiento ({año_seleccionado})")
            if not df_movs.empty:
                opciones_del = df_movs.apply(
                    lambda x: f"ID: {x['id']} | {x['fecha']} | {x['empresa']} | {x['bruto_ing']}€", axis=1
                ).tolist()
                sel_del = st.selectbox("📌 Selecciona para borrar:", opciones_del)

                if st.button("❌ Eliminar Registro"):
                    id_del = int(sel_del.split(" | ")[0].replace("ID: ", ""))
                    supabase.table("MovimientosDividendos").delete().eq("id", id_del).execute()
                    st.success("🗑️ Eliminado.")
                    time.sleep(1)
                    st.rerun()

                st.markdown("---")
                st.markdown("### 🚨 Peligro: Borrado Masivo")
                if st.button(f"🔥 BORRAR TODO EL AÑO {año_seleccionado}", type="primary"):
                    if año_seleccionado == "Todos":
                        supabase.table("MovimientosDividendos").delete().neq("id", -1).execute()
                    else:
                        supabase.table("MovimientosDividendos").delete().eq("ejercicio_fiscal", año_seleccionado).execute()
                    st.success("💥 Limpieza completada.")
                    time.sleep(1)
                    st.rerun()
            else:
                st.info("ℹ️ No hay datos para borrar.")

    except Exception as e:
        st.error(f"❌ Error: {e}")
