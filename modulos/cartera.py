import re
from datetime import datetime
import pandas as pd
import pdfplumber
import streamlit as st
from schema_db import Tablas
from utils import (
    euro_a_numero,
    formatear_moneda,
    formato_numero_tabla,
    get_supabase,
    isin_coincide,
)


# ==========================================
# ⚖️ AUDITORÍA PRO (DB)
# ==========================================
def mostrar_auditoria_pro():
    st.markdown("## Auditoría Pro (Base de Datos)")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Cruza los datos directamente desde Supabase, dividendo a dividendo (1 a 1), usando el ADN del ISIN.</p>",
        unsafe_allow_html=True,
    )

    hoy = datetime.now()
    anio_fiscal_defecto = hoy.year + 1 if hoy.month == 12 else hoy.year
    ejercicio_auditar = st.number_input(
        "📅 ¿Qué Año Fiscal quieres auditar?", min_value=2020, max_value=2050, value=anio_fiscal_defecto
    )
    st.markdown("---")

    if st.button("🔍 Iniciar Auditoría Pro (1 a 1)", type="primary", use_container_width=True):
        with st.spinner(f"Descargando y emparejando dividendos 1 a 1 del año {ejercicio_auditar}..."):
            try:
                supabase = get_supabase()
                res_ing = (
                    supabase.table(Tablas.INFORME_ING)
                    .select(
                        "id, isin, empresa, importe_bruto, retencion_destino, retencion_origen, concepto, retencion_recuperable, pais"
                    )
                    .eq("ejercicio_fiscal", int(ejercicio_auditar))
                    .execute()
                )
                res_aeat = (
                    supabase.table(Tablas.INFORME_AEAT)
                    .select("id, isin, codigo_emisor, nombre_emisor, importe_integro, retenciones, clave")
                    .eq("ejercicio_fiscal", int(ejercicio_auditar))
                    .execute()
                )

                if not res_ing.data and not res_aeat.data:
                    st.warning(f"🤷‍♂️ No hay datos guardados en ninguna de las dos tablas para el año {ejercicio_auditar}.")
                else:
                    ing_list = [
                        {
                            "id": row["id"],
                            "isin": str(row.get("isin", "")).replace("\xa0", "").replace(" ", "").strip().upper(),
                            "empresa": str(row.get("empresa", "")).strip(),
                            "concepto": str(row.get("concepto", "")).strip(),
                            "pais": str(row.get("pais", "Desconocido")).strip(),
                            "bruto": round(float(row.get("importe_bruto", 0)), 2),
                            "ret": round(float(row.get("retencion_destino", 0)), 2),
                            "ret_ori": round(float(row.get("retencion_origen", 0)), 2),
                            "ret_recup": round(float(row.get("retencion_recuperable", 0)), 2),
                            "comprobado": False,
                        }
                        for row in (res_ing.data or [])
                    ]

                    aeat_list = [
                        {
                            "id": row["id"],
                            "isin": str(row.get("isin", "")).replace("\xa0", "").replace(" ", "").strip().upper(),
                            "empresa": str(row.get("nombre_emisor", "")).strip(),
                            "clave": str(row.get("clave", "")).strip(),
                            "bruto": round(float(row.get("importe_integro", 0)), 2),
                            "ret": round(float(row.get("retenciones", 0)), 2),
                            "comprobado": False,
                        }
                        for row in (res_aeat.data or [])
                    ]

                    resultados = []
                    for div_ing in ing_list:
                        if div_ing["comprobado"]:
                            continue
                        mejor_pareja = next(
                            (
                                a
                                for a in aeat_list
                                if not a["comprobado"]
                                and isin_coincide(div_ing["isin"], a["isin"])
                                and abs(a["bruto"] - div_ing["bruto"]) <= 0.02
                            ),
                            None,
                        )
                        if mejor_pareja:
                            div_ing["comprobado"], mejor_pareja["comprobado"] = True, True
                            dif_b = div_ing["bruto"] - mejor_pareja["bruto"]
                            dif_r = div_ing["ret"] - mejor_pareja["ret"]
                            resultados.append(
                                {
                                    "Estado": "✅ Ok" if abs(dif_r) <= 0.05 else "⚠️ Descuadre Ret.",
                                    "Concepto": mejor_pareja["clave"] or div_ing["concepto"],
                                    "ISIN": (
                                        f'{div_ing["isin"]} / {mejor_pareja["isin"]}'
                                        if div_ing["isin"] != mejor_pareja["isin"]
                                        else div_ing["isin"]
                                    ),
                                    "Empresa": div_ing["empresa"] or mejor_pareja["empresa"],
                                    "Pais": div_ing["pais"],
                                    "Bruto_ING": div_ing["bruto"],
                                    "Bruto_AEAT": mejor_pareja["bruto"],
                                    "Dif_Bruto": dif_b,
                                    "Ret_ING": div_ing["ret"],
                                    "Ret_AEAT": mejor_pareja["ret"],
                                    "Dif_Ret": dif_r,
                                    "Ret_Ori_ING": div_ing["ret_ori"],
                                    "Ret_Recuperable_ING": div_ing["ret_recup"],
                                }
                            )
                        else:
                            resultados.append(
                                {
                                    "Estado": "❌ Falta en AEAT",
                                    "Concepto": div_ing["concepto"],
                                    "ISIN": div_ing["isin"],
                                    "Empresa": div_ing["empresa"],
                                    "Pais": div_ing["pais"],
                                    "Bruto_ING": div_ing["bruto"],
                                    "Bruto_AEAT": 0.0,
                                    "Dif_Bruto": div_ing["bruto"],
                                    "Ret_ING": div_ing["ret"],
                                    "Ret_AEAT": 0.0,
                                    "Dif_Ret": div_ing["ret"],
                                    "Ret_Ori_ING": div_ing["ret_ori"],
                                    "Ret_Recuperable_ING": div_ing["ret_recup"],
                                }
                            )

                    for div_aeat in aeat_list:
                        if not div_aeat["comprobado"]:
                            resultados.append(
                                {
                                    "Estado": "❌ Falta en ING",
                                    "Concepto": div_aeat["clave"],
                                    "ISIN": div_aeat["isin"],
                                    "Empresa": div_aeat["empresa"],
                                    "Pais": "España",
                                    "Bruto_ING": 0.0,
                                    "Bruto_AEAT": div_aeat["bruto"],
                                    "Dif_Bruto": -div_aeat["bruto"],
                                    "Ret_ING": 0.0,
                                    "Ret_AEAT": div_aeat["ret"],
                                    "Dif_Ret": -div_aeat["ret"],
                                    "Ret_Ori_ING": 0.0,
                                    "Ret_Recuperable_ING": 0.0,
                                }
                            )

                    df_cruce = pd.DataFrame(resultados).sort_values(by=["Estado", "Empresa"], ascending=[False, True])
                    st.subheader("🎯 Resumen del Cruce Fiscal 1 a 1")

                    tot_bruto_ing = df_cruce["Bruto_ING"].sum()
                    tot_bruto_aeat = df_cruce["Bruto_AEAT"].sum()
                    dif_global_bruto = tot_bruto_ing - tot_bruto_aeat

                    tot_bruto_consolidado, tot_bruto_extranjero = 0.0, 0.0
                    paises_excluidos = ["ESPAÑA", "ES", "", "REINO UNIDO", "UK", "GB", "UNITED KINGDOM", "GREAT BRITAIN"]
                    empresas_excluidas = ["UNILEVER", "LYONDELLBASELL", "LYB"]

                    for _, row in df_cruce.iterrows():
                        if "Falta en" in row["Estado"]:
                            tot_bruto_consolidado += row["Bruto_ING"] if row["Bruto_ING"] != 0 else row["Bruto_AEAT"]
                        else:
                            tot_bruto_consolidado += row["Bruto_ING"]

                        pais_upper = str(row.get("Pais", "")).strip().upper()
                        empresa_upper = str(row.get("Empresa", "")).strip().upper()
                        if pais_upper not in paises_excluidos and not any(e in empresa_upper for e in empresas_excluidas):
                            tot_bruto_extranjero += row["Bruto_ING"]

                    tot_bruto_añadir_aeat = df_cruce[df_cruce["Estado"] == "❌ Falta en AEAT"]["Bruto_ING"].sum()
                    tot_ret_recuperable = df_cruce["Ret_Recuperable_ING"].sum()

                    col1, col2, col3, col4 = st.columns(4)
                    col1.metric("Bruto Total (ING)", formatear_moneda(tot_bruto_ing))
                    col2.metric("Bruto Total (AEAT)", formatear_moneda(tot_bruto_aeat))
                    color_delta = "normal" if abs(dif_global_bruto) <= 1 else ("inverse" if dif_global_bruto < 0 else "off")
                    col3.metric(
                        "Descuadre Global Bruto",
                        f"{dif_global_bruto:,.2f} €",
                        delta=round(dif_global_bruto, 2),
                        delta_color=color_delta,
                    )
                    col4.metric(
                        "Bruto Extranjero (Resto)",
                        formatear_moneda(tot_bruto_extranjero),
                        help="Suma de los dividendos brutos cobrados en el extranjero. Excluye: España, UK, Unilever y LyondellBasell.",
                    )

                    st.markdown("<br>", unsafe_allow_html=True)
                    col5, col6, col7 = st.columns(3)
                    col5.metric(
                        "Bruto Consolidado (Cas. 29 y 36)",
                        formatear_moneda(tot_bruto_consolidado),
                        help="Valor total y real de tus dividendos para las Casillas 29 y 36 de tu Declaración de la Renta.",
                    )
                    col6.metric(
                        "Bruto a añadir a la declaración",
                        formatear_moneda(tot_bruto_añadir_aeat),
                        help="Dinero cobrado según el banco que Hacienda no conoce y debes añadir en tu borrador.",
                    )
                    col7.metric(
                        "Retención Origen Recuperable",
                        formatear_moneda(tot_ret_recuperable),
                        help="Suma total de la retención en origen recuperable por doble imposición internacional (Casilla 588).",
                    )

                    st.markdown("### 🔍 Detalle Dividendo a Dividendo")
                    df_visual = df_cruce[[c for c in df_cruce.columns if c not in ["Pais", "Ret_Ori_ING"]]].copy()
                    fila_totales = {col: "" for col in df_visual.columns}
                    fila_totales["Estado"] = "TOTALES"
                    for col in [
                        "Bruto_ING",
                        "Bruto_AEAT",
                        "Dif_Bruto",
                        "Ret_ING",
                        "Ret_AEAT",
                        "Dif_Ret",
                        "Ret_Recuperable_ING",
                    ]:
                        if col in df_visual.columns:
                            fila_totales[col] = df_visual[col].sum()
                    df_visual = pd.concat([df_visual, pd.DataFrame([fila_totales])], ignore_index=True)

                    df_mostrar = df_visual.style.format(
                        {
                            "Bruto_ING": "{:.2f} €",
                            "Bruto_AEAT": "{:.2f} €",
                            "Dif_Bruto": "{:.2f} €",
                            "Ret_ING": "{:.2f} €",
                            "Ret_AEAT": "{:.2f} €",
                            "Dif_Ret": "{:.2f} €",
                            "Ret_Recuperable_ING": "{:.2f} €",
                        }
                    ).map(
                        lambda x: f"color: {'#ff4b4b' if pd.notna(x) and abs(float(x)) > 0.10 else '#21c354'}",
                        subset=["Dif_Bruto", "Dif_Ret"],
                    )
                    st.dataframe(df_mostrar, use_container_width=True, height=600)

                    csv_cruce = df_visual.to_csv(index=False, sep=";").encode("utf-8-sig")
                    st.download_button(
                        label="⬇️ Descargar Auditoría (CSV)",
                        data=csv_cruce,
                        file_name=f"Auditoria_Pro_1a1_{ejercicio_auditar}.csv",
                        mime="text/csv",
                    )
            except Exception as e:
                st.error(f"❌ Error interno al realizar la auditoría: {e}")


