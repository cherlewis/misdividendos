import gc
import re
import time
from datetime import datetime
import pandas as pd
import pdfplumber
import streamlit as st
from schema_db import Tablas
from utils import euro_a_numero, formatear_moneda, get_supabase


def _inferir_pais_por_isin(isin: str, empresa: str = "") -> str:
    """Infiere el país fiscal a partir del prefijo ISO del ISIN o del nombre."""
    cod = str(isin or "").strip().upper()[:2]
    mapa_iso = {
        "ES": "España",
        "US": "EE. UU.",
        "GB": "Reino Unido",
        "FR": "Francia",
        "DE": "Alemania",
        "NL": "Países Bajos",
        "IT": "Italia",
        "PT": "Portugal",
        "CH": "Suiza",
        "BE": "Bélgica",
        "IE": "Irlanda",
        "CA": "Canadá",
        "JP": "Japón",
        "NO": "Noruega",
        "SE": "Suecia",
        "FI": "Finlandia",
    }
    if cod in mapa_iso:
        return mapa_iso[cod]
    emp_u = str(empresa or "").upper()
    if "UNITED KINGDOM" in emp_u or "BRITAIN" in emp_u:
        return "Reino Unido"
    return "Extranjero"


def _calcular_retencion_recuperable(pais: str, bruto: float, ret_origen: float) -> float:
    """Calcula la retención en origen recuperable estimada (tope habitual del 15%)."""
    if ret_origen <= 0 or bruto <= 0:
        return 0.0
    p_u = str(pais or "").strip().upper()
    if p_u in ("ESPAÑA", "ES", "REINO UNIDO", "UK"):
        return 0.0
    return round(min(ret_origen, bruto * 0.15), 2)


