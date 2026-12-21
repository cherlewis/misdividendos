import gc
import re
import time
from datetime import datetime
import pandas as pd
import pdfplumber
import streamlit as st
from schema_db import Tablas
from utils import euro_a_numero, formatear_moneda, get_supabase


# Países con tope habitual del 15 % en convenio (respaldo histórico)
PAISES_TOPE_15 = {"FRANCIA", "ALEMANIA", "ESTADOS UNIDOS", "USA", "EE. UU.", "REINO UNIDO", "UK"}


def _inferir_pais_por_isin(isin: str, nombre_emp: str) -> str:
    """Infiere el país de forma conservadora a partir del prefijo ISO del ISIN."""
    isn = (isin or "").strip().upper()
    prefijos = {
        "ES": "ESPAÑA",
        "US": "ESTADOS UNIDOS",
        "GB": "REINO UNIDO",
        "FR": "FRANCIA",
        "DE": "ALEMANIA",
        "NL": "PAÍSES BAJOS",
        "IT": "ITALIA",
        "PT": "PORTUGAL",
        "CH": "SUIZA",
        "IE": "IRLANDA",
        "BE": "BÉLGICA",
        "FI": "FINLANDIA",
        "NO": "NORUEGA",
        "SE": "SUECIA",
        "DK": "DINAMARCA",
        "JP": "JAPÓN",
        "CA": "CANADÁ",
    }
    pais = prefijos.get(isn[:2], "EXTRANJERO" if isn else "ESPAÑA")
    if "UNILEVER" in (nombre_emp or "").upper() and isn.startswith("GB"):
        return "REINO UNIDO"
    return pais


def _calcular_retencion_recuperable(pais: str, bruto: float, ret_origen: float) -> float:
    """
    Calcula la retención en origen recuperable.
    Si el país está en PAISES_TOPE_15 aplica min(ret_origen, bruto * 0.15);
    en caso contrario conserva ret_origen acotada al bruto.
    """
    bruto_f = max(0.0, float(bruto or 0.0))
    ret_f = max(0.0, float(ret_origen or 0.0))
    if ret_f <= 0 or bruto_f <= 0:
        return 0.0
    pais_u = (pais or "").strip().upper()
    if pais_u in PAISES_TOPE_15:
        return round(min(ret_f, bruto_f * 0.15), 2)
    return round(min(ret_f, bruto_f), 2)


