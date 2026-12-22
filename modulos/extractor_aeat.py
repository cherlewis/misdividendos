import gc
import re
import time
from collections import Counter
from datetime import datetime

import pandas as pd
import pdfplumber
import streamlit as st

from schema_db import Tablas
from utils import euro_a_numero, formatear_moneda, get_supabase


def _parsear_fuente_aeat(archivo, mapa_emisor_isin: dict, ejercicio_defecto: int):
    """Lee datos fiscales de Hacienda (PDF, CSV o XLSX) y los normaliza para `informefiscalaeat`."""
    filas = []
    nombre = archivo.name.lower()

    def _fila(cod, emisor, isin, clave, bruto, ret):
        filas.append(
            {
                "Guardar": True,
                "Archivo": archivo.name,
                "ejercicio_fiscal": int(ejercicio_defecto),
                "codigo_emisor": cod[:30],
                "nombre_emisor": emisor[:250],
                "isin": isin[:20],
                "clave": clave[:10],
                "importe_integro": bruto,
                "retenciones": ret,
            }
        )

    if nombre.endswith((".csv", ".xlsx", ".xls")):
        df_raw = (
            pd.read_csv(archivo, sep=None, engine="python", encoding="utf-8-sig")
            if nombre.endswith(".csv")
            else pd.read_excel(archivo, engine="openpyxl")
        )
        df_raw.columns = [re.sub(r"\s+", " ", str(c)).strip().lower() for c in df_raw.columns]

        def _col(candidatos):
            return next((c for c in candidatos if c in df_raw.columns), None)

        c_emisor = _col(["nombre emisor", "emisor", "nombre_emisor", "entidad"])
        c_cod = _col(["codigo emisor", "código emisor", "codigo_emisor", "nif"])
        c_isin = _col(["isin", "codigo isin", "código"])
        c_clave = _col(["clave", "concepto", "tipo"])
        c_bruto = _col(["importe íntegro", "importe integro", "importe_integro", "bruto"])
        c_ret = _col(["retenciones", "retención", "retencion"])

        for _, r in df_raw.iterrows():
            emisor = str(r.get(c_emisor, "") if c_emisor else "").strip().upper()
            cod = str(r.get(c_cod, "") if c_cod else "").strip().upper()
            isin = str(r.get(c_isin, "") if c_isin else "").replace(" ", "").strip().upper()
            if not isin:
                isin = mapa_emisor_isin.get(emisor, "")
            bruto = round(float(euro_a_numero(r.get(c_bruto, 0.0) if c_bruto else 0.0)), 2)
            ret = round(float(euro_a_numero(r.get(c_ret, 0.0) if c_ret else 0.0)), 2)
            clave = str(r.get(c_clave, "D") if c_clave else "D").strip().upper()
            if bruto == 0 and ret == 0 and not emisor:
                continue
            _fila(cod, emisor, isin, clave, bruto, ret)
        return filas

    # Lectura de PDF AEAT
    try:
        with pdfplumber.open(archivo) as pdf:
            for pagina in pdf.pages:
                texto = pagina.extract_text(layout=True) or pagina.extract_text() or ""
                for linea in texto.splitlines():
                    limpia = re.sub(r"\s+", " ", linea).strip()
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
                    emisor = re.sub(r"\b[A-Z]{2}[A-Z0-9]{10}\b", "", nombre_part).strip().upper()
                    if not isin:
                        isin = mapa_emisor_isin.get(emisor, "")
                    if len(emisor) < 2 and not isin:
                        continue
                    _fila("", emisor, isin, clave, bruto, ret)
    finally:
        gc.collect()

    return filas


def _firma(r) -> tuple:
    """Se compara por importes: nombre, ISIN y clave cambian según el archivo de origen."""
    return (
        int(r["ejercicio_fiscal"]),
        round(float(r.get("importe_integro") or 0), 2),
        round(float(r.get("retenciones") or 0), 2),
    )