# ==========================================
# ⚖️ AUDITORÍA MOVS vs AEAT
# ==========================================
def mostrar_auditoria_movs_aeat():
    st.markdown("## Auditoría Movs vs AEAT")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Cruza tus PDFs individuales de dividendos (Movimientos) directamente contra los datos de Hacienda (AEAT).</p>",
        unsafe_allow_html=True,
    )

    hoy = datetime.now()
    anio_fiscal_defecto = hoy.year + 1 if hoy.month == 12 else hoy.year
    ejercicio_auditar = st.number_input(
        "📅 ¿Qué Año Fiscal quieres auditar en esta vista?", min_value=2020, max_value=2050, value=anio_fiscal_defecto
    )
    st.markdown("---")

    if st.button("🔍 Iniciar Auditoría (Movs vs AEAT)", type="primary", use_container_width=True):
        with st.spinner(f"Descargando y emparejando Movimientos vs AEAT de {ejercicio_auditar}..."):
            try:
                supabase = get_supabase()
                res_movs = (
                    supabase.table(Tablas.DIVIDENDOS)
                    .select("*")
                    .eq("ejercicio_fiscal", int(ejercicio_auditar))
                    .execute()
                )
                res_aeat = (
                    supabase.table(Tablas.INFORME_AEAT)
                    .select("*")
                    .eq("ejercicio_fiscal", int(ejercicio_auditar))
                    .execute()
                )

                if not res_movs.data and not res_aeat.data:
                    st.warning(f"🤷‍♂️ No hay datos guardados para el año {ejercicio_auditar}.")
                else:
                    mov_list = [
                        {
                            "id": row["id"],
                            "isin": str(row.get("isin", "")).replace("\xa0", "").replace(" ", "").strip().upper(),
                            "empresa": str(row.get("empresa", "")).strip(),
                            "concepto": str(row.get("concepto", "")).strip(),
                            "pais": str(row.get("pais", "Desconocido")).strip().upper(),
                            "bruto": round(float(row.get("bruto_ing") or 0), 2),
                            "neto": round(float(row.get("neto_ing") or 0), 2),
                            "ret": round(float(row.get("ret_destino_ing") or 0), 2),
                            "ret_ori": round(float(row.get("ret_origen_ing") or 0), 2),
                            "ret_recup": round(float(row.get("Recupera_ret_origen") or 0), 2),
                            "comprobado": False,
                        }
                        for row in (res_movs.data or [])
                    ]

                    aeat_list = [
                        {
                            "id": row["id"],
                            "isin": str(row.get("isin", "")).replace("\xa0", "").replace(" ", "").strip().upper(),
                            "empresa": str(row.get("nombre_emisor", "")).strip(),
                            "clave": str(row.get("clave", "")).strip(),
                            "bruto": round(float(row.get("importe_integro") or 0), 2),
                            "ret": round(float(row.get("retenciones") or 0), 2),
                            "comprobado": False,
                        }
                        for row in (res_aeat.data or [])
                    ]

                    resultados = []
                    for div_mov in mov_list:
                        if div_mov["comprobado"]:
                            continue
                        mejor_pareja = next(
                            (
                                a
                                for a in aeat_list
                                if not a["comprobado"]
                                and isin_coincide(div_mov["isin"], a["isin"])
                                and abs(a["bruto"] - div_mov["bruto"]) <= 0.02
                            ),
                            None,
                        )
                        if mejor_pareja:
                            div_mov["comprobado"], mejor_pareja["comprobado"] = True, True
                            dif_b = div_mov["bruto"] - mejor_pareja["bruto"]
                            dif_r = div_mov["ret"] - mejor_pareja["ret"]
                            resultados.append(
                                {
                                    "Estado": "✅ Ok" if abs(dif_r) <= 0.05 and abs(dif_b) <= 0.05 else "⚠️ Descuadre",
                                    "Concepto": mejor_pareja["clave"] or div_mov["concepto"],
                                    "ISIN": div_mov["isin"],
                                    "Empresa": div_mov["empresa"],
                                    "Pais": div_mov["pais"],
                                    "Bruto_Movs": div_mov["bruto"],
                                    "Neto_Movs": div_mov["neto"],
                                    "Bruto_AEAT": mejor_pareja["bruto"],
                                    "Dif_Bruto": dif_b,
                                    "Ret_Movs": div_mov["ret"],
                                    "Ret_AEAT": mejor_pareja["ret"],
                                    "Dif_Ret": dif_r,
                                    "Ret_Ori_Movs": div_mov["ret_ori"],
                                    "Ret_Recup_Movs": div_mov["ret_recup"],
                                }
                            )
                        else:
                            resultados.append(
                                {
                                    "Estado": "❌ Falta en AEAT",
                                    "Concepto": div_mov["concepto"],
                                    "ISIN": div_mov["isin"],
                                    "Empresa": div_mov["empresa"],
                                    "Pais": div_mov["pais"],
                                    "Bruto_Movs": div_mov["bruto"],
                                    "Neto_Movs": div_mov["neto"],
                                    "Bruto_AEAT": 0.0,
                                    "Dif_Bruto": div_mov["bruto"],
                                    "Ret_Movs": div_mov["ret"],
                                    "Ret_AEAT": 0.0,
                                    "Dif_Ret": div_mov["ret"],
                                    "Ret_Ori_Movs": div_mov["ret_ori"],
                                    "Ret_Recup_Movs": div_mov["ret_recup"],
                                }
                            )

                    for div_aeat in aeat_list:
                        if not div_aeat["comprobado"]:
                            resultados.append(
                                {
                                    "Estado": "❌ Falta en Movs",
                                    "Concepto": div_aeat["clave"],
                                    "ISIN": div_aeat["isin"],
                                    "Empresa": div_aeat["empresa"],
                                    "Pais": "ESPAÑA",
                                    "Bruto_Movs": 0.0,
                                    "Neto_Movs": 0.0,
                                    "Bruto_AEAT": div_aeat["bruto"],
                                    "Dif_Bruto": -div_aeat["bruto"],
                                    "Ret_Movs": 0.0,
                                    "Ret_AEAT": div_aeat["ret"],
                                    "Dif_Ret": -div_aeat["ret"],
                                    "Ret_Ori_Movs": 0.0,
                                    "Ret_Recup_Movs": 0.0,
                                }
                            )

                    df_cruce = pd.DataFrame(resultados).sort_values(by=["Estado", "Empresa"], ascending=[False, True])
                    st.subheader("🎯 Resumen del Cruce (Movimientos vs AEAT)")

                    tot_bruto_movs = df_cruce["Bruto_Movs"].sum()
                    tot_bruto_aeat = df_cruce["Bruto_AEAT"].sum()
                    dif_global_bruto = tot_bruto_movs - tot_bruto_aeat

                    tot_bruto_consolidado, tot_div_brutos_extranjeros = 0.0, 0.0
                    for _, row in df_cruce.iterrows():
                        if "Falta en" in row["Estado"]:
                            tot_bruto_consolidado += row["Bruto_Movs"] if row["Bruto_Movs"] != 0 else row["Bruto_AEAT"]
                        else:
                            tot_bruto_consolidado += row["Bruto_Movs"]

                        if str(row.get("Pais", "")).strip().upper() not in ["ESPAÑA", "ES", ""] and float(
                            row.get("Ret_Ori_Movs", 0.0)
                        ) > 0:
                            tot_div_brutos_extranjeros += row.get("Bruto_Movs", 0.0)

                    tot_bruto_añadir_aeat = df_cruce[df_cruce["Estado"] == "❌ Falta en AEAT"]["Bruto_Movs"].sum()
                    tot_ret_recuperable = df_cruce["Ret_Recup_Movs"].sum()

                    col1, col2, col3, col4 = st.columns(4)
                    col1.metric("Bruto Total (Movs)", formatear_moneda(tot_bruto_movs))
                    col2.metric("Bruto Total (AEAT)", formatear_moneda(tot_bruto_aeat))
                    color_delta = "normal" if abs(dif_global_bruto) <= 1 else ("inverse" if dif_global_bruto < 0 else "off")
                    col3.metric(
                        "Descuadre Global Bruto",
                        f"{dif_global_bruto:,.2f} €",
                        delta=round(dif_global_bruto, 2),
                        delta_color=color_delta,
                    )
                    col4.metric(
                        "Dividendos brutos extranjeros",
                        formatear_moneda(tot_div_brutos_extranjeros),
                        help="Suma de importes brutos de empresas NO españolas con retención en origen > 0. Corresponde a la casilla 588.",
                    )

                    st.markdown("<br>", unsafe_allow_html=True)
                    col5, col6, col7 = st.columns(3)
                    col5.metric(
                        "Bruto Consolidado",
                        formatear_moneda(tot_bruto_consolidado),
                        help="Total real sumando lo que tienes en PDFs y lo que tiene AEAT.",
                    )
                    col6.metric(
                        "Bruto a añadir a declaración",
                        formatear_moneda(tot_bruto_añadir_aeat),
                        help="Dinero justificado en PDF que Hacienda no conoce. Corresponde a lo que hay que añadir a la casilla 0029.",
                    )
                    col7.metric(
                        "Ret. Origen Recuperable",
                        formatear_moneda(tot_ret_recuperable),
                        help="Calculado automáticamente por tu Base de Datos. Corresponde a la casilla 588.",
                    )

                    st.markdown("### 🔍 Detalle Dividendo a Dividendo")
                    cols_visual = [
                        "Estado",
                        "Empresa",
                        "Pais",
                        "Concepto",
                        "ISIN",
                        "Bruto_Movs",
                        "Neto_Movs",
                        "Bruto_AEAT",
                        "Dif_Bruto",
                        "Ret_Movs",
                        "Ret_AEAT",
                        "Dif_Ret",
                        "Ret_Recup_Movs",
                    ]
                    df_visual = df_cruce[cols_visual].copy()
                    fila_totales = {col: "" for col in df_visual.columns}
                    fila_totales["Estado"] = "TOTALES"
                    for col in [
                        "Bruto_Movs",
                        "Neto_Movs",
                        "Bruto_AEAT",
                        "Dif_Bruto",
                        "Ret_Movs",
                        "Ret_AEAT",
                        "Dif_Ret",
                        "Ret_Recup_Movs",
                    ]:
                        if col in df_visual.columns:
                            fila_totales[col] = df_visual[col].sum()
                    df_visual = pd.concat([df_visual, pd.DataFrame([fila_totales])], ignore_index=True)

                    df_mostrar = df_visual.style.format(
                        {
                            "Bruto_Movs": "{:.2f} €",
                            "Neto_Movs": "{:.2f} €",
                            "Bruto_AEAT": "{:.2f} €",
                            "Dif_Bruto": "{:.2f} €",
                            "Ret_Movs": "{:.2f} €",
                            "Ret_AEAT": "{:.2f} €",
                            "Dif_Ret": "{:.2f} €",
                            "Ret_Recup_Movs": "{:.2f} €",
                        }
                    ).map(
                        lambda x: f"color: {'#ff4b4b' if pd.notna(x) and abs(float(x)) > 0.10 else '#21c354'}",
                        subset=["Dif_Bruto", "Dif_Ret"],
                    )
                    st.dataframe(df_mostrar, use_container_width=True, height=600)

                    csv_cruce = df_visual.to_csv(index=False, sep=";").encode("utf-8-sig")
                    st.download_button(
                        label="⬇️ Descargar Auditoría (CSV)",
                        data=csv_cruce,
                        file_name=f"Auditoria_Movs_vs_AEAT_{ejercicio_auditar}.csv",
                        mime="text/csv",
                    )
            except Exception as e:
                st.error(f"❌ Error interno al realizar la auditoría: {e}")


