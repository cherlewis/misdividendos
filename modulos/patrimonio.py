from datetime import datetime
import pandas as pd
import plotly.express as px
import streamlit as st
from config_ui import PALETA_TWEENVEST
from modulos.motor_cartera import calcular_cartera_completa
from utils import formatear_moneda, get_supabase

TABLA_PATRIMONIO = "PatrimonioSnapshots"


def _cargar_snapshots(supabase) -> pd.DataFrame:
    res = (
        supabase.table(TABLA_PATRIMONIO)
        .select("*")
        .order("fecha", desc=True)
        .execute()
    )
    if not res.data:
        return pd.DataFrame()
    df = pd.DataFrame(res.data)
    df["fecha"] = pd.to_datetime(df["fecha"], errors="coerce").dt.strftime("%Y-%m-%d")
    df["valor_actual"] = pd.to_numeric(df["valor_actual"], errors="coerce").fillna(0.0)
    df["aportado"] = pd.to_numeric(df["aportado"], errors="coerce")
    return df


def _obtener_cartera_ing_en_vivo():
    """Obtiene el valor actual y el capital invertido de la cartera de acciones de ING."""
    try:
        df_pos, _, _, _ = calcular_cartera_completa(cargar_cotizaciones=True)
        if df_pos is not None and not df_pos.empty:
            val_ing = float(df_pos["Valor Actual (€)"].sum())
            inv_ing = float(df_pos["Invertido (€)"].sum())
            return round(val_ing, 2), round(inv_ing, 2)
    except Exception:
        pass
    return 0.0, 0.0