def _parsear_pdfs_informe_ing(archivos_pdf, mapa_isin_empresa: dict, ejercicio_defecto: int):
    """
    Extrae filas de dividendos / rendimientos del Informe Fiscal de ING.
    Prioriza tablas (pdfplumber) y usa respaldo regex sobre texto normalizado.
    """
    registros = []
    errores = []

    patron_linea = re.compile(
        r"(?P<empresa>[A-Z0-9][A-Z0-9\s\.\-&/]+?)\s+"
        r"(?P<fecha>\d{2}/\d{2}/\d{4})\s+"
        r"(?P<concepto>DIVIDENDO(?:\s+STOCK)?|STOCK\s+DIVIDEND|RENDIMIENTO|CUP[ÓO]N)\s+"
        r"(?P<bruto>\d{1,3}(?:\.\d{3})*,\d{2})\s+"
        r"(?P<ret_ori>\d{1,3}(?:\.\d{3})*,\d{2})\s+"
        r"(?P<ret_des>\d{1,3}(?:\.\d{3})*,\d{2})"
        r"(?:\s+\((?P<isin>[A-Z]{2}[A-Z0-9]{10})\))?",
        re.IGNORECASE,
    )

    for archivo in archivos_pdf:
        try:
            encontrados = 0
            with pdfplumber.open(archivo) as pdf:
                for idx_p, pagina in enumerate(pdf.pages, start=1):
                    texto_plano = pagina.extract_text() or ""
                    tablas = pagina.extract_tables() or []

                    # 1) Intento estructurado por tablas
                    for tabla in tablas:
                        for fila in tabla:
                            if not fila:
                                continue
                            celdas = [re.sub(r"\s+", " ", str(c or "")).strip() for c in fila]
                            texto_fila = " ".join(celdas).upper()
                            if not any(k in texto_fila for k in ("DIVIDENDO", "STOCK DIVIDEND", "CUPÓN", "CUPON")):
                                continue

                            m_isin = re.search(r"\b([A-Z]{2}[A-Z0-9]{10})\b", texto_fila)
                            isin = m_isin.group(1) if m_isin else ""

                            m_fecha = re.search(r"\b(\d{2}/\d{2}/\d{4})\b", texto_fila)
                            fecha_sql = ""
                            ejercicio = ejercicio_defecto
                            if m_fecha:
                                try:
                                    dt = datetime.strptime(m_fecha.group(1), "%d/%m/%Y")
                                    fecha_sql = dt.strftime("%Y-%m-%d")
                                    ejercicio = dt.year
                                except Exception:
                                    fecha_sql = m_fecha.group(1)

                            importes = [
                                round(float(euro_a_numero(x)), 2)
                                for x in re.findall(r"\b\d{1,3}(?:\.\d{3})*,\d{2}\b", texto_fila)
                            ]
                            if len(importes) < 2:
                                continue

                            bruto = abs(importes[0])
                            ret_ori = abs(importes[1]) if len(importes) >= 3 else 0.0
                            ret_des = abs(importes[2]) if len(importes) >= 3 else abs(importes[1])

                            empresa_db = mapa_isin_empresa.get(isin, "")
                            empresa_raw = empresa_db or next(
                                (c for c in celdas if len(c) > 3 and not re.match(r"^[\d\.,\s€]+$", c)),
                                isin or "DESCONOCIDA",
                            )
                            empresa = re.sub(r"\s*\([A-Z]{2}[A-Z0-9]{10}\)", "", empresa_raw).strip().upper()
                            concepto = "STOCK DIVIDEND" if "STOCK DIVIDEND" in texto_fila else "DIVIDENDO"
                            pais = _inferir_pais_por_isin(isin, empresa)
                            ret_recup = _calcular_retencion_recuperable(pais, bruto, ret_ori)

                            registros.append(
                                {
                                    "Guardar": True,
                                    "Archivo": archivo.name,
                                    "Página": idx_p,
                                    "ejercicio_fiscal": int(ejercicio),
                                    "fecha": fecha_sql,
                                    "isin": isin,
                                    "empresa": empresa[:250],
                                    "pais": pais,
                                    "concepto": concepto,
                                    "importe_bruto": bruto,
                                    "retencion_origen": ret_ori,
                                    "retencion_destino": ret_des,
                                    "retencion_recuperable": ret_recup,
                                }
                            )
                            encontrados += 1

                    # 2) Respaldo por texto plano si no hubo filas en tablas
                    if encontrados == 0 and texto_plano.strip():
                        texto_limpio = re.sub(r"\s+", " ", texto_plano)
                        for m in patron_linea.finditer(texto_limpio):
                            isin = (m.group("isin") or "").strip().upper()
                            fecha_raw = m.group("fecha")
                            try:
                                dt = datetime.strptime(fecha_raw, "%d/%m/%Y")
                                fecha_sql = dt.strftime("%Y-%m-%d")
                                ejercicio = dt.year
                            except Exception:
                                fecha_sql = fecha_raw
                                ejercicio = ejercicio_defecto

                            bruto = round(abs(float(euro_a_numero(m.group("bruto")))), 2)
                            ret_ori = round(abs(float(euro_a_numero(m.group("ret_ori")))), 2)
                            ret_des = round(abs(float(euro_a_numero(m.group("ret_des")))), 2)
                            empresa = (mapa_isin_empresa.get(isin) or m.group("empresa")).strip().upper()
                            pais = _inferir_pais_por_isin(isin, empresa)
                            ret_recup = _calcular_retencion_recuperable(pais, bruto, ret_ori)

                            registros.append(
                                {
                                    "Guardar": True,
                                    "Archivo": archivo.name,
                                    "Página": idx_p,
                                    "ejercicio_fiscal": int(ejercicio),
                                    "fecha": fecha_sql,
                                    "isin": isin,
                                    "empresa": empresa[:250],
                                    "pais": pais,
                                    "concepto": m.group("concepto").strip().upper(),
                                    "importe_bruto": bruto,
                                    "retencion_origen": ret_ori,
                                    "retencion_destino": ret_des,
                                    "retencion_recuperable": ret_recup,
                                }
                            )
        except Exception as e:
            errores.append(f"{archivo.name}: {e}")
        finally:
            gc.collect()

    return registros, errores


