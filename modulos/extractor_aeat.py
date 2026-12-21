import gc
import re
import time
from datetime import datetime
import pandas as pd
import pdfplumber
import streamlit as st
from schema_db import Tablas
from utils import euro_a_numero, formatear_moneda, get_supabase


def _parsear_fuente_aeat(archivo, mapa_emisor_isin: dict, ejercicio_defecto: int):
    """
    Lee un informe fiscal de Hacienda (PDF, CSV o XLSX) y normaliza filas para
    la tabla `informefiscalaeat`.
    """
    filas = []
    nombre = archivo.name.lower()

    if nombre.endswith((".csv", ".xlsx", ".xls")):
        df_raw = (
            pd.read_csv(archivo, sep=None, engine="python", encoding="utf-8-sig")
            if nombre.endswith(".csv")
            else pd.read_excel(archivo, engine="openpyxl")
        )
        df_raw.columns = [re.sub(r"\s+", " ", str(c)).strip().lower() for c in df_raw.columns]

        def _col(candidatos):
            for c in candidatos:
                if c in df_raw.columns:
                    return c
            return None

        c_emisor = _col(["nombre emisor", "emisor", "nombre_emisor", "entidad"])
        c_cod = _col(["codigo emisor", "código emisor", "codigo_emisor", "nif"])
        c_isin = _col(["isin", "codigo isin", "código"])
        c_clave = _col(["clave", "concepto", "tipo"])
        c_bruto = _col(["importe íntegro", "importe integro", "importe_integro", "bruto"])
        c_ret = _col(["retenciones", "retención", "retencion"])

        for _, r in df_raw.iterrows():
            nombre_emisor = str(r.get(c_emisor, "") if c_emisor else "").strip().upper()
            cod_emisor = str(r.get(c_cod, "") if c_cod else "").strip().upper()
            isin = str(r.get(c_isin, "") if c_isin else "").replace(" ", "").strip().upper()
            if not isin and nombre_emisor in mapa_emisor_isin:
                isin = mapa_emisor_isin[nombre_emisor]

            bruto = round(float(euro_a_numero(r.get(c_bruto, 0.0) if c_bruto else 0.0)), 2)
            ret = round(float(euro_a_numero(r.get(c_ret, 0.0) if c_ret else 0.0)), 2)
            clave = str(r.get(c_clave, "D") if c_clave else "D").strip().upper()

            if bruto == 0 and ret == 0 and not nombre_emisor:
                continue

            filas.append(
                {
                    "Guardar": True,
                    "Archivo": archivo.name,
                    "ejercicio_fiscal": int(ejercicio_defecto),
                    "codigo_emisor": cod_emisor[:30],
                    "nombre_emisor": nombre_emisor[:250],
                    "isin": isin[:20],
                    "clave": clave[:10],
                    "importe_integro": bruto,
                    "retenciones": ret,
                }
            )
        return filas

    # Lectura de PDF AEAT
    try:
        with pdfplumber.open(archivo) as pdf:
            for pagina in pdf.pages:
                texto = pagina.extract_text(layout=True) or pagina.extract_text() or ""
                for linea in texto.splitlines():
                    limpia = re.sub(r"\s+", " ", linea).strip()
                    if not limpia:
                        continue
                    importes = re.findall(r"\b\d{1,3}(?:\.\d{3})*,\d{2}\b", limpia)
                    if len(importes) < 2:
                        continue

                    m_isin = re.search(r"\b([A-Z]{2}[A-Z0-9]{10})\b", limpia.upper())
                    isin = m_isin.group(1) if m_isin else ""

                    m_clave = re.search(r"\b([A-Z]{1,2}|[0-9]{2})\b(?=\s+\d{1,3}(?:\.\d{3})*,\d{2})", limpia.upper())
                    clave = m_clave.group(1) if m_clave else "D"

                    bruto = round(float(euro_a_numero(importes[-2])), 2)
                    ret = round(float(euro_a_numero(importes[-1])), 2)

                    nombre_part = re.split(r"\b\d{1,3}(?:\.\d{3})*,\d{2}\b", limpia)[0]
                    nombre_emisor = re.sub(r"\b[A-Z]{2}[A-Z0-9]{10}\b", "", nombre_part).strip().upper()
                    if not isin and nombre_emisor in mapa_emisor_isin:
                        isin = mapa_emisor_isin[nombre_emisor]

                    if len(nombre_emisor) < 2 and not isin:
                        continue

                    filas.append(
                        {
                            "Guardar": True,
                            "Archivo": archivo.name,
                            "ejercicio_fiscal": int(ejercicio_defecto),
                            "codigo_emisor": "",
                            "nombre_emisor": nombre_emisor[:250],
                            "isin": isin[:20],
                            "clave": clave[:10],
                            "importe_integro": bruto,
                            "retenciones": ret,
                        }
                    )
    finally:
        gc.collect()

    return filas