# ==========================================
# 🕵️‍♂️ AUDITORÍA INTERNA (ING vs MOVS)
# ==========================================
def mostrar_auditoria_interna():
    st.markdown("## Auditoría Interna (ING)")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Cruza el Informe Fiscal Anual de ING con la suma de tus PDFs individuales de Dividendos por ISIN.</p>",
        unsafe_allow_html=True,
    )

    hoy = datetime.now()
    anio_fiscal_defecto = hoy.year + 1 if hoy.month == 12 else hoy.year
    ejercicio_auditar = st.number_input(
        "📅 ¿Qué Año Fiscal quieres auditar internamente?", min_value=2020, max_value=2050, value=anio_fiscal_defecto
    )
    st.markdown("---")

    if st.button("🔍 Iniciar Auditoría Interna", type="primary", use_container_width=True):
        with st.spinner(f"Cruzando Informe Fiscal vs Movimientos Individuales de {ejercicio_auditar}..."):
            try:
                supabase = get_supabase()
                res_inf = (
                    supabase.table(Tablas.INFORME_ING)
                    .select("id, isin, empresa, importe_bruto, retencion_destino, retencion_origen, concepto")
                    .eq("ejercicio_fiscal", int(ejercicio_auditar))
                    .execute()
                )
                res_movs = (
                    supabase.table(Tablas.DIVIDENDOS)
                    .select("id, isin, empresa, bruto_ing, ret_origen_ing, ret_destino_ing, fecha")
                    .eq("ejercicio_fiscal", int(ejercicio_auditar))
                    .execute()
                )

                if not res_inf.data and not res_movs.data:
                    st.warning(f"🤷‍♂️ No hay datos guardados para el año {ejercicio_auditar}.")
                else:
                    inf_list = [
                        {
                            "id": row["id"],
                            "isin": str(row.get("isin", "")).strip().upper(),
                            "empresa": str(row.get("empresa", "")).strip(),
                            "bruto": round(float(row.get("importe_bruto", 0)), 2),
                            "ret_des": round(float(row.get("retencion_destino", 0)), 2),
                            "ret_ori": round(float(row.get("retencion_origen", 0)), 2),
                            "comprobado": False,
                        }
                        for row in (res_inf.data or [])
                    ]

                    mov_list = [
                        {
                            "id": row["id"],
                            "isin": str(row.get("isin", "")).strip().upper(),
                            "fecha": str(row.get("fecha", "")),
                            "empresa": str(row.get("empresa", "")).strip(),
                            "bruto": round(float(row.get("bruto_ing", 0)), 2),
                            "ret_des": round(float(row.get("ret_destino_ing", 0)), 2),
                            "ret_ori": round(float(row.get("ret_origen_ing", 0)), 2),
                            "comprobado": False,
                        }
                        for row in (res_movs.data or [])
                    ]

                    resultados = []
                    for inf in inf_list:
                        if inf["comprobado"]:
                            continue
                        mejor_pareja = next(
                            (
                                m
                                for m in mov_list
                                if not m["comprobado"]
                                and isin_coincide(inf["isin"], m["isin"])
                                and abs(m["bruto"] - inf["bruto"]) <= 0.02
                            ),
                            None,
                        )
                        if mejor_pareja:
                            inf["comprobado"], mejor_pareja["comprobado"] = True, True
                            dif_b = inf["bruto"] - mejor_pareja["bruto"]
                            dif_r_des = inf["ret_des"] - mejor_pareja["ret_des"]
                            dif_r_ori = inf["ret_ori"] - mejor_pareja["ret_ori"]
                            estado = (
                                "✅ Ok"
                                if (abs(dif_b) <= 0.05 and abs(dif_r_des) <= 0.05 and abs(dif_r_ori) <= 0.05)
                                else "⚠️ Descuadre Ret."
                            )
                            resultados.append(
                                {
                                    "Estado": estado,
                                    "ISIN": inf["isin"],
                                    "Empresa": inf["empresa"],
                                    "Bruto_Inf": inf["bruto"],
                                    "Bruto_Mov": mejor_pareja["bruto"],
                                    "Dif_Bruto": dif_b,
                                    "Ret_Des_Inf": inf["ret_des"],
                                    "Ret_Des_Mov": mejor_pareja["ret_des"],
                                    "Dif_Ret_Des": dif_r_des,
                                    "Ret_Ori_Inf": inf["ret_ori"],
                                    "Ret_Ori_Mov": mejor_pareja["ret_ori"],
                                    "Dif_Ret_Ori": dif_r_ori,
                                }
                            )
                        else:
                            resultados.append(
                                {
                                    "Estado": "❌ Falta en Movimientos (PDF)",
                                    "ISIN": inf["isin"],
                                    "Empresa": inf["empresa"],
                                    "Bruto_Inf": inf["bruto"],
                                    "Bruto_Mov": 0.0,
                                    "Dif_Bruto": inf["bruto"],
                                    "Ret_Des_Inf": inf["ret_des"],
                                    "Ret_Des_Mov": 0.0,
                                    "Dif_Ret_Des": inf["ret_des"],
                                    "Ret_Ori_Inf": inf["ret_ori"],
                                    "Ret_Ori_Mov": 0.0,
                                    "Dif_Ret_Ori": inf["ret_ori"],
                                }
                            )

                    for mov in mov_list:
                        if not mov["comprobado"]:
                            resultados.append(
                                {
                                    "Estado": "❌ Falta en Informe Fiscal",
                                    "ISIN": mov["isin"],
                                    "Empresa": mov["empresa"],
                                    "Bruto_Inf": 0.0,
                                    "Bruto_Mov": mov["bruto"],
                                    "Dif_Bruto": -mov["bruto"],
                                    "Ret_Des_Inf": 0.0,
                                    "Ret_Des_Mov": mov["ret_des"],
                                    "Dif_Ret_Des": -mov["ret_des"],
                                    "Ret_Ori_Inf": 0.0,
                                    "Ret_Ori_Mov": mov["ret_ori"],
                                    "Dif_Ret_Ori": -mov["ret_ori"],
                                }
                            )

                    df_cruce = pd.DataFrame(resultados).sort_values(by=["Estado", "Empresa"], ascending=[False, True])
                    st.subheader("🎯 Resumen de la Auditoría Interna")

                    tot_bruto_inf, tot_bruto_mov = df_cruce["Bruto_Inf"].sum(), df_cruce["Bruto_Mov"].sum()
                    dif_global_bruto = tot_bruto_inf - tot_bruto_mov

                    tot_ret_des_inf, tot_ret_des_mov = df_cruce["Ret_Des_Inf"].sum(), df_cruce["Ret_Des_Mov"].sum()
                    dif_global_ret_des = tot_ret_des_inf - tot_ret_des_mov

                    tot_ret_ori_inf, tot_ret_ori_mov = df_cruce["Ret_Ori_Inf"].sum(), df_cruce["Ret_Ori_Mov"].sum()
                    dif_global_ret_ori = tot_ret_ori_inf - tot_ret_ori_mov

                    st.markdown("##### 💰 Importe Bruto")
                    c1, c2, c3 = st.columns(3)
                    c1.metric("Bruto (Informe Fiscal)", formatear_moneda(tot_bruto_inf))
                    c2.metric("Bruto (Movimientos)", formatear_moneda(tot_bruto_mov))
                    c3.metric(
                        "Descuadre Bruto",
                        f"{dif_global_bruto:,.2f} €",
                        delta=round(dif_global_bruto, 2),
                        delta_color="normal" if abs(dif_global_bruto) <= 1 else "inverse",
                    )

                    st.markdown("##### 🇪🇸 Retención en Destino (España)")
                    c4, c5, c6 = st.columns(3)
                    c4.metric("Ret. Destino (Informe Fiscal)", formatear_moneda(tot_ret_des_inf))
                    c5.metric("Ret. Destino (Movimientos)", formatear_moneda(tot_ret_des_mov))
                    c6.metric(
                        "Descuadre Ret. Destino",
                        f"{dif_global_ret_des:,.2f} €",
                        delta=round(dif_global_ret_des, 2),
                        delta_color="normal" if abs(dif_global_ret_des) <= 1 else "inverse",
                    )

                    st.markdown("##### 🌍 Retención en Origen (Extranjero)")
                    c7, c8, c9 = st.columns(3)
                    c7.metric("Ret. Origen (Informe Fiscal)", formatear_moneda(tot_ret_ori_inf))
                    c8.metric("Ret. Origen (Movimientos)", formatear_moneda(tot_ret_ori_mov))
                    c9.metric(
                        "Descuadre Ret. Origen",
                        f"{dif_global_ret_ori:,.2f} €",
                        delta=round(dif_global_ret_ori, 2),
                        delta_color="normal" if abs(dif_global_ret_ori) <= 1 else "inverse",
                    )

                    st.markdown("### 🔍 Detalle Dividendo a Dividendo")
                    df_mostrar = df_cruce.style.format(
                        {
                            "Bruto_Inf": "{:.2f} €",
                            "Bruto_Mov": "{:.2f} €",
                            "Dif_Bruto": "{:.2f} €",
                            "Ret_Des_Inf": "{:.2f} €",
                            "Ret_Des_Mov": "{:.2f} €",
                            "Dif_Ret_Des": "{:.2f} €",
                            "Ret_Ori_Inf": "{:.2f} €",
                            "Ret_Ori_Mov": "{:.2f} €",
                            "Dif_Ret_Ori": "{:.2f} €",
                        }
                    ).map(
                        lambda x: f"color: {'#ff4b4b' if abs(x) > 0.10 else '#21c354'}",
                        subset=["Dif_Bruto", "Dif_Ret_Des", "Dif_Ret_Ori"],
                    )
                    st.dataframe(df_mostrar, use_container_width=True, height=600)

                    csv_cruce = df_cruce.to_csv(index=False, sep=";").encode("utf-8-sig")
                    st.download_button(
                        label="⬇️ Descargar Auditoría Interna (CSV)",
                        data=csv_cruce,
                        file_name=f"Auditoria_Interna_ING_{ejercicio_auditar}.csv",
                        mime="text/csv",
                    )
            except Exception as e:
                st.error(f"❌ Error interno al realizar la auditoría: {e}")