def mostrar_patrimonio_total():
    st.markdown("## Patrimonio Total (Net Worth)")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Seguimiento trimestral/cuatrimestral de fondos, cuentas, planes y tu cartera de acciones de ING en vivo.</p>",
        unsafe_allow_html=True,
    )

    try:
        supabase = get_supabase()
        df_all = _cargar_snapshots(supabase)
    except Exception as e:
        st.warning(f"⚠️ No se pudo leer la tabla `{TABLA_PATRIMONIO}` en Supabase.")
        st.info("Ejecuta el script `crear_patrimonio_snapshots.sql` en el SQL Editor de Supabase y recarga esta página.")
        st.caption(f"Detalle técnico: {e}")
        return

    val_ing, inv_ing = _obtener_cartera_ing_en_vivo()

    tab_resumen, tab_nueva, tab_hist = st.tabs(
        [
            "📊 Resumen Actual",
            "➕ Registrar Nueva Foto",
            "📜 Histórico / Editar",
        ]
    )

    # -------------------------------------------------------------
    # TAB 1: RESUMEN ACTUAL
    # -------------------------------------------------------------
    with tab_resumen:
        if df_all.empty:
            st.info("Todavía no hay fotos guardadas. Ve a **Registrar Nueva Foto** para guardar tu primer inventario.")
            return

        fechas_disp = sorted(df_all["fecha"].dropna().unique().tolist(), reverse=True)
        c_f1, c_f2, c_f3 = st.columns([1.2, 1.3, 1.2])
        fecha_sel = c_f1.selectbox("📅 Foto a consultar:", fechas_disp, index=0)

        titulares_disp = ["Todos"] + sorted(df_all["titular"].dropna().unique().tolist())
        titular_sel = c_f2.selectbox("👤 Titular:", titulares_disp, index=0)

        incluir_ing = c_f3.toggle(
            "Incluir Acciones ING (en vivo)",
            value=True,
            disabled=(titular_sel not in ("Todos", "JL / JN")),
        )

        df_act = df_all[df_all["fecha"] == fecha_sel].copy()
        if titular_sel != "Todos":
            df_act = df_act[df_act["titular"] == titular_sel].copy()

        # Añadimos la cartera de ING en vivo como una fila más si procede
        if incluir_ing and val_ing > 0 and titular_sel in ("Todos", "JL / JN"):
            fila_ing = pd.DataFrame(
                [
                    {
                        "fecha": fecha_sel,
                        "titular": "JL / JN",
                        "entidad": "ING",
                        "producto": "Cartera de Acciones (en vivo)",
                        "categoria": "Acciones",
                        "aportado": inv_ing,
                        "valor_actual": val_ing,
                        "notas": "Calculado desde motor_cartera.py",
                    }
                ]
            )
            df_act = pd.concat([df_act, fila_ing], ignore_index=True)

        total_valor = float(df_act["valor_actual"].sum())
        df_con_aport = df_act.dropna(subset=["aportado"])
        total_aportado = float(df_con_aport["aportado"].sum())
        rent_eur = float((df_con_aport["valor_actual"] - df_con_aport["aportado"]).sum())
        rent_pct = (rent_eur / total_aportado * 100.0) if total_aportado > 0 else 0.0

        # Comparación con la foto anterior si existe
        delta_txt = None
        if len(fechas_disp) >= 2 and fechas_disp.index(fecha_sel) + 1 < len(fechas_disp):
            fecha_prev = fechas_disp[fechas_disp.index(fecha_sel) + 1]
            df_prev = df_all[df_all["fecha"] == fecha_prev].copy()
            if titular_sel != "Todos":
                df_prev = df_prev[df_prev["titular"] == titular_sel].copy()
            tot_prev = float(df_prev["valor_actual"].sum())
            if incluir_ing and val_ing > 0 and titular_sel in ("Todos", "JL / JN"):
                tot_prev += val_ing
            diff_prev = total_valor - tot_prev
            delta_txt = f"{formatear_moneda(diff_prev)} vs {fecha_prev}"

        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Patrimonio Total", formatear_moneda(total_valor), delta=delta_txt)
        k2.metric("Total Aportado (con dato)", formatear_moneda(total_aportado))
        k3.metric(
            "Rentabilidad Acumulada",
            formatear_moneda(rent_eur),
            delta=f"{rent_pct:+.2f}%".replace(".", ","),
        )
        k4.metric("Productos", len(df_act))

        st.markdown("<br>", unsafe_allow_html=True)
        g1, g2 = st.columns(2)
        with g1:
            df_ent = df_act.groupby("entidad", as_index=False)["valor_actual"].sum()
            fig_ent = px.pie(
                df_ent,
                names="entidad",
                values="valor_actual",
                hole=0.55,
                title="Distribución por Entidad",
                color_discrete_sequence=PALETA_TWEENVEST,
            )
            fig_ent.update_traces(
                textposition="inside",
                textinfo="percent+label",
                hovertemplate="<b>%{label}</b><br>%{value:,.2f} € (%{percent})<extra></extra>",
            )
            fig_ent.update_layout(margin=dict(t=45, b=10, l=10, r=10), height=340, showlegend=False)
            st.plotly_chart(fig_ent, use_container_width=True)

        with g2:
            df_cat = df_act.groupby("categoria", as_index=False)["valor_actual"].sum()
            fig_cat = px.pie(
                df_cat,
                names="categoria",
                values="valor_actual",
                hole=0.55,
                title="Distribución por Categoría",
                color_discrete_sequence=px.colors.qualitative.Set2,
            )
            fig_cat.update_traces(
                textposition="inside",
                textinfo="percent+label",
                hovertemplate="<b>%{label}</b><br>%{value:,.2f} € (%{percent})<extra></extra>",
            )
            fig_cat.update_layout(margin=dict(t=45, b=10, l=10, r=10), height=340, showlegend=False)
            st.plotly_chart(fig_cat, use_container_width=True)

        # Gráfico de evolución si hay más de 1 fecha
        if len(fechas_disp) >= 2:
            st.markdown("#### 📈 Evolución del Patrimonio")
            df_evo = df_all.copy()
            if titular_sel != "Todos":
                df_evo = df_evo[df_evo["titular"] == titular_sel]
            df_evo_g = df_evo.groupby(["fecha", "categoria"], as_index=False)["valor_actual"].sum()
            fig_evo = px.bar(
                df_evo_g,
                x="fecha",
                y="valor_actual",
                color="categoria",
                barmode="stack",
                title="Evolución por Categoría (sin ING en vivo)",
                labels={"fecha": "Fecha", "valor_actual": "Valor (€)", "categoria": "Categoría"},
                color_discrete_sequence=px.colors.qualitative.Set2,
            )
            fig_evo.update_layout(xaxis={"type": "category"}, margin=dict(t=45, b=10, l=10, r=10), height=340)
            st.plotly_chart(fig_evo, use_container_width=True)

        # Tabla detallada
        st.markdown("#### 📋 Detalle de Productos")
        df_act["rent_eur"] = df_act["valor_actual"] - df_act["aportado"]
        df_act["rent_pct"] = (df_act["rent_eur"] / df_act["aportado"] * 100.0).where(df_act["aportado"] > 0)
        df_act["peso_pct"] = (df_act["valor_actual"] / total_valor * 100.0) if total_valor > 0 else 0.0

        cols_ver = ["titular", "entidad", "producto", "categoria", "aportado", "valor_actual", "rent_eur", "rent_pct", "peso_pct"]
        df_ver = df_act[cols_ver].sort_values("valor_actual", ascending=False).rename(
            columns={
                "titular": "Titular",
                "entidad": "Entidad",
                "producto": "Producto",
                "categoria": "Categoría",
                "aportado": "Aportado (€)",
                "valor_actual": "Valor Actual (€)",
                "rent_eur": "Rent. (€)",
                "rent_pct": "Rent. (%)",
                "peso_pct": "Peso (%)",
            }
        )
        st.dataframe(
            df_ver.style.format(
                {
                    "Aportado (€)": lambda v: "—" if pd.isna(v) else f"{v:,.2f} €",
                    "Valor Actual (€)": "{:,.2f} €",
                    "Rent. (€)": lambda v: "—" if pd.isna(v) else f"{v:+,.2f} €",
                    "Rent. (%)": lambda v: "—" if pd.isna(v) else f"{v:+.2f}%",
                    "Peso (%)": "{:.2f}%",
                }
            ),
            use_container_width=True,
            hide_index=True,
        )

    # -------------------------------------------------------------
    # TAB 2: REGISTRAR NUEVA FOTO (PRE-RELLENADA)
    # -------------------------------------------------------------
    with tab_nueva:
        st.subheader("Registrar nueva foto trimestral / cuatrimestral")
        st.caption(
            "Se precargan los productos de tu última foto para que solo tengas que actualizar los saldos nuevos. "
            "También puedes añadir filas nuevas (si abres un fondo o cuenta) o borrar las que ya no tengas."
        )

        fecha_nueva = st.date_input("📅 Fecha de la nueva foto", value=datetime.now().date(), key="pat_fecha_nueva")

        if not df_all.empty:
            ultima_fecha = df_all["fecha"].max()
            df_base = (
                df_all[df_all["fecha"] == ultima_fecha][
                    ["titular", "entidad", "producto", "categoria", "aportado", "valor_actual", "notas"]
                ]
                .copy()
                .reset_index(drop=True)
            )
        else:
            df_base = pd.DataFrame(
                columns=["titular", "entidad", "producto", "categoria", "aportado", "valor_actual", "notas"]
            )

        df_edit = st.data_editor(
            df_base,
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            key="editor_nueva_foto_patrimonio",
            column_config={
                "titular": st.column_config.TextColumn("Titular", required=True),
                "entidad": st.column_config.TextColumn("Entidad", required=True),
                "producto": st.column_config.TextColumn("Producto", required=True),
                "categoria": st.column_config.SelectboxColumn(
                    "Categoría",
                    options=["Fondos", "Monetario", "Renta Fija / Bonos", "Pensiones", "Ahorro / Liquidez", "Acciones", "Otro"],
                    required=True,
                ),
                "aportado": st.column_config.NumberColumn("Aportado (€)", format="%.2f"),
                "valor_actual": st.column_config.NumberColumn("Valor Actual (€)", format="%.2f", required=True),
                "notas": st.column_config.TextColumn("Notas"),
            },
        )

        if st.button("💾 Guardar Foto en Supabase", type="primary", use_container_width=True):
            f_sql = fecha_nueva.strftime("%Y-%m-%d")
            payload = []
            for _, r in df_edit.iterrows():
                if not str(r.get("entidad") or "").strip() or not str(r.get("producto") or "").strip():
                    continue
                payload.append(
                    {
                        "fecha": f_sql,
                        "titular": str(r.get("titular") or "JL / JN").strip(),
                        "entidad": str(r["entidad"]).strip(),
                        "producto": str(r["producto"]).strip(),
                        "categoria": str(r.get("categoria") or "Fondos").strip(),
                        "aportado": None if pd.isna(r.get("aportado")) else round(float(r["aportado"]), 2),
                        "valor_actual": round(float(r.get("valor_actual") or 0.0), 2),
                        "notas": str(r.get("notas") or "").strip(),
                    }
                )
            if payload:
                try:
                    supabase.table(TABLA_PATRIMONIO).insert(payload).execute()
                    st.success(f"✅ ¡Foto del {f_sql} guardada con {len(payload)} productos!")
                    st.balloons()
                    st.rerun()
                except Exception as e:
                    st.error(f"❌ Error al guardar la foto: {e}")
            else:
                st.warning("No hay filas válidas para guardar.")

    # -------------------------------------------------------------
    # TAB 3: HISTÓRICO / BORRADO
    # -------------------------------------------------------------
    with tab_hist:
        if df_all.empty:
            st.info("No hay registros históricos todavía.")
        else:
            st.dataframe(
                df_all[["id", "fecha", "titular", "entidad", "producto", "categoria", "aportado", "valor_actual", "notas"]],
                use_container_width=True,
                hide_index=True,
            )
            st.markdown("---")
            fechas_del = sorted(df_all["fecha"].dropna().unique().tolist(), reverse=True)
            f_del = st.selectbox("🗑️ Selecciona una fecha completa para eliminar:", fechas_del)
            if st.button(f"❌ Borrar toda la foto del {f_del}"):
                try:
                    supabase.table(TABLA_PATRIMONIO).delete().eq("fecha", f_del).execute()
                    st.success(f"Foto del {f_del} eliminada.")
                    st.rerun()
                except Exception as e:
                    st.error(f"Error al eliminar: {e}")
