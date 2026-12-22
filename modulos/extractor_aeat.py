import gc
import re
from collections import Counter
from datetime import datetime

import pandas as pd
import pdfplumber
import streamlit as st

from schema_db import Tablas
from utils import euro_a_numero, formatear_moneda, get_supabase


def _texto(v) -> str:
    return "" if v is None or pd.isna(v) else str(v).strip()


def _nombre_por_isin(isin: str, mapa_emisor_isin: dict) -> str:
    """Busca el nombre en el catálogo; los derechos ES06 se asocian a su matriz."""
    # En Empresas puede haber NombreHacienda del tipo "CODIGO: <ISIN>": no sirve como nombre
    mapa_emisor_isin = {n: c for n, c in mapa_emisor_isin.items() if not n.startswith("CODIGO:")}
    for nombre, cod in mapa_emisor_isin.items():
        if cod == isin:
            return nombre
    if isin.startswith("ES06"):
        for nombre, cod in mapa_emisor_isin.items():
            if cod.startswith("ES01") and cod[4:9] == isin[4:9]:
                return f"{nombre} DERECHOS"
    return ""


def _parsear_fuente_aeat(archivo, mapa_emisor_isin: dict, ejercicio_defecto: int):
    """Lee datos fiscales de Hacienda (PDF, CSV o XLSX) y los normaliza para `informefiscalaeat`."""
    filas = []
    nombre = archivo.name.lower()

    def _fila(cod, emisor, isin, clave, bruto, ret, **extra):
        filas.append(
            {
                "Guardar": True,
                "Archivo": archivo.name,
                "ejercicio_fiscal": int(ejercicio_defecto),
                "codigo_emisor": cod[:30],
                "nombre_emisor": emisor[:250],
                "isin": isin[:20],
                "clave": clave[:60],
                "importe_integro": bruto,
                "retenciones": ret,
                **extra,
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
        c_cod = _col(["codigo emisor", "código emisor", "codigo_emisor", "código", "codigo"])
        c_isin = _col(["isin", "codigo isin", "código isin"])
        c_clave = _col(["clave", "concepto"])
        c_bruto = _col(["importe íntegro", "importe integro", "importe_integro", "bruto"])
        c_ret = _col(["retenciones", "retención", "retencion"])

        if not (c_emisor and c_bruto and c_ret):
            raise ValueError("faltan las columnas de emisor, importe íntegro o retenciones")

        for _, r in df_raw.iterrows():
            emisor = _texto(r.get(c_emisor)).upper()
            bruto = round(float(euro_a_numero(r.get(c_bruto))), 2)
            ret = round(float(euro_a_numero(r.get(c_ret))), 2)
            if not emisor and bruto == 0 and ret == 0:
                continue

            isin = _texto(r.get(c_isin)).replace(" ", "").upper() if c_isin else ""
            # Hacienda suele poner "CODIGO: <ISIN>" en lugar del nombre
            m = re.match(r"CODIGO:\s*([A-Z]{2}[A-Z0-9]{10})$", emisor)
            if m:
                isin = m.group(1)
                emisor = _nombre_por_isin(isin, mapa_emisor_isin) or isin
            isin = isin or mapa_emisor_isin.get(emisor, "")

            _fila(
                _texto(r.get(c_cod)).upper() if c_cod else "",
                emisor,
                isin,
                _texto(r.get(c_clave)) if c_clave else "D",
                bruto,
                ret,
                nif_emisor=_texto(r.get("nif emisor")),
                nif_declarante=_texto(r.get("nif declarante")),
                nombre_declarante=_texto(r.get("nombre declarante")),
                tipo=_texto(r.get("tipo")),
                penalizacion=round(float(euro_a_numero(r.get("penalización"))), 2),
                gastos_deducibles=round(float(euro_a_numero(r.get("gastos deducibles"))), 2),
            )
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

    payload, omitidos = [], []
    for r in df.to_dict("records"):
        firma = _firma(r)
        if existentes[firma] > 0:
            existentes[firma] -= 1
            omitidos.append(r)
            continue
        payload.append(
            {
                "ejercicio_fiscal": firma[0],
                "codigo_emisor": str(r["codigo_emisor"] or "").strip().upper()[:30],
                "nombre_emisor": str(r["nombre_emisor"] or "").strip().upper()[:250],
                "isin": str(r["isin"] or "").strip().upper()[:20],
                "clave": str(r["clave"] or "D").strip()[:60],
                "importe_integro": firma[1],
                "retenciones": firma[2],
                **{c: _texto(r.get(c)) for c in ("nif_emisor", "nif_declarante", "nombre_declarante", "tipo")},
                **{c: round(float(_texto(r.get(c)) or 0), 2) for c in ("penalizacion", "gastos_deducibles")},
            }
        )

    if payload:
        supabase.table(Tablas.INFORME_AEAT).insert(payload).execute()
    return payload, omitidos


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
            st.success(f"✅ Guardados {len(nuevos)} registros (omitidos {len(omitidos)} duplicados).")
            columnas = ["codigo_emisor", "nombre_emisor", "isin", "clave", "importe_integro", "retenciones"]
            for titulo, filas_tabla in (
                ("Los valores que se guardan son:", nuevos),
                ("Los valores duplicados son:", omitidos),
            ):
                st.markdown(f"##### {titulo}")
                if filas_tabla:
                    st.dataframe(pd.DataFrame(filas_tabla)[columnas], use_container_width=True, hide_index=True)
                else:
                    st.caption("Ninguno.")
        except Exception as e:
            st.error(f"❌ Error al guardar en `{Tablas.INFORME_AEAT}`: {e}")