# ==========================================
# ⚖️ AUDITORÍA HACIENDA VS ING (CSV)
# ==========================================
def mostrar_auditoria_hacienda_ing():
    st.markdown("## Auditoría Hacienda vs ING (Archivos CSV/Excel)")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Cruza manualmente tus CSV de ING con el borrador de Hacienda por coincidencia de importes.</p>",
        unsafe_allow_html=True,
    )

    ejercicio_fiscal = st.number_input("📅 ¿De qué Año Fiscal es esta auditoría?", min_value=2020, max_value=2050, value=2024)

    col1, col2 = st.columns(2)
    with col1:
        st.subheader("1️⃣ Sube tu Excel de ING")
        archivo_ing = st.file_uploader("Sube el archivo CSV de ING", type=["csv"], key="ing_audit")
    with col2:
        st.subheader("2️⃣ Sube los Datos de Hacienda")
        archivo_aeat = st.file_uploader("Sube el Excel/CSV de la AEAT", type=["csv", "xlsx", "xls"], key="aeat_audit")

    if archivo_ing and archivo_aeat:
        try:
            df_ing = pd.read_csv(archivo_ing, sep=";")
            if "Fecha Abono" in df_ing.columns:
                df_ing = df_ing[df_ing["Fecha Abono"] != "TOTALES"]

            df_aeat = (
                pd.read_csv(archivo_aeat, sep=None, engine="python")
                if archivo_aeat.name.endswith(".csv")
                else pd.read_excel(archivo_aeat, engine="openpyxl")
            )

            col_bruto_aeat = "Importe Íntegro" if "Importe Íntegro" in df_aeat.columns else df_aeat.columns[7]
            col_ret_aeat = "Retenciones" if "Retenciones" in df_aeat.columns else df_aeat.columns[9]
            col_nom_aeat = "Nombre Emisor" if "Nombre Emisor" in df_aeat.columns else df_aeat.columns[2]

            st.success("¡Archivos cargados! Cruzando los datos por coincidencia de importes...")

            col_bruto_ing = "Importe Bruto (€)" if "Importe Bruto (€)" in df_ing.columns else "Importe bruto"
            col_ret_des_ing = "Retención en destino (€)" if "Retención en destino (€)" in df_ing.columns else "Retención en destino"
            col_ret_ori_ing = "Retención en origen (€)" if "Retención en origen (€)" in df_ing.columns else "Retención en origen"
            col_emp_ing = "Empresa" if "Empresa" in df_ing.columns else "Valor"

            df_ing["Bruto_Num"] = df_ing[col_bruto_ing].apply(euro_a_numero).round(2)
            df_ing["Ret_Dest_Num"] = df_ing[col_ret_des_ing].apply(euro_a_numero).round(2)
            df_ing["Ret_Orig_Num"] = df_ing[col_ret_ori_ing].apply(euro_a_numero).round(2)
            df_ing = df_ing[df_ing["Bruto_Num"] > 0]

            ing_agrup = (
                df_ing.groupby("Bruto_Num")
                .agg(
                    {
                        col_emp_ing: lambda x: " + ".join(x.astype(str).unique()),
                        "Ret_Dest_Num": "sum",
                        "Ret_Orig_Num": "sum",
                        "Fecha Abono": "first",
                    }
                )
                .reset_index()
            )
            ing_agrup.rename(columns={"Bruto_Num": "Importe Bruto", col_emp_ing: "Empresa(s) en ING"}, inplace=True)

            df_aeat["Bruto_Num"] = df_aeat[col_bruto_aeat].apply(euro_a_numero).round(2)
            df_aeat["Ret_Num"] = df_aeat[col_ret_aeat].apply(euro_a_numero).round(2)
            df_aeat = df_aeat[df_aeat["Bruto_Num"] > 0]
            df_aeat["Nombre Limpio"] = df_aeat[col_nom_aeat].apply(lambda x: str(x).replace("CODIGO:", "ISIN:").strip())

            aeat_agrup = (
                df_aeat.groupby("Bruto_Num")
                .agg({"Nombre Limpio": lambda x: " + ".join(x.unique()), "Ret_Num": "sum"})
                .reset_index()
            )
            aeat_agrup.rename(
                columns={"Bruto_Num": "Importe Bruto", "Nombre Limpio": "Emisor(es) en Hacienda", "Ret_Num": "Retención AEAT"},
                inplace=True,
            )

            df_cruce = pd.merge(ing_agrup, aeat_agrup, on="Importe Bruto", how="outer").fillna(0)
            df_cruce["Empresa(s) en ING"] = df_cruce["Empresa(s) en ING"].replace(0, "❌ No consta en tu ING")
            df_cruce["Emisor(es) en Hacienda"] = df_cruce["Emisor(es) en Hacienda"].replace(0, "❌ Falta en tu Borrador")
            df_cruce["Dif. Retención"] = (df_cruce["Ret_Dest_Num"] - df_cruce["Retención AEAT"]).round(2)

            def determinar_estado(row):
                if row["Empresa(s) en ING"] == "❌ No consta en tu ING":
                    return "🔴 Añadido por Hacienda"
                if row["Emisor(es) en Hacienda"] == "❌ Falta en tu Borrador":
                    return "🔴 Te falta declararlo"
                if abs(row["Dif. Retención"]) > 0.05:
                    return "🟡 Falla la Retención"
                return "🟢 Cuadra Perfecto"

            df_cruce["Estado"] = df_cruce.apply(determinar_estado, axis=1)
            df_cruce["Importe Bruto (€)"] = df_cruce["Importe Bruto"].apply(formato_numero_tabla)
            df_cruce["Ret. ING (€)"] = df_cruce["Ret_Dest_Num"].apply(formato_numero_tabla)
            df_cruce["Ret. AEAT (€)"] = df_cruce["Retención AEAT"].apply(formato_numero_tabla)
            df_cruce["Diferencia Ret. (€)"] = df_cruce["Dif. Retención"].apply(formato_numero_tabla)

            df_cruce = df_cruce.sort_values(by="Estado", ascending=False)
            df_final = df_cruce[
                [
                    "Importe Bruto (€)",
                    "Empresa(s) en ING",
                    "Emisor(es) en Hacienda",
                    "Ret. ING (€)",
                    "Ret. AEAT (€)",
                    "Diferencia Ret. (€)",
                    "Estado",
                ]
            ]

            st.markdown("---")
            st.subheader("📋 Tabla de Auditoría (Vinculada por Importes)")
            st.dataframe(
                df_final.style.map(
                    lambda x: "background-color: rgba(34, 197, 94, 0.22); color: #86efac;"
                    if "🟢" in str(x)
                    else (
                        "background-color: rgba(239, 68, 68, 0.24); color: #fca5a5;"
                        if "🔴" in str(x)
                        else ("background-color: rgba(245, 158, 11, 0.24); color: #fde047;" if "🟡" in str(x) else "")
                    ),
                    subset=["Estado"],
                ),
                use_container_width=True,
            )

            st.markdown("---")
            col_excel, col_db = st.columns(2)
            with col_excel:
                csv_audit = df_final.to_csv(index=False, sep=";").encode("utf-8-sig")
                st.download_button(
                    label="⬇️ Descargar Excel Auditoría",
                    data=csv_audit,
                    file_name=f"auditoria_dividendos_{ejercicio_fiscal}.csv",
                    mime="text/csv",
                    use_container_width=True,
                )

            with col_db:
                if st.button("☁️ Guardar en MovimientosDividendos (DB)", type="primary", use_container_width=True):
                    with st.spinner("Comprobando duplicados y guardando en Supabase..."):
                        try:
                            supabase = get_supabase()
                            res_db = (
                                supabase.table(Tablas.DIVIDENDOS)
                                .select("ejercicio_fiscal, bruto_ing")
                                .eq("ejercicio_fiscal", ejercicio_fiscal)
                                .execute()
                            )
                            db_existentes = {
                                f"{r.get('ejercicio_fiscal')}_{round(float(r.get('bruto_ing', 0)), 2)}"
                                for r in (res_db.data or [])
                            }

                            registros_a_subir = []
                            for _, row in df_cruce.iterrows():
                                bruto = round(float(row["Importe Bruto"]), 2)
                                if f"{ejercicio_fiscal}_{bruto}" not in db_existentes:
                                    fecha_sql = None
                                    try:
                                        fecha_str = str(row.get("Fecha Abono", ""))
                                        if "/" in fecha_str:
                                            fecha_sql = datetime.strptime(fecha_str, "%d/%m/%Y").strftime("%Y-%m-%d")
                                    except Exception:
                                        pass

                                    empresa_final = (
                                        row["Emisor(es) en Hacienda"]
                                        if "❌" in row["Empresa(s) en ING"]
                                        else row["Empresa(s) en ING"]
                                    )
                                    registros_a_subir.append(
                                        {
                                            "fecha": fecha_sql,
                                            "empresa": empresa_final[:250],
                                            "bruto_ing": bruto,
                                            "ret_origen_ing": round(float(row.get("Ret_Orig_Num", 0)), 2),
                                            "ret_destino_ing": round(float(row.get("Ret_Dest_Num", 0)), 2),
                                            "bruto_aeat": bruto,
                                            "ret_aeat": round(float(row.get("Retención AEAT", 0)), 2),
                                            "diferencia": round(float(row.get("Dif. Retención", 0)), 2),
                                            "estado": str(row["Estado"]),
                                            "ejercicio_fiscal": int(ejercicio_fiscal),
                                        }
                                    )

                            if registros_a_subir:
                                supabase.table(Tablas.DIVIDENDOS).insert(registros_a_subir).execute()
                                st.success(
                                    f"✅ ¡Se han guardado {len(registros_a_subir)} dividendos auditados de {ejercicio_fiscal}!"
                                )
                                st.balloons()
                            else:
                                st.info(f"ℹ️ Todos los dividendos de {ejercicio_fiscal} ya estaban registrados.")
                        except Exception as e:
                            st.error(f"❌ Error al conectar o guardar: {e}")
        except Exception as e:
            st.error(f"❌ Error al procesar los archivos. Detalles: {e}")