def _parsear_pdfs_informe_ing(archivos_pdf, mapa_isin_empresa: dict, ejercicio_defecto: int):
    """
    Extrae filas de dividendos / STOCK DIVIDEND (DRIPs) / rendimientos del Informe Fiscal de ING.
    Prioriza tablas (pdfplumber.extract_tables) y usa respaldo regex sobre texto normalizado.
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

    patron_stock_div = re.compile(
        r"([A-Z0-9][A-Z0-9\s\.\-&/]+?)\s+"
        r"(?:Internacional|Nacional)\s+"
        r"(\d{2}/\d{2}/\d{4})\s+"
        r"STOCK\s+DIVIDEND\s+"
        r"(\d+(?:[.,]\d+)?)\s+"
        r"(\d{1,3}(?:\.\d{3})*,\d{2})\s*€?\s*"
        r"(?:[A-Z\s]{0,35})?\(([A-Z]{2}[A-Z0-9]{10})\)",
        re.IGNORECASE,
    )

    for archivo in archivos_pdf:
        try:
            encontrados = 0
            with pdfplumber.open(archivo) as pdf:
                for idx_p, pagina in enumerate(pdf.pages, start=1):
                    texto_plano = pagina.extract_text() or ""
                    tablas = pagina.extract_tables() or []

                    # 1) Lectura estructurada por tablas
                    for tabla in tablas:
                        for fila in tabla:
                            if not fila:
                                continue
                            celdas = [re.sub(r"\s+", " ", str(c or "")).strip() for c in fila]
                            texto_fila = " ".join(celdas).upper()
                            if not any(
                                k in texto_fila
                                for k in ("DIVIDENDO", "STOCK DIVIDEND", "CUPÓN", "CUPON", "RENDIMIENTO")
                            ):
                                continue

                            m_isin = re.search(r"\b([A-Z]{2}[A-Z0-9]{10})\b", texto_fila)
                            isin = m_isin.group(1) if m_isin else ""

                            m_fecha = re.search(r"\b(\d{2}/\d{2}/\d{4})\b", texto_fila)
                            fecha_sql = ""
                            ejercicio = int(ejercicio_defecto)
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
                            if len(importes) < 1:
                                continue

                            es_stock_div = "STOCK DIVIDEND" in texto_fila
                            if es_stock_div and len(importes) == 1:
                                bruto = abs(importes[0])
                                ret_ori = 0.0
                                ret_des = 0.0
                            elif len(importes) >= 3:
                                bruto = abs(importes[0])
                                ret_ori = abs(importes[1])
                                ret_des = abs(importes[2])
                            elif len(importes) == 2:
                                bruto = abs(importes[0])
                                ret_ori = 0.0
                                ret_des = abs(importes[1])
                            else:
                                continue

                            empresa_db = mapa_isin_empresa.get(isin, "")
                            empresa_raw = empresa_db or next(
                                (c for c in celdas if len(c) > 3 and not re.match(r"^[\d\.,\s€]+$", c)),
                                isin or "DESCONOCIDA",
                            )
                            empresa = re.sub(r"\s*\([A-Z]{2}[A-Z0-9]{10}\)", "", empresa_raw).strip().upper()
                            concepto = "STOCK DIVIDEND" if es_stock_div else "DIVIDENDO"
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

                    # 2) Respaldo por texto plano si no hubo filas detectadas en tablas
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
                                ejercicio = int(ejercicio_defecto)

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

                        for m in patron_stock_div.finditer(texto_limpio):
                            isin = m.group(5).strip().upper()
                            fecha_raw = m.group(2).strip()
                            try:
                                dt = datetime.strptime(fecha_raw, "%d/%m/%Y")
                                fecha_sql = dt.strftime("%Y-%m-%d")
                                ejercicio = dt.year
                            except Exception:
                                fecha_sql = fecha_raw
                                ejercicio = int(ejercicio_defecto)

                            bruto = round(abs(float(euro_a_numero(m.group(4)))), 2)
                            empresa_raw = m.group(1).strip().upper()
                            empresa = (mapa_isin_empresa.get(isin) or empresa_raw).strip().upper()
                            pais = _inferir_pais_por_isin(isin, empresa)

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
                                    "concepto": "STOCK DIVIDEND",
                                    "importe_bruto": bruto,
                                    "retencion_origen": 0.0,
                                    "retencion_destino": 0.0,
                                    "retencion_recuperable": 0.0,
                                }
                            )
        except Exception as e:
            errores.append(f"{archivo.name}: {e}")
        finally:
            gc.collect()

    return registros, errores


def mostrar_extractor_ing():
    """Solicita el PDF del Informe Fiscal de ING, lo lee y permite guardarlo en Supabase."""
    st.markdown("## Extractor Informe Fiscal ING")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Sube el PDF de tu Informe Fiscal anual de ING para extraer dividendos, retenciones y <code>STOCK DIVIDEND</code> hacia <code>informefiscaling</code>.</p>",
        unsafe_allow_html=True,
    )

    with st.expander("🛠️ Depuración (estado del módulo y uploader)", expanded=True):
        st.write(
            {
                "modulo": __name__,
                "archivo": __file__,
                "streamlit_version": st.__version__,
                "session_keys_ing": [k for k in st.session_state.keys() if "ing" in k.lower()],
            }
        )

    supabase = None
    try:
        supabase = get_supabase()
        st.caption("✅ Conexión Supabase inicializada.")
    except Exception as e:
        st.warning(f"⚠️ No se pudo conectar con Supabase al cargar el formulario: {e}")

    ejercicio_defecto = datetime.now().year - 1
    ejercicio_sel = st.number_input(
        "📅 Ejercicio fiscal por defecto",
        min_value=2018,
        max_value=2050,
        value=ejercicio_defecto,
        key="ing_ext_ejercicio",
    )

    mapa_isin_empresa = {}
    if supabase is not None:
        try:
            res_emp = supabase.table(Tablas.EMPRESAS).select("ISIN, NombreING").execute()
            for r in res_emp.data or []:
                isn = str(r.get("ISIN") or "").strip().upper()
                nom = str(r.get("NombreING") or "").strip().upper()
                if isn and nom:
                    mapa_isin_empresa[isn] = nom
        except Exception as e:
            st.caption(f"Aviso: no se pudo cargar el catálogo de empresas ({e}).")

    archivos = None
    try:
        archivos = st.file_uploader(
            "📄 Sube aquí tu Informe Fiscal de ING (PDF)",
            type=["pdf"],
            accept_multiple_files=True,
            key="uploader_informe_fiscal_ing_pdf_v3",
        )
    except Exception as e:
        st.error(f"❌ Excepción al renderizar st.file_uploader: {e}")

    if not archivos:
        st.info("👆 Selecciona o arrastra uno o varios archivos PDF del Informe Fiscal de ING para comenzar la lectura.")
        if st.button("🧹 Limpiar caché/estado ING", key="btn_clear_ing_debug"):
            for k in list(st.session_state.keys()):
                if "ing_ext" in k or "informe_fiscal_ing" in k:
                    st.session_state.pop(k, None)
            st.rerun()
        return

    firma = "|".join(f"{a.name}:{a.size}" for a in archivos)
    if st.session_state.get("ing_ext_firma") != firma:
        with st.spinner("Leyendo PDF(s) del Informe Fiscal de ING..."):
            filas, errores = _parsear_pdfs_informe_ing(archivos, mapa_isin_empresa, int(ejercicio_sel))
        st.session_state["ing_ext_firma"] = firma
        st.session_state["ing_ext_filas"] = filas
        st.session_state["ing_ext_errores"] = errores

    for err in st.session_state.get("ing_ext_errores", []):
        st.warning(f"⚠️ Error leyendo `{err}`")

    filas = st.session_state.get("ing_ext_filas", [])
    if not filas:
        st.warning(
            "⚠️ No se detectaron filas de dividendos/rendimientos en el PDF subido. Comprueba que el PDF tenga texto seleccionable (no escaneado)."
        )
        if st.button("🔄 Reintentar lectura del PDF", key="btn_retry_ing_empty"):
            st.session_state.pop("ing_ext_firma", None)
            st.rerun()
        return

    st.markdown(f"##### 👀 Se han detectado **{len(filas)}** operaciones (revisa o edita antes de guardar):")
    df_edit = st.data_editor(
        pd.DataFrame(filas),
        use_container_width=True,
        hide_index=True,
        key="editor_informe_fiscal_ing",
        column_config={
            "Guardar": st.column_config.CheckboxColumn("Guardar", default=True),
            "Archivo": st.column_config.TextColumn("Archivo", disabled=True),
            "Página": st.column_config.NumberColumn("Pág.", disabled=True),
            "ejercicio_fiscal": st.column_config.NumberColumn("Ejercicio", format="%d"),
            "fecha": st.column_config.TextColumn("Fecha (YYYY-MM-DD)"),
            "isin": st.column_config.TextColumn("ISIN"),
            "empresa": st.column_config.TextColumn("Empresa"),
            "pais": st.column_config.TextColumn("País"),
            "concepto": st.column_config.TextColumn("Concepto"),
            "importe_bruto": st.column_config.NumberColumn("Bruto (€)", format="%.2f €"),
            "retencion_origen": st.column_config.NumberColumn("Ret. Origen (€)", format="%.2f €"),
            "retencion_destino": st.column_config.NumberColumn("Ret. Destino (€)", format="%.2f €"),
            "retencion_recuperable": st.column_config.NumberColumn("Recup. (€)", format="%.2f €"),
        },
    )

    df_guardar = df_edit[df_edit["Guardar"] == True].copy()
    k1, k2, k3 = st.columns(3)
    k1.metric("Filas seleccionadas", len(df_guardar))
    k2.metric(
        "Bruto total",
        formatear_moneda(pd.to_numeric(df_guardar["importe_bruto"], errors="coerce").sum()),
    )
    k3.metric(
        "Ret. destino total",
        formatear_moneda(pd.to_numeric(df_guardar["retencion_destino"], errors="coerce").sum()),
    )

    col_g, col_r = st.columns([3, 1])
    with col_g:
        guardar_click = st.button(
            f"☁️ Guardar {len(df_guardar)} registro(s) en Supabase ({Tablas.INFORME_ING})",
            type="primary",
            use_container_width=True,
            disabled=df_guardar.empty,
        )
    with col_r:
        if st.button("🔄 Releer PDF", use_container_width=True, key="btn_reload_ing_pdf"):
            st.session_state.pop("ing_ext_firma", None)
            st.session_state.pop("ing_ext_filas", None)
            st.session_state.pop("ing_ext_errores", None)
            time.sleep(0.2)
            st.rerun()

    if guardar_click:
        if supabase is None:
            st.error("❌ No hay conexión activa con Supabase para guardar los registros.")
            return
        with st.spinner("Comprobando duplicados y guardando en Supabase..."):
            try:
                ejercicios = sorted({int(x) for x in df_guardar["ejercicio_fiscal"].dropna()})
                firmas_existentes = set()
                for ej in ejercicios:
                    res_ex = (
                        supabase.table(Tablas.INFORME_ING)
                        .select("ejercicio_fiscal, isin, empresa, importe_bruto, retencion_destino")
                        .eq("ejercicio_fiscal", ej)
                        .execute()
                    )
                    for r in res_ex.data or []:
                        firmas_existentes.add(
                            f"{r.get('ejercicio_fiscal')}|{str(r.get('isin') or '').upper()}|{str(r.get('empresa') or '').upper()}|{round(float(r.get('importe_bruto') or 0), 2)}|{round(float(r.get('retencion_destino') or 0), 2)}"
                        )

                payload, omitidos = [], 0
                for _, r in df_guardar.iterrows():
                    ej = int(r["ejercicio_fiscal"])
                    isin = str(r["isin"] or "").strip().upper()
                    emp = str(r["empresa"] or "").strip().upper()
                    bruto = round(float(r["importe_bruto"] or 0.0), 2)
                    ret_des = round(float(r["retencion_destino"] or 0.0), 2)
                    ret_ori = round(float(r["retencion_origen"] or 0.0), 2)
                    ret_rec = round(float(r["retencion_recuperable"] or 0.0), 2)

                    firma_row = f"{ej}|{isin}|{emp}|{bruto}|{ret_des}"
                    if firma_row in firmas_existentes:
                        omitidos += 1
                        continue

                    payload.append(
                        {
                            "ejercicio_fiscal": ej,
                            "fecha": str(r["fecha"] or "").strip() or None,
                            "isin": isin[:20],
                            "empresa": emp[:250],
                            "pais": str(r["pais"] or "").strip()[:80],
                            "concepto": str(r["concepto"] or "DIVIDENDO").strip().upper()[:60],
                            "importe_bruto": bruto,
                            "retencion_origen": ret_ori,
                            "retencion_destino": ret_des,
                            "retencion_recuperable": ret_rec,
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