def _guardar(supabase, df: pd.DataFrame):
    """Inserta solo lo que falta, respetando cobros idénticos repetidos dentro del año."""
    existentes = Counter()
    for ej in sorted({int(x) for x in df["ejercicio_fiscal"].dropna()}):
        res = (
            supabase.table(Tablas.INFORME_AEAT)
            .select("ejercicio_fiscal, importe_integro, retenciones")
            .eq("ejercicio_fiscal", ej)
            .execute()
        )
        existentes.update(_firma(r) for r in res.data or [])

    payload, omitidos = [], 0
    for r in df.to_dict("records"):
        firma = _firma(r)
        if existentes[firma] > 0:
            existentes[firma] -= 1
            omitidos += 1
            continue
        payload.append(
            {
                "ejercicio_fiscal": firma[0],
                "codigo_emisor": str(r["codigo_emisor"] or "").strip().upper()[:30],
                "nombre_emisor": str(r["nombre_emisor"] or "").strip().upper()[:250],
                "isin": str(r["isin"] or "").strip().upper()[:20],
                "clave": str(r["clave"] or "D").strip().upper()[:10],
                "importe_integro": firma[1],
                "retenciones": firma[2],
            }
        )

    if payload:
        supabase.table(Tablas.INFORME_AEAT).insert(payload).execute()
    return len(payload), omitidos


def mostrar_extractor_aeat():
    """Interfaz del extractor para datos fiscales de Hacienda (AEAT)."""
    st.markdown("## Extractor Informe Fiscal AEAT (Hacienda)")
    st.caption("Importa datos fiscales de Hacienda (PDF, CSV o XLSX) a `informefiscalaeat`.")

    try:
        supabase = get_supabase()
    except Exception as e:
        st.error(f"❌ Error de conexión con Supabase: {e}")
        return

    ejercicio_sel = st.number_input(
        "📅 Ejercicio fiscal",
        min_value=2018, max_value=2050, value=datetime.now().year - 1, key="aeat_ext_ejercicio",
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

    firma_archivos = f"{ejercicio_sel}|" + "|".join(f"{a.name}:{a.size}" for a in archivos)
    if st.session_state.get("aeat_ext_firma") != firma_archivos:
        filas, errores = [], []
        for arch in archivos:
            try:
                arch.seek(0)
                filas.extend(_parsear_fuente_aeat(arch, mapa_emisor_isin, int(ejercicio_sel)))
            except Exception as e:
                errores.append(f"{arch.name}: {e}")
        st.session_state["aeat_ext_firma"] = firma_archivos
        st.session_state["aeat_ext_filas"] = filas
        st.session_state["aeat_ext_errores"] = errores

    for err in st.session_state.get("aeat_ext_errores", []):
        st.warning(f"⚠️ {err}")

    filas = st.session_state.get("aeat_ext_filas", [])
    if not filas:
        st.info("No se detectaron filas válidas en los archivos subidos.")
        return

    df_edit = st.data_editor(
        pd.DataFrame(filas), use_container_width=True, hide_index=True, key="editor_extractor_aeat_nuevo",
    )
    df_guardar = df_edit[df_edit["Guardar"] == True].copy()
    if df_guardar.empty:
        st.info("Marca al menos una fila para guardar.")
        return

    c1, c2, c3 = st.columns(3)
    c1.metric("Filas seleccionadas", len(df_guardar))
    c2.metric("Importe íntegro total", formatear_moneda(df_guardar["importe_integro"].sum()))
    c3.metric("Retenciones totales", formatear_moneda(df_guardar["retenciones"].sum()))

    mal_leidas = (
        df_guardar["isin"].astype(str).str.startswith("REA")
        | df_guardar["nombre_emisor"].astype(str).str.startswith("CODIGO:")
    )
    if mal_leidas.any():
        st.error(f"❌ {int(mal_leidas.sum())} filas tienen las columnas cambiadas. No se puede guardar.")

    if st.button(
        "☁️ Guardar en Supabase (informefiscalaeat)",
        type="primary", use_container_width=True, disabled=bool(mal_leidas.any()),
    ):
        try:
            nuevos, omitidos = _guardar(supabase, df_guardar)
            st.success(f"✅ Guardados {nuevos} registros (omitidos {omitidos} duplicados).")
            time.sleep(1.2)
        except Exception as e:
            st.error(f"❌ Error al guardar en `{Tablas.INFORME_AEAT}`: {e}")