# ==========================================
# 📉 CALCULADORA DE PLUSVALÍAS
# ==========================================
def mostrar_calculadora_plusvalias():
    st.markdown("## Calculadora de Plusvalías (Hacienda)")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Sube exactamente 2 PDFs: el justificante de Compra y el de Venta. El sistema calculará el resultado neto a declarar.</p>",
        unsafe_allow_html=True,
    )

    archivos_cv = st.file_uploader("Sube tus 2 PDFs (Compra y Venta) aquí", type=["pdf"], accept_multiple_files=True, key="cv")

    if archivos_cv:
        if len(archivos_cv) != 2:
            st.warning("⚠️ Por favor, sube exactamente 2 archivos (uno de compra y uno de venta).")
        else:
            operaciones = []
            for archivo in archivos_cv:
                try:
                    with pdfplumber.open(archivo) as pdf:
                        texto_limpio = re.sub(
                            r"\s+",
                            " ",
                            (pdf.pages[0].extract_text(layout=True) or "") + " " + (pdf.pages[0].extract_text() or ""),
                        )
                        tipo_op, importe_total, titulos = "Desconocido", "0,00", "0"
                        match_tipo = re.search(r"\b(Compra|Venta)\b\s+(?=\d)", texto_limpio, re.IGNORECASE)
                        if match_tipo:
                            tipo_op = match_tipo.group(1).capitalize()
                            idx = match_tipo.end()
                            zona_cruda = texto_limpio[idx : idx + 300]
                            zona_numeros = re.split(
                                r"(?:ES\d{10}|\b\d{2}/\d{2}/\d{4}\b|Cuenta|Detalle|Limitada)",
                                zona_cruda,
                                flags=re.IGNORECASE,
                            )[0]
                            importes = re.findall(r"\d{1,3}(?:\.\d{3})*,\d{2}", zona_numeros)
                            if len(importes) >= 2:
                                precio_ud = euro_a_numero(importes[0])
                                efectivo = euro_a_numero(importes[1])
                                importe_total = importes[-1]
                                if precio_ud > 0:
                                    titulos = str(int(round(efectivo / precio_ud)))

                        isins = re.findall(r"\b[A-Z]{2}[A-Z0-9]{10}\b", texto_limpio)
                        isin = next((i for i in isins if "XXX" not in i), "Desconocido")
                        fechas = re.findall(r"\b\d{2}/\d{2}/\d{4}\b", texto_limpio)
                        fecha = fechas[0] if fechas else "Desconocida"

                        operaciones.append(
                            {
                                "Tipo": tipo_op,
                                "ISIN": isin,
                                "Fecha": fecha,
                                "Títulos": titulos,
                                "Importe Total": importe_total,
                            }
                        )
                except Exception as e:
                    st.error(f"Error procesando {archivo.name}: {e}")

            compra = next((op for op in operaciones if op["Tipo"] == "Compra"), None)
            venta = next((op for op in operaciones if op["Tipo"] == "Venta"), None)

            if compra and venta:
                val_adquisicion = euro_a_numero(compra["Importe Total"])
                val_transmision = euro_a_numero(venta["Importe Total"])
                plusvalia = val_transmision - val_adquisicion

                st.markdown("---")
                st.subheader(f"📊 Resultado Fiscal: Acciones de {compra['ISIN']}")

                col1, col2, col3 = st.columns(3)
                with col1:
                    st.info(
                        f"**🛒 COMPRA (Valor Adquisición - Casilla 333)**\n\nFecha: {compra['Fecha']}\n\nTítulos: **{compra['Títulos']}**\n\n**Total: {formatear_moneda(val_adquisicion)}**"
                    )
                with col2:
                    st.success(
                        f"**💰 VENTA (Valor Transmisión - Casillas 311/331)**\n\nFecha: {venta['Fecha']}\n\nTítulos: **{venta['Títulos']}**\n\n**Total: {formatear_moneda(val_transmision)}**"
                    )
                with col3:
                    if plusvalia > 0:
                        st.success(
                            f"**📈 GANANCIA (Plusvalía)**\n\nA declarar en Hacienda:\n\n## + {formatear_moneda(plusvalia)}"
                        )
                    else:
                        st.error(
                            f"**📉 PÉRDIDA (Minusvalía)**\n\nA compensar en Hacienda:\n\n## {formatear_moneda(plusvalia)}"
                        )

                st.markdown("---")
                st.markdown(
                    "💡 **Tip Fiscal:** Copia directamente el **Valor de Adquisición** y el **Valor de Transmisión** en *Transmisión de acciones negociadas* de Renta Web. Las comisiones de ING ya están sumadas en la compra y restadas en la venta."
                )
            else:
                st.error(f"❌ Faltan datos. Operaciones detectadas:\n{operaciones}")