def mostrar_extractor_aeat():
    """Interfaz del extractor para datos fiscales de Hacienda (AEAT)."""
    st.markdown("## Extractor Informe Fiscal AEAT (Hacienda)")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Importa datos fiscales de Hacienda (PDF, CSV o XLSX), completa ISINs desde tu catálogo y súbelos a <code>informefiscalaeat</code>.</p>",
        unsafe_allow_html=True,
    )

    try:
        supabase = get_supabase()
    except Exception as e:
        st.error(f"❌ Error de conexión con Supabase: {e}")
        return

    ejercicio_defecto = datetime.now().year - 1
    ejercicio_sel = st.number_input(
        "📅 Ejercicio fiscal",
        min_value=2018,
        max_value=2050,
        value=ejercicio_defecto,
        key="aeat_ext_ejercicio",
    )

    mapa_emisor_isin = {}
    try:
        res_emp = supabase.table(Tablas.EMPRESAS).select("ISIN, NombreING, NombreHacienda").execute()
        for r in res_emp.data or []:
            isn = str(r.get("ISIN") or "").strip().upper()
            for col in ("NombreING", "NombreHacienda"):
                nom = str(r.get(col) or "").strip().upper()
                if isn and nom:
                    mapa_emisor_isin[nom] = isn
    except Exception:
        pass

    archivos = st.file_uploader(
        "📂 Sube tus archivos de Hacienda (PDF, CSV o XLSX)",
        type=["pdf", "csv", "xlsx", "xls"],
        accept_multiple_files=True,
        key="uploader_extractor_aeat_nuevo",
    )

    if not archivos:
        return

    firma = "|".join(f"{a.name}:{a.size}" for a in archivos)
    if st.session_state.get("aeat_ext_firma") != firma:
        filas, errores = [], []
        for arch in archivos:
            try:
                filas.extend(_parsear_fuente_aeat(arch, mapa_emisor_isin, int(ejercicio_sel)))
            except Exception as e:
                errores.append(f"{arch.name}: {e}")
        st.session_state["aeat_ext_firma"] = firma
        st.session_state["aeat_ext_filas"] = filas
        st.session_state["aeat_ext_errores"] = errores

    for err in st.session_state.get("aeat_ext_errores", []):
        st.warning(f"⚠️ {err}")

    filas = st.session_state.get("aeat_ext_filas", [])
    if not filas:
        st.info("No se detectaron filas válidas en los archivos subidos.")
        return

    df_edit = st.data_editor(
        pd.DataFrame(filas),
        use_container_width=True,
        hide_index=True,
        key="editor_extractor_aeat_nuevo",
    )

    df_guardar = df_edit[df_edit["Guardar"] == True].copy()
    if df_guardar.empty:
        st.info("Marca al menos una fila para guardar.")
        return

    c1, c2, c3 = st.columns(3)
    c1.metric("Filas seleccionadas", len(df_guardar))
    c2.metric(
        "Importe íntegro total",
        formatear_moneda(pd.to_numeric(df_guardar["importe_integro"], errors="coerce").sum()),
    )
    c3.metric("Retenciones totales", formatear_moneda(pd.to_numeric(df_guardar["retenciones"], errors="coerce").sum()))

    if st.button("☁️ Guardar en Supabase (informefiscalaeat)", type="primary", use_container_width=True):
        with st.spinner("Comprobando duplicados y guardando..."):
            try:
                ejercicios = sorted({int(x) for x in df_guardar["ejercicio_fiscal"].dropna()})
                firmas_existentes = set()
                for ej in ejercicios:
                    res_ex = (
                        supabase.table(Tablas.INFORME_AEAT)
                        .select("ejercicio_fiscal, isin, nombre_emisor, importe_integro, retenciones")
                        .eq("ejercicio_fiscal", ej)
                        .execute()
                    )
                    for r in res_ex.data or []:
                        firmas_existentes.add(
                            f"{r.get('ejercicio_fiscal')}|{str(r.get('isin') or '').upper()}|{str(r.get('nombre_emisor') or '').upper()}|{round(float(r.get('importe_integro') or 0), 2)}|{round(float(r.get('retenciones') or 0), 2)}"
                        )

                payload, omitidos = [], 0
                for _, r in df_guardar.iterrows():
                    ej = int(r["ejercicio_fiscal"])
                    isin = str(r["isin"] or "").strip().upper()
                    nom = str(r["nombre_emisor"] or "").strip().upper()
                    bruto = round(float(r["importe_integro"] or 0.0), 2)
                    ret = round(float(r["retenciones"] or 0.0), 2)

                    firma_row = f"{ej}|{isin}|{nom}|{bruto}|{ret}"
                    if firma_row in firmas_existentes:
                        omitidos += 1
                        continue

                    payload.append(
                        {
                            "ejercicio_fiscal": ej,
                            "codigo_emisor": str(r["codigo_emisor"] or "").strip().upper()[:30],
                            "nombre_emisor": nom[:250],
                            "isin": isin[:20],
                            "clave": str(r["clave"] or "D").strip().upper()[:10],
                            "importe_integro": bruto,
                            "retenciones": ret,
                        }
                    )
                    firmas_existentes.add(firma_row)

                if payload:
                    supabase.table(Tablas.INFORME_AEAT).insert(payload).execute()
                    st.success(f"✅ Guardados {len(payload)} registros (omitidos {omitidos} duplicados).")
                    st.session_state.pop("aeat_ext_firma", None)
                    st.session_state.pop("aeat_ext_filas", None)
                    st.session_state.pop("aeat_ext_errores", None)
                    time.sleep(1.2)
                    st.rerun()
                else:
                    st.info(f"ℹ️ Todos los registros ({omitidos}) ya existían en `{Tablas.INFORME_AEAT}`.")
            except Exception as e:
                st.error(f"❌ Error al guardar en `{Tablas.INFORME_AEAT}`: {e}")
