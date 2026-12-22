import gc
import re
import time
from datetime import datetime
import pandas as pd
import pdfplumber
import streamlit as st
from schema_db import Tablas
from utils import euro_a_numero, formatear_moneda, get_supabase


def _leer_drips_informe_fiscal_ing(archivos_pdf, mapa_emp_isin: dict):
    """
    Base de extracción del Informe Fiscal anual de ING (apartado G2).
    Usa extract_tables() para evitar que los nombres en varias líneas
    (ej. BRITISH AMERICAN / TOBACCO) descoloquen el ISIN y el importe.
    """
    drips_detectados = []
    errores = []

    patron_stock_div_fallback = re.compile(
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
            encontrados_archivo = []
            with pdfplumber.open(archivo) as pdf:
                for p in pdf.pages:
                    t_plain = p.extract_text() or ""
                    if "STOCK DIVIDEND" not in t_plain.upper():
                        continue

                    tablas = p.extract_tables() or []
                    encontrados_pagina = 0

                    for tabla in tablas:
                        for fila in tabla:
                            if not fila:
                                continue
                            celdas = [re.sub(r"\s+", " ", str(c or "")).strip() for c in fila]
                            idx_tipo = next(
                                (i for i, c in enumerate(celdas) if "STOCK DIVIDEND" in c.upper()),
                                -1,
                            )
                            if idx_tipo == -1:
                                continue

                            # Estructura esperada:
                            # [Núm. Cuenta, Cod. Tit., Título (ISIN), Mercado, Fecha, Tipo operación, Nº títulos, Importe total]
                            celdas_izq = [c for c in celdas[:idx_tipo] if c]
                            celdas_der = [c for c in celdas[idx_tipo + 1 :] if c]

                            fecha_raw = next(
                                (c for c in celdas_izq if re.match(r"^\d{2}/\d{2}/\d{4}$", c)),
                                "",
                            )
                            celda_titulo = next(
                                (c for c in celdas_izq if re.search(r"\([A-Z]{2}[A-Z0-9]{10}\)", c)),
                                "",
                            )
                            if not celda_titulo and celdas_izq:
                                cand_tit = [
                                    c
                                    for c in celdas_izq
                                    if not re.match(
                                        r"^(?:\d+|\d{2}/\d{2}/\d{4}|Internacional|Nacional)$",
                                        c,
                                        re.IGNORECASE,
                                    )
                                ]
                                if cand_tit:
                                    celda_titulo = cand_tit[0]

                            m_isin = re.search(r"\(([A-Z]{2}[A-Z0-9]{10})\)", celda_titulo)
                            isin_val = m_isin.group(1).upper() if m_isin else ""
                            nombre_raw = re.sub(r"\([A-Z]{2}[A-Z0-9]{10}\)", "", celda_titulo).strip().upper()

                            titulos_val = 0.0
                            importe_val = 0.0
                            if len(celdas_der) >= 2:
                                titulos_val = float(euro_a_numero(celdas_der[0]))
                                importe_val = round(float(euro_a_numero(celdas_der[1])), 2)
                            elif len(celdas_der) == 1:
                                nums_der = celdas_der[0].split()
                                if len(nums_der) >= 2:
                                    titulos_val = float(euro_a_numero(nums_der[0]))
                                    importe_val = round(float(euro_a_numero(nums_der[1])), 2)

                            if fecha_raw and titulos_val > 0:
                                try:
                                    fecha_sql = datetime.strptime(fecha_raw, "%d/%m/%Y").strftime("%Y-%m-%d")
                                except Exception:
                                    fecha_sql = fecha_raw

                                empresa_cat = mapa_emp_isin.get(isin_val, {}).get("NombreING") or nombre_raw
                                precio_unit = round(importe_val / titulos_val, 4) if titulos_val > 0 else 0.0

                                encontrados_archivo.append(
                                    {
                                        "Guardar": True,
                                        "Archivo": archivo.name,
                                        "Fecha": fecha_sql,
                                        "Empresa": empresa_cat.upper(),
                                        "ISIN": isin_val,
                                        "Titulos": titulos_val,
                                        "PrecioUnitEUR": precio_unit,
                                        "ImporteTotalEUR": importe_val,
                                        "Notas": f"DRIP / Stock Dividend ({archivo.name})",
                                    }
                                )
                                encontrados_pagina += 1

                    # Respaldo por texto plano si la página no tenía bordes de tabla detectables
                    if encontrados_pagina == 0:
                        texto_limpio = re.sub(r"\s+", " ", t_plain).strip()
                        for m in patron_stock_div_fallback.finditer(texto_limpio):
                            nombre_raw = re.sub(r"\s+", " ", m.group(1)).strip().upper()
                            nombre_raw = re.sub(
                                r"^(?:.*?\b\d{10}\s+\d+\s+|.*?\d+,\d{2}\s*€?\s+)", "", nombre_raw
                            ).strip()
                            fecha_raw = m.group(2).strip()
                            titulos_val = float(euro_a_numero(m.group(3)))
                            importe_val = round(float(euro_a_numero(m.group(4))), 2)
                            isin_val = m.group(5).strip().upper()

                            try:
                                fecha_sql = datetime.strptime(fecha_raw, "%d/%m/%Y").strftime("%Y-%m-%d")
                            except Exception:
                                fecha_sql = fecha_raw

                            empresa_cat = mapa_emp_isin.get(isin_val, {}).get("NombreING") or nombre_raw
                            precio_unit = round(importe_val / titulos_val, 4) if titulos_val > 0 else 0.0

                            encontrados_archivo.append(
                                {
                                    "Guardar": True,
                                    "Archivo": archivo.name,
                                    "Fecha": fecha_sql,
                                    "Empresa": empresa_cat.upper(),
                                    "ISIN": isin_val,
                                    "Titulos": titulos_val,
                                    "PrecioUnitEUR": precio_unit,
                                    "ImporteTotalEUR": importe_val,
                                    "Notas": f"DRIP / Stock Dividend ({archivo.name})",
                                }
                            )

            drips_detectados.extend(encontrados_archivo)
        except Exception as e:
            errores.append(f"{archivo.name}: {e}")
        finally:
            gc.collect()

    return drips_detectados, errores


def mostrar_extractor_ing():
    """Interfaz base del extractor del Informe Fiscal de ING partiendo del lector de DRIPs."""
    st.markdown("## Extractor Informe Fiscal ING (Base DRIPs)")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Usando el mismo motor de tablas (<code>pdfplumber.extract_tables()</code>) que la extracción de DRIPs.</p>",
        unsafe_allow_html=True,
    )

    try:
        supabase = get_supabase()
    except Exception as e:
        st.error(f"❌ Error de conexión con Supabase: {e}")
        return

    mapa_emp_isin = {}
    try:
        res_emp = supabase.table(Tablas.EMPRESAS).select("ISIN, NombreING").execute()
        for r in res_emp.data or []:
            isn = str(r.get("ISIN") or "").strip().upper()
            nom = str(r.get("NombreING") or "").strip().upper()
            if isn:
                mapa_emp_isin[isn] = {"ISIN": isn, "NombreING": nom}
    except Exception:
        pass

    archivos = st.file_uploader(
        "📄 Sube el PDF del Informe Fiscal anual de ING",
        type=["pdf"],
        accept_multiple_files=True,
        key="uploader_extractor_ing_base",
    )

    if not archivos:
        return

    firma = "|".join(f"{a.name}:{a.size}" for a in archivos)
    if st.session_state.get("ing_base_firma") != firma:
        filas, errores = _leer_drips_informe_fiscal_ing(archivos, mapa_emp_isin)
        st.session_state["ing_base_firma"] = firma
        st.session_state["ing_base_filas"] = filas
        st.session_state["ing_base_errores"] = errores

    for err in st.session_state.get("ing_base_errores", []):
        st.warning(f"⚠️ Error leyendo `{err}`")

    filas = st.session_state.get("ing_base_filas", [])
    if not filas:
        st.info("ℹ️ No se encontraron líneas `STOCK DIVIDEND` en el PDF subido.")
        return

    st.markdown(f"##### 👀 Se han detectado **{len(filas)}** filas:")
    df_edit = st.data_editor(
        pd.DataFrame(filas),
        use_container_width=True,
        hide_index=True,
        key="editor_extractor_ing_base",
        column_config={
            "Guardar": st.column_config.CheckboxColumn("Guardar", default=True),
            "Archivo": st.column_config.TextColumn("Archivo PDF", disabled=True),
            "Fecha": st.column_config.TextColumn("Fecha (YYYY-MM-DD)"),
            "Empresa": st.column_config.TextColumn("Empresa"),
            "ISIN": st.column_config.TextColumn("ISIN"),
            "Titulos": st.column_config.NumberColumn("Títulos", min_value=0.0, step=1.0, format="%.4f"),
            "PrecioUnitEUR": st.column_config.NumberColumn("Precio Ud. (€)", format="%.4f €"),
            "ImporteTotalEUR": st.column_config.NumberColumn("Importe Total (€)", format="%.2f €"),
            "Notas": st.column_config.TextColumn("Notas"),
        },
    )

    df_sel = df_edit[df_edit["Guardar"] == True]
    k1, k2 = st.columns(2)
    k1.metric("Filas seleccionadas", len(df_sel))
    k2.metric(
        "Importe total",
        formatear_moneda(pd.to_numeric(df_sel["ImporteTotalEUR"], errors="coerce").sum()),
    )

    if st.button("🔄 Recargar lectura del PDF", key="btn_reload_ing_base"):
        st.session_state.pop("ing_base_firma", None)
        st.session_state.pop("ing_base_filas", None)
        st.session_state.pop("ing_base_errores", None)
        time.sleep(0.2)
        st.rerun()