# ==========================================
# 💸 ASISTENTE DE RENTA WEB (DESDE DB)
# ==========================================
def mostrar_asistente_renta():
    st.markdown("## Asistente Fiscal: Casillas de la Renta")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Calcula los importes de las casillas 029 y 588 directamente desde tu tabla de dividendos en Supabase.</p>",
        unsafe_allow_html=True,
    )

    hoy = datetime.now()
    anio_fiscal_defecto = hoy.year + 1 if hoy.month == 12 else hoy.year
    ejercicio_fiscal = st.number_input(
        "📅 Ejercicio fiscal",
        min_value=2020,
        max_value=2050,
        value=anio_fiscal_defecto,
        key="renta_ejercicio_fiscal",
    )

    try:
        supabase = get_supabase()
        res = (
            supabase.table(Tablas.DIVIDENDOS)
            .select("fecha, empresa, isin, pais, concepto, bruto_ing, ret_origen_ing, ret_destino_ing, Recupera_ret_origen")
            .eq("ejercicio_fiscal", int(ejercicio_fiscal))
            .order("fecha", desc=False)
            .execute()
        )
        filas = res.data or []
        if not filas:
            res = (
                supabase.table(Tablas.DIVIDENDOS)
                .select("fecha, empresa, isin, pais, concepto, bruto_ing, ret_origen_ing, ret_destino_ing, Recupera_ret_origen")
                .eq("ejercicio_fiscal", str(int(ejercicio_fiscal)))
                .order("fecha", desc=False)
                .execute()
            )
            filas = res.data or []
    except Exception as e:
        st.error(f"❌ Error al conectar con Supabase: {e}")
        return

    if not filas:
        st.info(f"ℹ️ No hay dividendos registrados en `{Tablas.DIVIDENDOS}` para el ejercicio **{ejercicio_fiscal}**.")
        try:
            res_anios = supabase.table(Tablas.DIVIDENDOS).select("ejercicio_fiscal").execute()
            anios_disp = sorted({str(r.get("ejercicio_fiscal")) for r in (res_anios.data or []) if r.get("ejercicio_fiscal") is not None}, reverse=True)
            if anios_disp:
                st.caption(f"💡 Años con datos en `{Tablas.DIVIDENDOS}`: **{', '.join(anios_disp)}**")
            else:
                st.caption(f"⚠️ La tabla `{Tablas.DIVIDENDOS}` no tiene ningún registro todavía.")
        except Exception:
            pass
        return

    df_fiscal = pd.DataFrame(filas)
    for col in ["bruto_ing", "ret_origen_ing", "ret_destino_ing"]:
        df_fiscal[col] = pd.to_numeric(df_fiscal.get(col, 0.0), errors="coerce").fillna(0.0)

    tiene_col_recup = "Recupera_ret_origen" in df_fiscal.columns
    if tiene_col_recup:
        df_fiscal["Recupera_ret_origen"] = pd.to_numeric(df_fiscal["Recupera_ret_origen"], errors="coerce")

    pais_norm = df_fiscal.get("pais", pd.Series([""] * len(df_fiscal))).fillna("").astype(str).str.strip().str.upper()
    es_extranjero = (df_fiscal["ret_origen_ing"] > 0) | (~pais_norm.isin(["", "ESPAÑA", "ES"]))

    def _deduccion_fila(row, idx):
        ret_ori = float(row["ret_origen_ing"])
        bruto = float(row["bruto_ing"])
        if not es_extranjero.iloc[idx] or ret_ori <= 0:
            return 0.0
        if tiene_col_recup and pd.notna(row.get("Recupera_ret_origen")):
            return max(0.0, float(row["Recupera_ret_origen"]))
        return min(ret_ori, bruto * 0.15)

    df_fiscal["Es_Extranjero"] = es_extranjero.map({True: "Sí", False: "No"})
    df_fiscal["Deduccion_588"] = [_deduccion_fila(row, i) for i, (_, row) in enumerate(df_fiscal.iterrows())]

    total_bruto = float(df_fiscal["bruto_ing"].sum())
    total_ret_espana = float(df_fiscal["ret_destino_ing"].sum())
    total_deduccion_588 = float(df_fiscal["Deduccion_588"].sum())
    total_bruto_extranjero = float(df_fiscal.loc[es_extranjero, "bruto_ing"].sum())

    st.success(f"¡Cálculo completado con {len(df_fiscal)} dividendos del ejercicio {ejercicio_fiscal}!")
    col_f1, col_f2 = st.columns(2)
    with col_f1:
        with st.container(border=True):
            st.subheader("📝 Casilla 029")
            st.caption("Rendimientos del capital mobiliario")
            st.metric("Ingresos íntegros (Bruto total)", f"{formato_numero_tabla(total_bruto)} €")
            st.metric("Retenciones (Pagado en España)", f"{formato_numero_tabla(total_ret_espana)} €")

    with col_f2:
        with st.container(border=True):
            st.subheader("🌍 Casilla 588")
            st.caption("Deducción por doble imposición internacional")
            st.metric("Importe para deducir", f"{formato_numero_tabla(total_deduccion_588)} €")
            st.caption(f"Calculado sobre un bruto extranjero de {formato_numero_tabla(total_bruto_extranjero)} €")

    st.markdown("---")
    st.subheader(f"📋 Tabla de datos base (Ejercicio {ejercicio_fiscal})")

    filtro_ambito = st.radio(
        "Filtrar vista:",
        ["Todos", "Solo Extranjero (Casilla 588)", "Solo España"],
        horizontal=True,
        key="renta_filtro_ambito",
    )

    df_vista = df_fiscal.copy()
    if filtro_ambito.startswith("Solo Extranjero"):
        df_vista = df_vista[df_vista["Es_Extranjero"] == "Sí"].copy()
    elif filtro_ambito == "Solo España":
        df_vista = df_vista[df_vista["Es_Extranjero"] == "No"].copy()

    cols_vista = [
        c
        for c in [
            "fecha",
            "empresa",
            "isin",
            "pais",
            "Es_Extranjero",
            "bruto_ing",
            "ret_origen_ing",
            "ret_destino_ing",
            "Deduccion_588",
        ]
        if c in df_vista.columns
    ]
    df_vista = df_vista[cols_vista].rename(
        columns={
            "fecha": "Fecha",
            "empresa": "Empresa",
            "isin": "ISIN",
            "pais": "País",
            "Es_Extranjero": "Extranjero",
            "bruto_ing": "Bruto (€)",
            "ret_origen_ing": "Ret. Origen (€)",
            "ret_destino_ing": "Ret. España (€)",
            "Deduccion_588": "Deducción 588 (€)",
        }
    )

    cols_num = ["Bruto (€)", "Ret. Origen (€)", "Ret. España (€)", "Deducción 588 (€)"]
    fila_total = {c: "" for c in df_vista.columns}
    fila_total["Fecha"] = "TOTALES"
    for c in cols_num:
        if c in df_vista.columns:
            fila_total[c] = round(float(df_vista[c].sum()), 2)

    df_vista_final = pd.concat([df_vista, pd.DataFrame([fila_total])], ignore_index=True)

    st.dataframe(
        df_vista_final.style.format({c: "{:,.2f} €" for c in cols_num if c in df_vista_final.columns}),
        use_container_width=True,
        hide_index=True,
        height=460,
    )

    csv_renta = df_vista_final.to_csv(index=False, sep=";").encode("utf-8-sig")
    st.download_button(
        label="⬇️ Descargar datos fiscales (CSV)",
        data=csv_renta,
        file_name=f"Asistente_Renta_{ejercicio_fiscal}.csv",
        mime="text/csv",
    )

    with st.expander("💡 ¿Cómo rellenar esto en Renta Web?"):
        st.markdown(
            f"""
            1. **En la Casilla 029:** Suma el importe de **{formato_numero_tabla(total_bruto)} €** en la columna de ingresos.
            2. **En la misma Casilla 029:** En el apartado de retenciones, asegúrate de que figuren los **{formato_numero_tabla(total_ret_espana)} €**.
            3. **En la Casilla 588:** Busca 'Doble Imposición Internacional'. En 'Rentas incluidas en la base del ahorro' pon el bruto extranjero ({formatear_moneda(total_bruto_extranjero)}) y en 'Impuesto pagado en el extranjero' pon **{formato_numero_tabla(total_deduccion_588)} €**.
            """
        )