def mostrar_extractor_ing():
    """Interfaz del extractor para el Informe Fiscal de ING."""
    st.markdown("## Extractor Informe Fiscal ING")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Extrae dividendos, retenciones y deducción recuperable desde el PDF fiscal de ING hacia <code>informefiscaling</code>.</p>",
        unsafe_allow_html=True,
    )

    try:
        supabase = get_supabase()
    except Exception as e:
        st.error(f"❌ Error de conexión con Supabase: {e}")
        return

    ejercicio_defecto = datetime.now().year - 1
    ejercicio_sel = st.number_input(
        "📅 Ejercicio fiscal por defecto",
        min_value=2018,
        max_value=2050,
        value=ejercicio_defecto,
        key="ing_ext_ejercicio",
    )

    mapa_isin_empresa = {}
    try:
        res_emp = supabase.table(Tablas.EMPRESAS).select("ISIN, NombreING").execute()
        for r in res_emp.data or []:
            isn = str(r.get("ISIN") or "").strip().upper()
            nom = str(r.get("NombreING") or "").strip().upper()
            if isn and nom:
                mapa_isin_empresa[isn] = nom
    except Exception:
        pass

    archivos = st.file_uploader(
        "📄 Sube uno o varios PDFs del Informe Fiscal ING",
        type=["pdf"],
        accept_multiple_files=True,
        key="uploader_extractor_ing_nuevo",
    )

    if not archivos:
        return

    firma = "|".join(f"{a.name}:{a.size}" for a in archivos)
    if st.session_state.get("ing_ext_firma") != firma:
        filas, errores = _parsear_pdfs_informe_ing(archivos, mapa_isin_empresa, int(ejercicio_sel))
        st.session_state["ing_ext_firma"] = firma
        st.session_state["ing_ext_filas"] = filas
        st.session_state["ing_ext_errores"] = errores

    for err in st.session_state.get("ing_ext_errores", []):
        st.warning(f"⚠️ {err}")

    filas = st.session_state.get("ing_ext_filas", [])
    if not filas:
        st.info("No se detectaron líneas de dividendos en los PDFs seleccionados.")
        return

    df_edit = st.data_editor(
        pd.DataFrame(filas),
        use_container_width=True,
        hide_index=True,
        key="editor_extractor_ing_nuevo",
    )

    df_guardar = df_edit[df_edit["Guardar"] == True].copy()
    if df_guardar.empty:
        st.info("Marca al menos una fila para guardar.")
        return

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Filas seleccionadas", len(df_guardar))
    k2.metric("Bruto total", formatear_moneda(pd.to_numeric(df_guardar["importe_bruto"], errors="coerce").sum()))
    k3.metric("Ret. destino", formatear_moneda(pd.to_numeric(df_guardar["retencion_destino"], errors="coerce").sum()))
    k4.metric("Recup. origen", formatear_moneda(pd.to_numeric(df_guardar["retencion_recuperable"], errors="coerce").sum()))

    if st.button("☁️ Guardar en Supabase (informefiscaling)", type="primary", use_container_width=True):
        with st.spinner("Comprobando duplicados y guardando..."):
            try:
                ejercicios = sorted({int(x) for x in df_guardar["ejercicio_fiscal"].dropna()})
                firmas_existentes = set()
                for ej in ejercicios:
                    res_ex = (
                        supabase.table(Tablas.INFORME_ING)
                        .select("ejercicio_fiscal, isin, importe_bruto, retencion_destino")
                        .eq("ejercicio_fiscal", ej)
                        .execute()
                    )
                    for r in res_ex.data or []:
                        firmas_existentes.add(
                            f"{r.get('ejercicio_fiscal')}|{str(r.get('isin') or '').upper()}|{round(float(r.get('importe_bruto') or 0), 2)}|{round(float(r.get('retencion_destino') or 0), 2)}"
                        )

                payload, omitidos = [], 0
                for _, r in df_guardar.iterrows():
                    ej = int(r["ejercicio_fiscal"])
                    isin = str(r["isin"] or "").strip().upper()
                    bruto = round(float(r["importe_bruto"] or 0.0), 2)
                    ret_ori = round(float(r["retencion_origen"] or 0.0), 2)
                    ret_des = round(float(r["retencion_destino"] or 0.0), 2)
                    pais = str(r["pais"] or "ESPAÑA").strip().upper()
                    recup = round(
                        float(r["retencion_recuperable"] or _calcular_retencion_recuperable(pais, bruto, ret_ori)),
                        2,
                    )

                    firma_row = f"{ej}|{isin}|{bruto}|{ret_des}"
                    if firma_row in firmas_existentes:
                        omitidos += 1
                        continue

                    payload.append(
                        {
                            "ejercicio_fiscal": ej,
                            "fecha": str(r["fecha"] or "").strip() or None,
                            "isin": isin,
                            "empresa": str(r["empresa"] or "").strip().upper()[:250],
                            "pais": pais,
                            "concepto": str(r["concepto"] or "DIVIDENDO").strip().upper(),
                            "importe_bruto": bruto,
                            "retencion_origen": ret_ori,
                            "retencion_destino": ret_des,
                            "retencion_recuperable": recup,
                        }
                    )
                    firmas_existentes.add(firma_row)

                if payload:
                    supabase.table(Tablas.INFORME_ING).insert(payload).execute()
                    st.success(f"✅ Guardados {len(payload)} registros (omitidos {omitidos} duplicados).")
                    st.session_state.pop("ing_ext_firma", None)
                    st.session_state.pop("ing_ext_filas", None)
                    st.session_state.pop("ing_ext_errores", None)
                    time.sleep(1.2)
                    st.rerun()
                else:
                    st.info(f"ℹ️ Todos los registros ({omitidos}) ya existían en `{Tablas.INFORME_ING}`.")
            except Exception as e:
                st.error(f"❌ Error al guardar en `{Tablas.INFORME_ING}`: {e}")
