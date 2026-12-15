import gc
import io
import re
import time
import zipfile
from datetime import datetime
import pandas as pd
import pdfplumber
import streamlit as st
from schema_db import Tablas, ColDerechos as D, ColCompraVenta as CV, ColEmpresas as E, cols
from utils import (
    MAP_DERECHOS_MATRIZ,
    buscar_dato,
    euro_a_numero,
    formatear_moneda,
    formato_numero_tabla,
    get_supabase,
    resolver_matriz_operacion,
)


### ==========================================
### 🛠️ GESTIÓN CRUD DE MOVIMIENTOS COMPRA/VENTA
### ==========================================
def _gestionar_tabla_movimientos_cv():
    """
    Tabla interactiva de consulta, edición, alta y borrado sobre MovimientosCompraVenta en Supabase.
    Replica el patrón de 'Tabla de Equivalencias' del Gestor de Derechos.
    """
    st.markdown("---")
    with st.expander(
        "📋 Tabla de Movimientos Guardados (`MovimientosCompraVenta`) — Editar, añadir o eliminar",
        expanded=False,
    ):
        st.caption(
            "Consulta, filtra, modifica o elimina operaciones ya registradas en `MovimientosCompraVenta`. "
            "Los cambios impactarán directamente en el cálculo FIFO de **Mi Cartera**."
        )

        try:
            supabase = get_supabase()
            res = (
                supabase.table(Tablas.COMPRA_VENTA)
                .select("*")
                .order(CV.FECHA_EJECUCION, desc=True)
                .order(CV.ID, desc=True)
                .execute()
            )
            registros = res.data or []
        except Exception as e:
            st.error(f"❌ Error al cargar `{Tablas.COMPRA_VENTA}` desde Supabase: {e}")
            return

        # Mapa auxiliar ISIN -> NombreING desde tabla Empresas para facilitar la identificación visual
        mapa_isin_empresa = {}
        try:
            res_emp = supabase.table(Tablas.EMPRESAS).select(cols(E.ISIN, E.NOMBRE_ING)).execute()
            for r_emp in res_emp.data or []:
                isn = str(r_emp.get(E.ISIN) or "").strip().upper()
                nom = str(r_emp.get(E.NOMBRE_ING) or "").strip()
                if isn and nom:
                    mapa_isin_empresa[isn] = nom
        except Exception:
            pass

        if "cv_editor_version" not in st.session_state:
            st.session_state["cv_editor_version"] = 0

        columnas_db = [
            CV.ID,
            CV.FECHA_EJECUCION,
            CV.ISIN,
            CV.TIPO_OPERACION,
            CV.TITULOS,
            CV.PRECIO,
            "Divisa",
            "TipoCambio",
            CV.IMPORTE_OP,
            CV.COMISION,
            CV.GASTOS,
            CV.COMISION_CAMBIO,
            CV.TOTAL_COMISION,
            CV.IMPORTE_TOTAL,
        ]

        if registros:
            df_raw = pd.DataFrame(registros)
            for col in columnas_db:
                if col not in df_raw.columns:
                    df_raw[col] = None

            df_raw["Empresa (Ref.)"] = (
                df_raw[CV.ISIN]
                .fillna("")
                .astype(str)
                .str.strip()
                .str.upper()
                .map(mapa_isin_empresa)
                .fillna("—")
            )

            # Barra de filtros
            col_f1, col_f2, col_f3, col_f4 = st.columns([1.8, 1.5, 1.2, 0.9])
            with col_f1:
                filtro_txt = st.text_input(
                    "🔍 Buscar ISIN o Empresa",
                    placeholder="Ej. ES0144580Y14, Iberdrola...",
                    key="cv_crud_filtro_txt",
                ).strip().lower()

            tipos_disponibles = ["Todos"] + sorted(
                df_raw[CV.TIPO_OPERACION].dropna().astype(str).str.strip().unique().tolist()
            )
            with col_f2:
                filtro_tipo = st.selectbox(
                    "🏷️ Tipo Operación",
                    options=tipos_disponibles,
                    key="cv_crud_filtro_tipo",
                )

            anios_cv = sorted(
                list(
                    {
                        str(f)[:4]
                        for f in df_raw[CV.FECHA_EJECUCION].dropna().astype(str)
                        if len(str(f)) >= 4 and str(f)[:4].isdigit()
                    }
                ),
                reverse=True,
            )
            with col_f3:
                filtro_anio = st.selectbox(
                    "📅 Año",
                    options=["Todos"] + anios_cv,
                    key="cv_crud_filtro_anio",
                )

            with col_f4:
                st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                if st.button("🔄 Recargar", key="cv_crud_btn_recargar", use_container_width=True):
                    st.session_state["cv_editor_version"] += 1
                    st.rerun()

            df_filtrado = df_raw.copy()
            if filtro_txt:
                df_filtrado = df_filtrado[
                    df_filtrado[CV.ISIN].fillna("").astype(str).str.lower().str.contains(filtro_txt, na=False)
                    | df_filtrado["Empresa (Ref.)"].astype(str).str.lower().str.contains(filtro_txt, na=False)
                ]
            if filtro_tipo != "Todos":
                df_filtrado = df_filtrado[
                    df_filtrado[CV.TIPO_OPERACION].fillna("").astype(str).str.strip() == filtro_tipo
                ]
            if filtro_anio != "Todos":
                df_filtrado = df_filtrado[
                    df_filtrado[CV.FECHA_EJECUCION].fillna("").astype(str).str.startswith(filtro_anio)
                ]

            df_filtrado = df_filtrado.reset_index(drop=True)
        else:
            df_filtrado = pd.DataFrame(columns=["Empresa (Ref.)"] + columnas_db)

        df_filtrado["_eliminar"] = False
        cols_editor = ["_eliminar", CV.ID, "Empresa (Ref.)"] + [c for c in columnas_db if c != CV.ID]

        editor_key = f"editor_movs_cv_{st.session_state['cv_editor_version']}"
        df_editado = st.data_editor(
            df_filtrado[cols_editor],
            key=editor_key,
            use_container_width=True,
            num_rows="dynamic",
            hide_index=True,
            disabled=[CV.ID, "Empresa (Ref.)"],
            column_config={
                "_eliminar": st.column_config.CheckboxColumn("🗑️ Borrar", default=False),
                CV.ID: st.column_config.NumberColumn("ID", format="%d"),
                "Empresa (Ref.)": st.column_config.TextColumn("Empresa (Catálogo)"),
                CV.FECHA_EJECUCION: st.column_config.TextColumn("Fecha (YYYY-MM-DD)"),
                CV.ISIN: st.column_config.TextColumn("ISIN", max_chars=12),
                CV.TIPO_OPERACION: st.column_config.SelectboxColumn(
                    "Tipo Operación",
                    options=[
                        "Compra",
                        "Venta",
                        "Suscripción Liberada (Scrip)",
                        "Compra (Derechos Scrip)",
                    ],
                ),
                CV.TITULOS: st.column_config.NumberColumn("Títulos", min_value=0.0, step=1.0, format="%.4f"),
                CV.PRECIO: st.column_config.NumberColumn("Precio", min_value=0.0, step=0.0001, format="%.4f"),
                "Divisa": st.column_config.SelectboxColumn(
                    "Divisa",
                    options=["EUR", "USD", "GBP", "CHF", "CAD", "SEK", "NOK", "DKK"],
                ),
                "TipoCambio": st.column_config.NumberColumn("Tipo Cambio", min_value=0.0, step=0.0001, format="%.4f"),
                CV.IMPORTE_OP: st.column_config.NumberColumn("Importe Op. (€)", step=0.01, format="%.2f"),
                CV.COMISION: st.column_config.NumberColumn("Comisión (€)", step=0.01, format="%.2f"),
                CV.GASTOS: st.column_config.NumberColumn("Gastos (€)", step=0.01, format="%.2f"),
                CV.COMISION_CAMBIO: st.column_config.NumberColumn("Com. Cambio (€)", step=0.01, format="%.2f"),
                CV.TOTAL_COMISION: st.column_config.NumberColumn("Total Com. (€)", step=0.01, format="%.2f"),
                CV.IMPORTE_TOTAL: st.column_config.NumberColumn("Importe Total (€)", step=0.01, format="%.2f"),
            },
        )

        col_act1, col_act2, col_act3 = st.columns([2.2, 1.3, 1.2])
        with col_act1:
            recalcular_totales = st.checkbox(
                "Recalcular automáticamente `TotalComision` e `ImporteTotal` al editar/añadir",
                value=True,
                key="cv_crud_recalc_auto",
            )
        with col_act2:
            if not df_filtrado.empty:
                csv_cv = df_filtrado.drop(columns=["_eliminar"], errors="ignore").to_csv(index=False, sep=";").encode("utf-8-sig")
                st.download_button(
                    label="⬇️ Exportar CSV",
                    data=csv_cv,
                    file_name="Movimientos_Compra_Venta.csv",
                    mime="text/csv",
                    use_container_width=True,
                )
        with col_act3:
            st.caption(f"Total registros visibles: **{len(df_filtrado)}**")

        if st.button(
            "💾 Guardar cambios en `MovimientosCompraVenta`",
            type="primary",
            use_container_width=True,
            key="cv_crud_btn_guardar",
        ):
            cambios_estado = st.session_state.get(editor_key, {})
            filas_eliminadas_idx = set(cambios_estado.get("deleted_rows", []))
            filas_editadas_map = cambios_estado.get("edited_rows", {})
            filas_anadidas = cambios_estado.get("added_rows", [])

            eliminados = 0
            actualizados = 0
            insertados = 0

            try:
                # 1. Borrado de registros (checkbox o fila eliminada en data_editor)
                ids_a_borrar = set()
                if "_eliminar" in df_editado.columns:
                    marcadas = df_editado[df_editado["_eliminar"] == True]
                    for _, r in marcadas.iterrows():
                        if pd.notna(r.get(CV.ID)):
                            ids_a_borrar.add(int(r[CV.ID]))

                for idx_orig in filas_eliminadas_idx:
                    if idx_orig < len(df_filtrado) and pd.notna(df_filtrado.iloc[idx_orig].get(CV.ID)):
                        ids_a_borrar.add(int(df_filtrado.iloc[idx_orig][CV.ID]))

                for reg_id in ids_a_borrar:
                    supabase.table(Tablas.COMPRA_VENTA).delete().eq(CV.ID, reg_id).execute()
                    eliminados += 1

                # 2. Actualización de registros modificados
                for idx_str, diff in filas_editadas_map.items():
                    idx = int(idx_str)
                    if idx >= len(df_filtrado):
                        continue
                    reg_id = df_filtrado.iloc[idx].get(CV.ID)
                    if pd.isna(reg_id) or int(reg_id) in ids_a_borrar:
                        continue

                    payload = {
                        k: v
                        for k, v in diff.items()
                        if k not in ("_eliminar", CV.ID, "Empresa (Ref.)")
                    }
                    if not payload:
                        continue

                    if CV.ISIN in payload and payload[CV.ISIN]:
                        payload[CV.ISIN] = str(payload[CV.ISIN]).strip().upper()

                    if recalcular_totales:
                        fila_base = df_filtrado.iloc[idx].to_dict()
                        fila_base.update(payload)
                        imp_op = float(fila_base.get(CV.IMPORTE_OP) or 0.0)
                        com = float(fila_base.get(CV.COMISION) or 0.0)
                        gas = float(fila_base.get(CV.GASTOS) or 0.0)
                        cam = float(fila_base.get(CV.COMISION_CAMBIO) or 0.0)
                        tot_com = round(abs(com) + abs(gas) + abs(cam), 2)
                        tipo_op = str(fila_base.get(CV.TIPO_OPERACION) or "").lower()
                        imp_tot = (
                            round(abs(imp_op) - tot_com, 2)
                            if "venta" in tipo_op
                            else round(abs(imp_op) + tot_com, 2)
                        )
                        payload[CV.TOTAL_COMISION] = tot_com
                        payload[CV.IMPORTE_TOTAL] = imp_tot

                    supabase.table(Tablas.COMPRA_VENTA).update(payload).eq(CV.ID, int(reg_id)).execute()
                    actualizados += 1

                # 3. Inserción de nuevos registros añadidos con '+'
                for nueva in filas_anadidas:
                    payload = {
                        k: v
                        for k, v in nueva.items()
                        if k not in ("_eliminar", CV.ID, "Empresa (Ref.)") and v is not None
                    }
                    if not payload.get(CV.ISIN):
                        st.warning("⚠️ Se omitió una fila nueva porque no tenía `ISIN`.")
                        continue

                    payload[CV.ISIN] = str(payload[CV.ISIN]).strip().upper()
                    payload.setdefault(CV.TIPO_OPERACION, "Compra")
                    payload.setdefault(CV.FECHA_EJECUCION, datetime.now().strftime("%Y-%m-%d"))
                    payload.setdefault(CV.TITULOS, 0.0)
                    payload.setdefault(CV.PRECIO, 0.0)
                    payload.setdefault("Divisa", "EUR")
                    payload.setdefault("TipoCambio", 1.0)
                    payload.setdefault(CV.IMPORTE_OP, 0.0)
                    payload.setdefault(CV.COMISION, 0.0)
                    payload.setdefault(CV.GASTOS, 0.0)
                    payload.setdefault(CV.COMISION_CAMBIO, 0.0)

                    if recalcular_totales:
                        imp_op = float(payload.get(CV.IMPORTE_OP) or 0.0)
                        com = float(payload.get(CV.COMISION) or 0.0)
                        gas = float(payload.get(CV.GASTOS) or 0.0)
                        cam = float(payload.get(CV.COMISION_CAMBIO) or 0.0)
                        tot_com = round(abs(com) + abs(gas) + abs(cam), 2)
                        tipo_op = str(payload.get(CV.TIPO_OPERACION) or "").lower()
                        imp_tot = (
                            round(abs(imp_op) - tot_com, 2)
                            if "venta" in tipo_op
                            else round(abs(imp_op) + tot_com, 2)
                        )
                        payload[CV.TOTAL_COMISION] = tot_com
                        payload[CV.IMPORTE_TOTAL] = imp_tot
                    else:
                        payload.setdefault(CV.TOTAL_COMISION, 0.0)
                        payload.setdefault(CV.IMPORTE_TOTAL, 0.0)

                    supabase.table(Tablas.COMPRA_VENTA).insert(payload).execute()
                    insertados += 1

                if actualizados or insertados or eliminados:
                    st.success(
                        f"✅ Cambios guardados en `{Tablas.COMPRA_VENTA}`: "
                        f"**{actualizados}** actualizados, **{insertados}** añadidos, **{eliminados}** eliminados."
                    )
                    st.session_state["cv_editor_version"] += 1
                    time.sleep(1.2)
                    st.rerun()
                else:
                    st.info("ℹ️ No se detectaron cambios pendientes por guardar.")

            except Exception as e:
                st.error(f"❌ Error al guardar cambios en `{Tablas.COMPRA_VENTA}`: {e}")


### ==========================================
### 📊 EXTRACTOR DE DIVIDENDOS A EXCEL
### ==========================================
def mostrar_dividendos_excel():
    st.markdown("## Extractor de Dividendos a Excel")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Sube tus PDFs de dividendos de ING. Optimizado para detectar importes 'totales' y fechas de abono.</p>",
        unsafe_allow_html=True,
    )

    archivos_div = st.file_uploader(
        "Sube tus PDFs de dividendos de ING aquí",
        type=["pdf"],
        accept_multiple_files=True,
        key="uploader_dividendos_excel",
    )

    if not archivos_div:
        return

    # Catálogo de empresas para cruzar tanto por ISIN como por NombreING (cuando el PDF no trae ISIN)
    mapa_empresas_isin = {}
    mapa_empresas_nombre = {}
    try:
        supabase = get_supabase()
        res_emp = supabase.table(Tablas.EMPRESAS).select(cols(E.ISIN, E.NOMBRE_ING, E.PAIS)).execute()
        for r in res_emp.data or []:
            isn = str(r.get(E.ISIN) or "").strip().upper()
            nom = str(r.get(E.NOMBRE_ING) or "").strip()
            pais = str(r.get(E.PAIS) or "").strip()
            if isn:
                mapa_empresas_isin[isn] = {"empresa": nom, "pais": pais, "isin": isn}
            if nom:
                clave_nom = re.sub(r"\s+", " ", nom.upper())
                mapa_empresas_nombre[clave_nom] = {"empresa": nom, "pais": pais, "isin": isn}
                # También indexamos sin paréntesis finales, ej. "LINEA DIRECT(LDA)" -> "LINEA DIRECT"
                clave_sin_par = re.sub(r"\s*\([^)]*\)\s*", "", clave_nom).strip()
                if clave_sin_par:
                    mapa_empresas_nombre.setdefault(clave_sin_par, {"empresa": nom, "pais": pais, "isin": isn})
    except Exception:
        pass

    def _buscar_empresa_catalogo(isin_val: str, valor_pdf: str) -> dict:
        if isin_val and isin_val in mapa_empresas_isin:
            return mapa_empresas_isin[isin_val]
        if valor_pdf:
            v_norm = re.sub(r"\s+", " ", valor_pdf.upper()).strip()
            if v_norm in mapa_empresas_nombre:
                return mapa_empresas_nombre[v_norm]
            v_sin_par = re.sub(r"\s*\([^)]*\)\s*", "", v_norm).strip()
            if v_sin_par in mapa_empresas_nombre:
                return mapa_empresas_nombre[v_sin_par]
            for k, info in mapa_empresas_nombre.items():
                if v_sin_par and (v_sin_par in k or k in v_sin_par):
                    return info
        return {}

    def _extraer_importe_etiqueta(etiquetas: list[str], texto: str) -> float:
        for etq in etiquetas:
            # 1) Etiqueta seguida del importe (ej. "Retención: | 7,73 €" o "Importe total bruto: 40,70 €")
            patron_despues = etq + r"\s*:?\s*[\|\s€$]*(-?\d{1,3}(?:\.\d{3})*,\d{2,4})\s*€?"
            m = re.search(patron_despues, texto, re.IGNORECASE)
            if m:
                return round(float(euro_a_numero(m.group(1))), 2)
            # 2) Importe delante de la etiqueta en la misma línea (ej. "2,69 € | Retención:")
            patron_antes = r"(-?\d{1,3}(?:\.\d{3})*,\d{2,4})\s*€?[\|\s]+" + etq + r"\s*:?"
            m_ant = re.search(patron_antes, texto, re.IGNORECASE)
            if m_ant:
                return round(float(euro_a_numero(m_ant.group(1))), 2)
        return 0.0

    filas_extraidas = []
    errores_lectura = []

    with st.spinner("Extrayendo datos de los justificantes de dividendos..."):
        for archivo in archivos_div:
            try:
                with pdfplumber.open(archivo) as pdf:
                    texto_layout = "\n".join(p.extract_text(layout=True) or "" for p in pdf.pages)
                    texto_plano = "\n".join(p.extract_text() or "" for p in pdf.pages)
                    texto_comb = f"{texto_layout}\n{texto_plano}"

                # 1. Fecha valor / abono (evitando coger la fecha de emisión de cabecera si existe Fecha valor)
                fecha_raw = ""
                m_fecha_valor = re.search(
                    r"Fecha\s+valor[^\n]*\n[^\d\n]{0,40}(\d{2}/\d{2}/\d{4})",
                    texto_layout,
                    re.IGNORECASE,
                )
                if not m_fecha_valor:
                    m_fecha_valor = re.search(
                        r"Fecha\s+(?:valor|de\s+abono|abono|pago)\s*:?\s*(\d{2}/\d{2}/\d{4})",
                        texto_comb,
                        re.IGNORECASE,
                    )

                if m_fecha_valor:
                    fecha_raw = m_fecha_valor.group(1)
                else:
                    fechas_all = re.findall(r"\b(\d{2}/\d{2}/\d{4})\b", texto_comb)
                    # En PDFs de ING con 2 fechas, la primera suele ser emisión y la segunda Fecha valor
                    fecha_raw = fechas_all[1] if len(fechas_all) >= 2 else (fechas_all[0] if fechas_all else "")

                fecha_str = ""
                ejercicio_fiscal = datetime.now().year
                if fecha_raw:
                    try:
                        dt_f = datetime.strptime(fecha_raw, "%d/%m/%Y")
                        fecha_str = dt_f.strftime("%Y-%m-%d")
                        ejercicio_fiscal = dt_f.year
                    except Exception:
                        fecha_str = fecha_raw

                # 2. Extracción del campo "Valor:" (ej. "Valor: LINEA DIRECT(LDA)") e ISIN
                valor_pdf = ""
                m_valor = re.search(
                    r"\bValor\s*:\s*(.+?)(?=\s+(?:Importe\s+por\s+t[ií]tulo|Mercado|N[uú]mero\s+de\s+t[ií]tulos|ISIN)\b|\n|$)",
                    texto_layout,
                    re.IGNORECASE,
                )
                if m_valor:
                    valor_pdf = re.sub(r"\s+", " ", m_valor.group(1)).strip()

                isins = re.findall(r"\b[A-Z]{2}[A-Z0-9]{10}\b", texto_comb)
                isin_det = next((i for i in isins if "XXX" not in i), "")

                info_emp = _buscar_empresa_catalogo(isin_det, valor_pdf)
                if not isin_det and info_emp.get("isin"):
                    isin_det = info_emp["isin"]

                empresa_det = (
                    info_emp.get("empresa")
                    or valor_pdf
                    or isin_det
                    or "DESCONOCIDA"
                )
                pais_det = info_emp.get("pais") or (
                    "España" if isin_det.startswith("ES") else ("Extranjero" if isin_det else "España")
                )

                # 3. Concepto
                concepto_det = "DIVIDENDO"
                if re.search(r"prima\s+de\s+emisi[oó]n", texto_comb, re.IGNORECASE):
                    concepto_det = "PRIMA EMISIÓN"
                elif re.search(r"devoluci[oó]n\s+de\s+aportaciones", texto_comb, re.IGNORECASE):
                    concepto_det = "DEVOLUCIÓN APORTACIONES"
                elif re.search(r"abono\s+de\s+dividendos?", texto_comb, re.IGNORECASE):
                    concepto_det = "DIVIDENDO"

                # 4. Importes (adaptado a "Importe total bruto:", "Retención en origen", "Retención:", "Importe total neto:")
                bruto_eur = _extraer_importe_etiqueta(
                    [
                        r"Importe\s+total\s+bruto",
                        r"Importe\s+bruto\s+total",
                        r"Total\s+bruto",
                        r"Importe\s+bruto",
                    ],
                    texto_layout,
                )
                ret_origen = _extraer_importe_etiqueta(
                    [
                        r"Retenci[oó]n\s+(?:en\s+)?origen",
                        r"Impuesto\s+extranjero",
                    ],
                    texto_layout,
                )
                ret_destino = _extraer_importe_etiqueta(
                    [
                        r"Retenci[oó]n\s+(?:en\s+)?destino",
                        r"Retenci[oó]n\s+fiscal",
                        r"Retenci[oó]n\s+IRPF",
                        r"(?<!en\s)(?<!en\s\s)Retenci[oó]n\s*:",
                        r"(?<!en\s)Retenci[oó]n(?!\s+en\s+origen)",
                    ],
                    texto_comb,
                )
                neto_eur = _extraer_importe_etiqueta(
                    [
                        r"Importe\s+total\s+neto",
                        r"Importe\s+neto\s+total",
                        r"Total\s+a\s+abonar",
                        r"Importe\s+abonado",
                        r"Importe\s+neto",
                    ],
                    texto_layout,
                )

                if neto_eur == 0.0 and bruto_eur > 0:
                    neto_eur = round(bruto_eur - abs(ret_origen) - abs(ret_destino), 2)
                elif ret_destino == 0.0 and bruto_eur > 0 and neto_eur > 0:
                    # Respaldo matemático: si hay diferencia entre bruto y neto tras descontar retención origen, es retención destino (19% IRPF en España)
                    dif_ret = round(bruto_eur - neto_eur - abs(ret_origen), 2)
                    if dif_ret > 0:
                        ret_destino = dif_ret

                filas_extraidas.append(
                    {
                        "Guardar": True,
                        "Archivo": archivo.name,
                        "fecha": fecha_str,
                        "empresa": empresa_det.upper(),
                        "concepto": concepto_det,
                        "pais": pais_det,
                        "isin": isin_det,
                        "bruto_ing": round(abs(bruto_eur), 2),
                        "ret_origen_ing": round(abs(ret_origen), 2),
                        "ret_destino_ing": round(abs(ret_destino), 2),
                        "neto_ing": round(abs(neto_eur), 2),
                        "ejercicio_fiscal": int(ejercicio_fiscal),
                    }
                )
            except Exception as e:
                errores_lectura.append(f"{archivo.name}: {e}")

    if errores_lectura:
        for err in errores_lectura:
            st.warning(f"⚠️ No se pudo procesar `{err}`")

    if not filas_extraidas:
        return

    df_div_res = pd.DataFrame(filas_extraidas)

    # KPIs rápidos del lote subido
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("PDFs Procesados", len(df_div_res))
    k2.metric("Total Bruto (€)", formatear_moneda(df_div_res["bruto_ing"].sum()))
    k3.metric("Total Retenciones (€)", formatear_moneda((df_div_res["ret_origen_ing"] + df_div_res["ret_destino_ing"]).sum()))
    k4.metric("Total Neto Abonado (€)", formatear_moneda(df_div_res["neto_ing"].sum()))

    st.markdown("##### 👀 Revisa y edita los dividendos extraídos antes de exportar o guardar:")
    df_div_editado = st.data_editor(
        df_div_res,
        use_container_width=True,
        hide_index=True,
        key="editor_dividendos_pdf",
        column_config={
            "Guardar": st.column_config.CheckboxColumn("Guardar", default=True),
            "Archivo": st.column_config.TextColumn("Archivo PDF", disabled=True),
            "fecha": st.column_config.TextColumn("Fecha Abono"),
            "empresa": st.column_config.TextColumn("Empresa"),
            "concepto": st.column_config.TextColumn("Concepto"),
            "pais": st.column_config.TextColumn("País"),
            "isin": st.column_config.TextColumn("ISIN"),
            "bruto_ing": st.column_config.NumberColumn("Bruto (€)", format="%.2f €"),
            "ret_origen_ing": st.column_config.NumberColumn("Ret. Origen (€)", format="%.2f €"),
            "ret_destino_ing": st.column_config.NumberColumn("Ret. Destino (€)", format="%.2f €"),
            "neto_ing": st.column_config.NumberColumn("Neto (€)", format="%.2f €"),
            "ejercicio_fiscal": st.column_config.NumberColumn("Año Fiscal", format="%d"),
        },
    )

    col_exp1, col_exp2, col_exp3 = st.columns(3)

    # 1. Descarga a Excel (.xlsx)
    with col_exp1:
        excel_buffer = io.BytesIO()
        cols_export = [c for c in df_div_editado.columns if c not in ("Guardar", "Archivo")]
        with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
            df_div_editado[cols_export].to_excel(writer, index=False, sheet_name="Dividendos_ING")
        excel_buffer.seek(0)
        st.download_button(
            label="📊 Descargar Excel (.xlsx)",
            data=excel_buffer.getvalue(),
            file_name=f"Dividendos_ING_{datetime.now().strftime('%Y%m%d')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )

    # 2. Descarga a CSV
    with col_exp2:
        csv_bytes = df_div_editado[cols_export].to_csv(index=False, sep=";").encode("utf-8-sig")
        st.download_button(
            label="📄 Descargar CSV",
            data=csv_bytes,
            file_name=f"Dividendos_ING_{datetime.now().strftime('%Y%m%d')}.csv",
            mime="text/csv",
            use_container_width=True,
        )

    # 3. Guardar seleccionados en Supabase (MovimientosDividendos)
    with col_exp3:
        seleccionados = df_div_editado[df_div_editado["Guardar"] == True]
        if st.button(
            f"☁️ Guardar {len(seleccionados)} en BD",
            type="primary",
            use_container_width=True,
            disabled=seleccionados.empty,
            key="btn_guardar_divs_supabase",
        ):
            try:
                supabase = get_supabase()
                res_ex = (
                    supabase.table(Tablas.DIVIDENDOS)
                    .select("fecha, isin, bruto_ing, neto_ing")
                    .execute()
                )
                firmas_existentes = {
                    f"{r.get('fecha')}_{str(r.get('isin') or '').upper()}_{round(float(r.get('bruto_ing') or 0), 2)}_{round(float(r.get('neto_ing') or 0), 2)}"
                    for r in (res_ex.data or [])
                }

                nuevos_registros = []
                duplicados = 0
                for _, row in seleccionados.iterrows():
                    f_val = str(row["fecha"]).strip()
                    isin_val = str(row["isin"]).strip().upper()
                    bruto_val = round(float(row["bruto_ing"] or 0), 2)
                    neto_val = round(float(row["neto_ing"] or 0), 2)
                    firma = f"{f_val}_{isin_val}_{bruto_val}_{neto_val}"

                    if firma in firmas_existentes:
                        duplicados += 1
                        continue

                    nuevos_registros.append(
                        {
                            "fecha": f_val,
                            "empresa": str(row["empresa"]).strip().upper(),
                            "concepto": str(row["concepto"]).strip().upper(),
                            "pais": str(row["pais"]).strip(),
                            "isin": isin_val,
                            "bruto_ing": bruto_val,
                            "ret_origen_ing": round(float(row["ret_origen_ing"] or 0), 2),
                            "ret_destino_ing": round(float(row["ret_destino_ing"] or 0), 2),
                            "neto_ing": neto_val,
                            "ejercicio_fiscal": int(row["ejercicio_fiscal"]),
                        }
                    )
                    firmas_existentes.add(firma)

                if nuevos_registros:
                    supabase.table(Tablas.DIVIDENDOS).insert(nuevos_registros).execute()
                    st.success(
                        f"✅ Guardados **{len(nuevos_registros)}** dividendos en `{Tablas.DIVIDENDOS}` "
                        f"(omitidos {duplicados} duplicados)."
                    )
                else:
                    st.info(f"ℹ️ Todos los registros seleccionados ({duplicados}) ya existían en `{Tablas.DIVIDENDOS}`.")
            except Exception as e:
                st.error(f"❌ Error al guardar en `{Tablas.DIVIDENDOS}`: {e}")


### ==========================================
### 🛒 EXTRACTOR DE COMPRAS Y VENTAS (CON INTEGRACIÓN DE DERECHOS)
### ==========================================
def mostrar_compras_ventas():
    st.markdown("## Extractor de Compras y Ventas")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Sube tus justificantes de operaciones de bolsa (ING). Los derechos (.D / ES06) se detectan y resuelven automáticamente al ISIN de la empresa matriz.</p>",
        unsafe_allow_html=True,
    )

    archivos_cv = st.file_uploader(
        "Sube tus PDFs de Compra o Venta aquí",
        type=["pdf"],
        accept_multiple_files=True,
        key="cv_uploader_principal",
    )

    if archivos_cv:
        # Cargamos catálogo de empresas para resolver derechos y mostrar nombre de referencia
        mapa_emp_isin = {}
        try:
            supabase = get_supabase()
            res_emp = supabase.table(Tablas.EMPRESAS).select(cols(E.ISIN, E.NOMBRE_ING)).execute()
            for r in res_emp.data or []:
                isn = str(r.get(E.ISIN) or "").strip().upper()
                nom = str(r.get(E.NOMBRE_ING) or "").strip()
                if isn:
                    mapa_emp_isin[isn] = nom
        except Exception:
            pass

        def _extraer_campo_num(etiquetas: list[str], txt: str) -> float:
            for etq in etiquetas:
                m = re.search(etq + r"\s*:?\s*[^\d\-\n]{0,18}(-?\d{1,3}(?:\.\d{3})*,\d{2,4})", txt, re.IGNORECASE)
                if m:
                    return round(abs(float(euro_a_numero(m.group(1)))), 2)
                m_ant = re.search(r"(-?\d{1,3}(?:\.\d{3})*,\d{2,4})\s*€?\s+" + etq + r"\s*:?", txt, re.IGNORECASE)
                if m_ant:
                    return round(abs(float(euro_a_numero(m_ant.group(1)))), 2)
            return 0.0

        def _parsear_cv_ing_clasico(texto_layout: str, texto_limpio: str, isin_raw: str) -> dict:
            """
            Parser exclusivo para plantillas clásicas de ING anteriores a julio 2023
            (ej. 'TOP BROL 04/21', 'TOP BREXT OL 11/22').
            """
            tipo_op = "Compra"
            precio_ud = 0.0
            efectivo = 0.0
            comision = 0.0
            gastos = 0.0
            com_cambio = 0.0
            importe_total_num = 0.0
            titulos_num = 0.0
            tipo_cambio = 1.0
            divisa_op = "EUR"

            m_div_ext = re.search(
                r"\b\d{1,3}(?:\.\d{3})*,\d{2,4}\s*(USD|GBP|CHF|CAD|SEK|NOK|DKK|JPY)\b",
                texto_limpio,
            )
            es_divisa_ext = bool(m_div_ext or re.search(r"TOP\s+BREXT|Cambio\s+[A-Z]{3}\s*/\s*EUR", texto_limpio, re.IGNORECASE))
            if m_div_ext:
                divisa_op = m_div_ext.group(1).upper()

            # Anclar siempre tras el ISIN para no capturar 'compra / venta' de la cabecera de columna
            texto_desde_isin = texto_limpio
            texto_antes_isin = ""
            if isin_raw and isin_raw in texto_limpio:
                idx_i = texto_limpio.index(isin_raw)
                texto_antes_isin = texto_limpio[max(0, idx_i - 120) : idx_i]
                texto_desde_isin = texto_limpio[idx_i:]

            zona_numeros = ""
            importes = []
            match_tipo = re.search(r"\b(Compra|Venta)\b\s+(?=\d)", texto_desde_isin, re.IGNORECASE)
            if match_tipo:
                tipo_op = match_tipo.group(1).capitalize()
                idx = match_tipo.end()
                zona_cruda = texto_desde_isin[idx : idx + 320]
                zona_numeros = re.split(
                    r"(?:ES\d{2}\s*\d{4}|Detalle\s+de\s+la\s+orden|Cuenta\s+de\s+(?:cargo|abono)|Titular|Operaciones\s+Cuenta)",
                    zona_cruda,
                    flags=re.IGNORECASE,
                )[0].strip()

                # En 04/21 y 11/22 siempre hay 6 importes: Precio, Efectivo, Comisión, Gastos bolsa/Impuestos, Coste total*, Importe total
                importes = re.findall(r"\d{1,3}(?:\.\d{3})*,\d{2,4}", zona_numeros)[:6]
                if len(importes) >= 6:
                    precio_ud = round(float(euro_a_numero(importes[0])), 4)
                    efectivo = round(float(euro_a_numero(importes[1])), 2)
                    comision = round(float(euro_a_numero(importes[2])), 2)
                    gastos = round(float(euro_a_numero(importes[3])), 2)
                    importe_total_num = round(float(euro_a_numero(importes[-1])), 2)
                elif len(importes) >= 2:
                    precio_ud = round(float(euro_a_numero(importes[0])), 4)
                    efectivo = round(float(euro_a_numero(importes[1])), 2)
                    importe_total_num = round(float(euro_a_numero(importes[-1])), 2)

            if es_divisa_ext:
                # En TOP BREXT OL 11/22, el cambio aparece sin 'EUR' detrás (ej. "0,922") y a veces como "Cambio / EUR"
                m_tc = re.search(
                    r"(?:Cambio(?:\s+[A-Z]{3})?\s*/\s*EUR|Fecha\s+precio[\s\S]{0,60}?\d{2}:\d{2})[\s\S]{0,120}?\b(0,\d{2,6}|1,\d{2,6})\b",
                    texto_layout,
                    re.IGNORECASE,
                )
                if not m_tc:
                    m_tc = re.search(r"\b(0,\d{3,6}|1,\d{3,6})\b", texto_layout)
                if m_tc:
                    tipo_cambio = round(float(euro_a_numero(m_tc.group(1))), 6)

            # Títulos: sumamos tramos en Detalle de la orden si hay varios, o leemos Nº de títulos / antes del ISIN
            tramos_det = re.findall(
                r"\b(\d+(?:\.\d{3})*)\s+(?:Limitada|A\s+mercado|Mercado|Por\s+lo\s+mejor)\b",
                texto_layout,
                re.IGNORECASE,
            )
            if tramos_det:
                titulos_num = float(sum(int(t.replace(".", "")) for t in tramos_det))
            else:
                m_ntit = re.search(r"N[ºo°]\s+de\s+t[ií]tulos[\s\S]{0,100}?\b(\d+(?:\.\d{3})*)\b", texto_layout, re.IGNORECASE)
                if m_ntit:
                    titulos_num = float(int(m_ntit.group(1).replace(".", "")))
                elif texto_antes_isin:
                    nums_pre = re.findall(r"\b(\d+(?:\.\d{3})*)\b", texto_antes_isin)
                    cands = [int(n.replace(".", "")) for n in nums_pre if len(n.replace(".", "")) <= 6]
                    if cands:
                        titulos_num = float(cands[-1])
                elif precio_ud > 0 and efectivo > 0:
                    base_eur = (efectivo / tipo_cambio) if (es_divisa_ext and tipo_cambio > 0) else efectivo
                    titulos_num = float(int(round(base_eur / precio_ud)))

            return {
                "tipo_op": tipo_op,
                "precio_ud": precio_ud,
                "efectivo": efectivo,
                "comision": comision,
                "gastos": gastos,
                "com_cambio": com_cambio,
                "importe_total_num": importe_total_num,
                "titulos_num": titulos_num,
                "tipo_cambio": tipo_cambio,
                "divisa_op": divisa_op,
                "zona_numeros": zona_numeros,
                "importes": importes,
            }

        def _parsear_cv_ing_moderno(texto_layout: str, texto_limpio: str) -> dict:
            """
            Parser exclusivo para plantillas modernas de ING (julio 2023 en adelante:
            'TOP BROL 07/23', 'TOP BREXT OL 07/23'). Intacto.
            """
            tipo_op = "Compra"
            precio_ud = 0.0
            efectivo = 0.0
            comision = 0.0
            gastos = 0.0
            com_cambio = 0.0
            importe_total_num = 0.0
            titulos_num = 0.0
            tipo_cambio = 1.0
            divisa_op = "EUR"

            m_div_ext = re.search(
                r"\b\d{1,3}(?:\.\d{3})*,\d{2,4}\s*(USD|GBP|CHF|CAD|SEK|NOK|DKK|JPY)\b",
                texto_limpio,
            )
            es_divisa_extranjera = bool(
                m_div_ext or re.search(r"Comisi[oó]n\s+cambio\s+de\s+divisa|TOP\s+BREXT", texto_limpio, re.IGNORECASE)
            )
            if m_div_ext:
                divisa_op = m_div_ext.group(1).upper()

            zona_numeros = ""
            importes = []

            match_tipo = re.search(r"\b(Compra|Venta)\b\s+(?=\d)", texto_limpio, re.IGNORECASE)
            if match_tipo:
                tipo_op = match_tipo.group(1).capitalize()
                idx = match_tipo.end()
                zona_cruda = texto_limpio[idx : idx + 380]
                zona_numeros = re.split(
                    r"(?:ES\d{2}\s*\d{4}|Detalle\s+de\s+la\s+orden|Cuenta\s+de\s+(?:cargo|abono)|Limitada)",
                    zona_cruda,
                    flags=re.IGNORECASE,
                )[0]

                if es_divisa_extranjera:
                    importes = re.findall(r"\d{1,3}(?:\.\d{3})*,\d{2,4}", zona_numeros)[:7]
                    if len(importes) >= 7:
                        nums = [float(euro_a_numero(x)) for x in importes]
                        precio_ud = round(nums[0], 4)
                        efectivo = round(nums[1], 2)
                        importe_total_num = round(nums[-1], 2)

                        m_tc = re.search(
                            r"Cambio\s+[A-Z]{3}\s*/\s*EUR[\s\S]{0,120}?\b(\d+,\d{2,6})\s*EUR",
                            texto_layout,
                            re.IGNORECASE,
                        )
                        if m_tc:
                            tipo_cambio = round(float(euro_a_numero(m_tc.group(1))), 6)
                        else:
                            m_tc2 = re.search(r"\b(0,\d{3,6}|1,\d{3,6})\s*EUR\b", texto_limpio)
                            if m_tc2:
                                tipo_cambio = round(float(euro_a_numero(m_tc2.group(1))), 6)

                        m_imp_con_cambio = re.search(
                            r"Cambio\s+[A-Z]{3}\s*/\s*EUR[\s\S]{0,140}?\b\d+,\d{2,6}\s*EUR\s+(\d{1,3}(?:\.\d{3})*,\d{2})\s*EUR",
                            texto_layout,
                            re.IGNORECASE,
                        )
                        imp_con_cambio = (
                            round(float(euro_a_numero(m_imp_con_cambio.group(1))), 2)
                            if m_imp_con_cambio
                            else 0.0
                        )

                        centrales = nums[2:6]
                        if imp_con_cambio > 0 and efectivo > 0:
                            est_cambio = round(abs(imp_con_cambio - efectivo), 2)
                            idx_cam = min(range(len(centrales)), key=lambda i: abs(centrales[i] - est_cambio))
                            if abs(centrales[idx_cam] - est_cambio) <= 0.15:
                                com_cambio = round(centrales[idx_cam], 2)
                                resto = [centrales[i] for i in range(len(centrales)) if i != idx_cam]
                                comision = round(resto[0], 2) if resto else 0.0
                                gastos = round(sum(resto[1:]), 2) if len(resto) > 1 else 0.0
                            else:
                                comision = round(centrales[0], 2)
                                gastos = round(centrales[1] + centrales[2], 2)
                                com_cambio = round(centrales[3], 2)
                        else:
                            comision = round(centrales[0], 2)
                            gastos = round(centrales[1] + centrales[2], 2)
                            com_cambio = round(centrales[3], 2)

                    tramos_det = re.findall(
                        r"\b(\d+(?:\.\d{3})*)\s+(?:Limitada|Mercado|Por\s+lo\s+mejor)\b",
                        texto_layout,
                        re.IGNORECASE,
                    )
                    if tramos_det:
                        titulos_num = float(sum(int(t.replace(".", "")) for t in tramos_det))
                    else:
                        m_tit_ext = re.search(
                            r"\b(\d+(?:\.\d{3})*)\s*\|?\s*[A-Z]{2}[A-Z0-9]{10}\b",
                            texto_layout,
                        )
                        if m_tit_ext:
                            titulos_num = float(int(m_tit_ext.group(1).replace(".", "")))
                        elif precio_ud > 0 and efectivo > 0 and tipo_cambio > 0:
                            titulos_num = float(int(round((efectivo / tipo_cambio) / precio_ud)))
                else:
                    importes = re.findall(r"\d{1,3}(?:\.\d{3})*,\d{2,4}", zona_numeros)[:6]
                    if len(importes) >= 6:
                        precio_ud = round(float(euro_a_numero(importes[0])), 4)
                        efectivo = round(float(euro_a_numero(importes[1])), 2)
                        comision = round(float(euro_a_numero(importes[2])), 2)
                        gastos = round(
                            float(euro_a_numero(importes[3])) + float(euro_a_numero(importes[4])),
                            2,
                        )
                        importe_total_num = round(float(euro_a_numero(importes[-1])), 2)
                    elif len(importes) >= 5:
                        precio_ud = round(float(euro_a_numero(importes[0])), 4)
                        efectivo = round(float(euro_a_numero(importes[1])), 2)
                        comision = round(float(euro_a_numero(importes[2])), 2)
                        gastos = round(float(euro_a_numero(importes[3])), 2)
                        importe_total_num = round(float(euro_a_numero(importes[-1])), 2)
                    elif len(importes) >= 2:
                        precio_ud = round(float(euro_a_numero(importes[0])), 4)
                        efectivo = round(float(euro_a_numero(importes[1])), 2)
                        importe_total_num = round(float(euro_a_numero(importes[-1])), 2)

                    if precio_ud > 0 and efectivo > 0:
                        titulos_num = float(int(round(efectivo / precio_ud)))

            return {
                "tipo_op": tipo_op,
                "precio_ud": precio_ud,
                "efectivo": efectivo,
                "comision": comision,
                "gastos": gastos,
                "com_cambio": com_cambio,
                "importe_total_num": importe_total_num,
                "titulos_num": titulos_num,
                "tipo_cambio": tipo_cambio,
                "divisa_op": divisa_op,
                "zona_numeros": zona_numeros,
                "importes": importes,
            }

        operaciones = []
        debug_cv = []
        for archivo in archivos_cv:
            try:
                with pdfplumber.open(archivo) as pdf:
                    texto_layout = "\n".join(p.extract_text(layout=True) or "" for p in pdf.pages)
                    texto_plano = "\n".join(p.extract_text() or "" for p in pdf.pages)
                    texto_comb = f"{texto_layout}\n{texto_plano}"
                    texto_limpio = re.sub(r"\s+", " ", texto_comb).strip()

                isins = re.findall(r"\b[A-Z]{2}[A-Z0-9]{10}\b", texto_limpio)
                isin_raw = next((i for i in isins if "XXX" not in i), "")

                # Fecha de ejecución (en "Detalle de la orden", "Fecha ejecución y hora" viene seguida de DD/MM/YYYY HH:MM)
                m_f_ej = re.search(
                    r"Detalle\s+de\s+la\s+orden[\s\S]{0,250}?\b(\d{2}/\d{2}/\d{4})\s+\d{2}:\d{2}",
                    texto_layout,
                    re.IGNORECASE,
                )
                if not m_f_ej:
                    m_f_ej = re.search(
                        r"Fecha\s+(?:de\s+)?ejecuci[oó]n(?:\s+y\s+hora)?\s*:?[\s\S]{0,120}?\b(\d{2}/\d{2}/\d{4})\b",
                        texto_layout,
                        re.IGNORECASE,
                    )
                if not m_f_ej:
                    m_f_ej = re.search(r"\b(\d{2}/\d{2}/\d{4})\s+\d{2}:\d{2}\b", texto_limpio)

                if m_f_ej:
                    fecha_raw = m_f_ej.group(1)
                else:
                    fechas = re.findall(r"\b(\d{2}/\d{2}/\d{4})\b", texto_limpio)
                    fecha_raw = fechas[1] if len(fechas) >= 2 else (fechas[0] if fechas else "")

                fecha_sql = ""
                if fecha_raw:
                    try:
                        fecha_sql = datetime.strptime(fecha_raw, "%d/%m/%Y").strftime("%Y-%m-%d")
                    except Exception:
                        fecha_sql = fecha_raw

                # Selector de plantilla: Clásica (anterior a julio 2023, código 04/21 o 11/22, o columna "Efectivo" sin "Importe operación")
                es_fecha_pre_jul23 = bool(re.match(r"^\d{4}-\d{2}-\d{2}$", fecha_sql) and fecha_sql < "2023-07-01")
                es_plantilla_clasica = bool(
                    es_fecha_pre_jul23
                    or re.search(r"\b(?:04/21|11/22)\b|Coste\s+total\*", texto_limpio, re.IGNORECASE)
                    or (
                        re.search(r"\bEfectivo\b", texto_limpio, re.IGNORECASE)
                        and not re.search(r"Importe\s+operaci[oó]n", texto_limpio, re.IGNORECASE)
                    )
                )
                plantilla_detectada = "Clásica (pre-07/23)" if es_plantilla_clasica else "Moderna (07/23+)"

                parsed = (
                    _parsear_cv_ing_clasico(texto_layout, texto_limpio, isin_raw)
                    if es_plantilla_clasica
                    else _parsear_cv_ing_moderno(texto_layout, texto_limpio)
                )

                tipo_op = parsed["tipo_op"]
                precio_ud = parsed["precio_ud"]
                efectivo = parsed["efectivo"]
                comision = parsed["comision"]
                gastos = parsed["gastos"]
                com_cambio = parsed["com_cambio"]
                importe_total_num = parsed["importe_total_num"]
                titulos_num = parsed["titulos_num"]
                tipo_cambio = parsed["tipo_cambio"]
                divisa_op = parsed["divisa_op"]
                zona_numeros = parsed["zona_numeros"]
                importes = parsed["importes"]
                total_comision = 0.0

                # Respaldo por etiquetas si algún campo quedó a 0 y aparece explícito
                if comision == 0.0:
                    comision = _extraer_campo_num([r"Comisi[oó]n\s+de\s+ING", r"Comisi[oó]n\s+ING", r"Comisi[oó]n\s+bolsa", r"(?<!Total\s)Comisi[oó]n"], texto_layout)
                if gastos == 0.0:
                    gastos = _extraer_campo_num([r"Gastos\s+de\s+bolsa", r"C[aá]nones", r"Gastos"], texto_layout)
                if com_cambio == 0.0:
                    com_cambio = _extraer_campo_num([r"Comisi[oó]n\s+cambio\s+divisa", r"Cambio\s+divisa"], texto_layout)
                total_comision = _extraer_campo_num([r"Total\s+comisi[oó]n\s+y\s+gastos", r"Total\s+comisi[oó]n"], texto_layout)

                if total_comision == 0.0:
                    if comision > 0 or gastos > 0 or com_cambio > 0:
                        total_comision = round(comision + gastos + com_cambio, 2)
                    elif importe_total_num > 0 and efectivo > 0:
                        total_comision = round(abs(importe_total_num - efectivo), 2)
                        if comision == 0.0:
                            comision = total_comision

                if importe_total_num == 0.0 and efectivo > 0:
                    importe_total_num = (
                        round(efectivo - total_comision, 2)
                        if tipo_op == "Venta"
                        else round(efectivo + total_comision, 2)
                    )

                # Resolución automática de derechos (.D / ES06) a matriz
                es_derecho = False

                prefijo_d = next((k for k in MAP_DERECHOS_MATRIZ if k in texto_limpio.upper()), None)
                if prefijo_d:
                    empresa_nom, isin_final = MAP_DERECHOS_MATRIZ[prefijo_d]
                    es_derecho = True
                elif isin_raw.startswith("ES06"):
                    es_derecho = True
                    isin_match = next(
                        (
                            k
                            for k in mapa_emp_isin
                            if k.startswith("ES01") and len(k) >= 9 and len(isin_raw) >= 9 and k[4:9] == isin_raw[4:9]
                        ),
                        isin_raw,
                    )
                    isin_final = isin_match
                    empresa_nom = mapa_emp_isin.get(isin_final, isin_final)
                else:
                    isin_final = isin_raw
                    empresa_nom = mapa_emp_isin.get(isin_final, isin_final or "Desconocida")

                tipo_op_db = (
                    "Compra (Derechos Scrip)"
                    if (es_derecho and tipo_op == "Compra")
                    else tipo_op
                )

                operaciones.append(
                    {
                        "Guardar": True,
                        "Archivo": archivo.name,
                        "Empresa": empresa_nom,
                        CV.FECHA_EJECUCION: fecha_sql,
                        CV.ISIN: isin_final,
                        CV.TIPO_OPERACION: tipo_op_db,
                        CV.TITULOS: titulos_num,
                        CV.PRECIO: precio_ud,
                        "Divisa": divisa_op,
                        "TipoCambio": tipo_cambio,
                        CV.IMPORTE_OP: efectivo,
                        CV.COMISION: comision,
                        CV.GASTOS: gastos,
                        CV.COMISION_CAMBIO: com_cambio,
                        CV.TOTAL_COMISION: total_comision,
                        CV.IMPORTE_TOTAL: importe_total_num,
                    }
                )
                debug_cv.append(
                    {
                        "Archivo": archivo.name,
                        "Plantilla": plantilla_detectada,
                        "Divisa": divisa_op,
                        "TipoCambio": tipo_cambio,
                        "ZonaNumeros": zona_numeros,
                        "Importes": importes,
                        "Titulos": titulos_num,
                        "FechaEjec": fecha_sql,
                    }
                )
            except Exception as e:
                st.error(f"Error procesando {archivo.name}: {e}")

        if operaciones:
            st.markdown("##### 👀 Revisa las operaciones extraídas antes de guardarlas en la base de datos:")
            df_ops_edit = st.data_editor(
                pd.DataFrame(operaciones),
                use_container_width=True,
                hide_index=True,
                key="editor_pdf_compras_ventas",
                column_config={
                    "Guardar": st.column_config.CheckboxColumn("Guardar", default=True),
                    "Archivo": st.column_config.TextColumn("Archivo PDF", disabled=True),
                    "Empresa": st.column_config.TextColumn("Empresa (Ref.)", disabled=True),
                    CV.FECHA_EJECUCION: st.column_config.TextColumn("Fecha (YYYY-MM-DD)"),
                    CV.ISIN: st.column_config.TextColumn("ISIN Matriz"),
                    CV.TIPO_OPERACION: st.column_config.SelectboxColumn(
                        "Tipo Operación",
                        options=[
                            "Compra",
                            "Venta",
                            "Suscripción Liberada (Scrip)",
                            "Compra (Derechos Scrip)",
                        ],
                    ),
                    CV.TITULOS: st.column_config.NumberColumn("Títulos", format="%.4f"),
                    CV.PRECIO: st.column_config.NumberColumn("Precio", format="%.4f"),
                    "Divisa": st.column_config.TextColumn("Divisa", disabled=True),
                    "TipoCambio": st.column_config.NumberColumn("Tipo Cambio", format="%.4f"),
                    CV.IMPORTE_OP: st.column_config.NumberColumn("Importe Op. (€)", format="%.2f"),
                    CV.COMISION: st.column_config.NumberColumn("Comisión (€)", format="%.2f"),
                    CV.GASTOS: st.column_config.NumberColumn("Gastos (€)", format="%.2f"),
                    CV.COMISION_CAMBIO: st.column_config.NumberColumn("Com. Cambio (€)", format="%.2f"),
                    CV.TOTAL_COMISION: st.column_config.NumberColumn("Total Com. (€)", format="%.2f"),
                    CV.IMPORTE_TOTAL: st.column_config.NumberColumn("Importe Total (€)", format="%.2f"),
                },
            )

            seleccionados_cv = df_ops_edit[df_ops_edit["Guardar"] == True]
            if st.button(
                f"☁️ Guardar {len(seleccionados_cv)} operación(es) en `{Tablas.COMPRA_VENTA}` (comprobando duplicados)",
                type="primary",
                use_container_width=True,
                disabled=seleccionados_cv.empty,
                key="btn_guardar_cv_supabase",
            ):
                with st.spinner(f"Comprobando duplicados y guardando en `{Tablas.COMPRA_VENTA}`..."):
                    try:
                        supabase = get_supabase()
                        res_ex = (
                            supabase.table(Tablas.COMPRA_VENTA)
                            .select(cols(CV.FECHA_EJECUCION, CV.ISIN, CV.TIPO_OPERACION, CV.TITULOS, CV.IMPORTE_TOTAL))
                            .execute()
                        )
                        firmas_existentes = set()
                        for r in res_ex.data or []:
                            f_ex = str(r.get(CV.FECHA_EJECUCION) or "").strip()
                            isn_ex = str(r.get(CV.ISIN) or "").strip().upper()
                            tipo_ex = str(r.get(CV.TIPO_OPERACION) or "").strip().lower()
                            tit_ex = round(float(r.get(CV.TITULOS) or 0.0), 4)
                            imp_ex = round(float(r.get(CV.IMPORTE_TOTAL) or 0.0), 2)
                            firmas_existentes.add(f"{f_ex}_{isn_ex}_{tipo_ex}_{tit_ex}_{imp_ex}")

                        nuevos_registros = []
                        duplicados = 0
                        for _, row in seleccionados_cv.iterrows():
                            f_val = str(row[CV.FECHA_EJECUCION]).strip()
                            isn_val = str(row[CV.ISIN]).strip().upper()
                            tipo_val = str(row[CV.TIPO_OPERACION]).strip()
                            tit_val = round(float(row[CV.TITULOS] or 0.0), 4)
                            imp_tot_val = round(float(row[CV.IMPORTE_TOTAL] or 0.0), 2)

                            firma = f"{f_val}_{isn_val}_{tipo_val.lower()}_{tit_val}_{imp_tot_val}"
                            if firma in firmas_existentes:
                                duplicados += 1
                                continue

                            nuevos_registros.append(
                                {
                                    CV.ISIN: isn_val,
                                    CV.TITULOS: tit_val,
                                    CV.TIPO_OPERACION: tipo_val,
                                    CV.PRECIO: round(float(row[CV.PRECIO] or 0.0), 4),
                                    "Divisa": str(row.get("Divisa") or "EUR").strip().upper(),
                                    "TipoCambio": round(float(row.get("TipoCambio") or 1.0), 6),
                                    CV.IMPORTE_OP: round(float(row[CV.IMPORTE_OP] or 0.0), 2),
                                    CV.COMISION: round(float(row[CV.COMISION] or 0.0), 2),
                                    CV.GASTOS: round(float(row[CV.GASTOS] or 0.0), 2),
                                    CV.TOTAL_COMISION: round(float(row[CV.TOTAL_COMISION] or 0.0), 2),
                                    CV.IMPORTE_TOTAL: imp_tot_val,
                                    CV.FECHA_EJECUCION: f_val,
                                    CV.COMISION_CAMBIO: round(float(row[CV.COMISION_CAMBIO] or 0.0), 2),
                                }
                            )
                            firmas_existentes.add(firma)

                        if nuevos_registros:
                            try:
                                supabase.table(Tablas.COMPRA_VENTA).insert(nuevos_registros).execute()
                            except Exception as ins_err:
                                # Respaldo si aún no se han creado las columnas Divisa / TipoCambio en Supabase
                                if "Divisa" in str(ins_err) or "TipoCambio" in str(ins_err):
                                    for reg_sin_div in nuevos_registros:
                                        reg_sin_div.pop("Divisa", None)
                                        reg_sin_div.pop("TipoCambio", None)
                                    supabase.table(Tablas.COMPRA_VENTA).insert(nuevos_registros).execute()
                                else:
                                    raise ins_err
                            st.success(
                                f"✅ Guardadas **{len(nuevos_registros)}** operación(es) en `{Tablas.COMPRA_VENTA}` "
                                f"(omitidos **{duplicados}** duplicados ya existentes)."
                            )
                            st.session_state["cv_editor_version"] = st.session_state.get("cv_editor_version", 0) + 1
                            time.sleep(1.2)
                            st.rerun()
                        else:
                            st.info(
                                f"ℹ️ No se ha insertado ningún registro: las **{duplicados}** operación(es) seleccionadas ya existían en `{Tablas.COMPRA_VENTA}`."
                            )
                    except Exception as e:
                        st.error(f"❌ Error al guardar en `{Tablas.COMPRA_VENTA}`: {e}")

        # Cálculo rápido opcional si se suben exactamente 1 compra y 1 venta
        compra = next((op for op in operaciones if str(op[CV.TIPO_OPERACION]).startswith("Compra")), None)
        venta = next((op for op in operaciones if op[CV.TIPO_OPERACION] == "Venta"), None)

        if compra and venta and len(archivos_cv) == 2:
            val_adquisicion = float(compra[CV.IMPORTE_TOTAL])
            val_transmision = float(venta[CV.IMPORTE_TOTAL])
            plusvalia = val_transmision - val_adquisicion

            st.markdown("---")
            st.subheader(f"📊 Resultado Fiscal: Acciones de {compra[CV.ISIN]}")

            col1, col2, col3 = st.columns(3)
            with col1:
                st.info(
                    f"**🛒 COMPRA (Valor Adquisición - Casilla 333)**\n\nFecha: {compra[CV.FECHA_EJECUCION]}\n\nTítulos: **{int(compra[CV.TITULOS])}**\n\n**Total: {formatear_moneda(val_adquisicion)}**"
                )
            with col2:
                st.success(
                    f"**💰 VENTA (Valor Transmisión - Casillas 311/331)**\n\nFecha: {venta[CV.FECHA_EJECUCION]}\n\nTítulos: **{int(venta[CV.TITULOS])}**\n\n**Total: {formatear_moneda(val_transmision)}**"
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

            st.markdown(
                "💡 **Tip Fiscal:** Copia directamente el **Valor de Adquisición** y el **Valor de Transmisión** en *Transmisión de acciones negociadas* de Renta Web. Las comisiones de ING ya están sumadas en la compra y restadas en la venta."
            )

        if debug_cv:
            with st.expander("🔍 Depuración: ver texto leído del PDF (Compras y Ventas)"):
                for dbg in debug_cv:
                    st.markdown(f"**{dbg['Archivo']}**")
                    st.code(
                        f"Plantilla       : {dbg['Plantilla']}\n"
                        f"Divisa / Cambio : {dbg['Divisa']} (TC: {dbg['TipoCambio']})\n"
                        f"Zona importes   : {dbg['ZonaNumeros']}\n"
                        f"Importes        : {dbg['Importes']}\n"
                        f"Títulos detect. : {dbg['Titulos']}\n"
                        f"Fecha ejec.     : {dbg['FechaEjec']}",
                        language="text",
                    )

    # Sección CRUD de registros guardados en MovimientosCompraVenta
    _gestionar_tabla_movimientos_cv()


### ==========================================
### 🗂️ RENOMBRADOR DE PDFS
### ==========================================
def mostrar_renombrador_pdfs():
    st.markdown("## Renombrador Automático de PDFs")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Sube tus extractos PDF de ING para estandarizar sus nombres y descargarlos comprimidos en ZIP.</p>",
        unsafe_allow_html=True,
    )

    archivos_pdf = st.file_uploader(
        "Sube tus PDFs de ING para renombrar",
        type=["pdf"],
        accept_multiple_files=True,
        key="uploader_renombrador_pdfs",
    )

    if not archivos_pdf:
        return

    # Cargamos catálogo de Empresas (ISIN -> NombreING y NombreING normalizado) para nombrar con precisión
    mapa_isin_nombre = {}
    mapa_nombre_catalogo = {}
    try:
        supabase = get_supabase()
        res_emp = supabase.table(Tablas.EMPRESAS).select(cols(E.ISIN, E.NOMBRE_ING)).execute()
        for r in res_emp.data or []:
            isn = str(r.get(E.ISIN) or "").strip().upper()
            nom = str(r.get(E.NOMBRE_ING) or "").strip()
            if isn and nom:
                mapa_isin_nombre[isn] = nom
            if nom:
                clave = re.sub(r"\s*\([^)]*\)\s*", "", nom.upper()).strip()
                if clave:
                    mapa_nombre_catalogo[clave] = nom
    except Exception:
        pass

    resultados = []
    nombres_usados = {}
    zip_buffer = io.BytesIO()

    with st.spinner("Analizando PDFs y preparando nombres estandarizados..."):
        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for archivo in archivos_pdf:
                bytes_pdf = archivo.read()
                nombre_nuevo = archivo.name
                tipo_doc = "Documento"
                fecha_fmt = "00000000"
                entidad = "SinIdentificar"
                es_derecho = False

                try:
                    with pdfplumber.open(io.BytesIO(bytes_pdf)) as pdf:
                        texto_layout = "\n".join(p.extract_text(layout=True) or "" for p in pdf.pages)
                        texto = " ".join(
                            (p.extract_text(layout=True) or "") + " " + (p.extract_text() or "")
                            for p in pdf.pages
                        )
                    texto_limpio = re.sub(r"\s+", " ", texto).strip()

                    # 1. Detección de tipo de documento
                    if re.search(r"abono\s+de\s+dividendos?|dividendo\s+bruto|prima\s+de\s+emisi[oó]n", texto_limpio, re.IGNORECASE):
                        tipo_doc = "Dividendo"
                    elif re.search(r"\bCompra\b", texto_limpio, re.IGNORECASE):
                        tipo_doc = "Compra"
                    elif re.search(r"\bVenta\b", texto_limpio, re.IGNORECASE):
                        tipo_doc = "Venta"
                    elif re.search(r"informe\s+fiscal", texto_limpio, re.IGNORECASE):
                        tipo_doc = "InformeFiscal"

                    # 2. Detección de fecha compacta (priorizando Fecha valor en dividendos y Fecha ejecución en compras/ventas)
                    m_fv = re.search(
                        r"Fecha\s+valor[^\n]*\n[^\d\n]{0,40}(\d{2})/(\d{2})/(\d{4})",
                        texto_layout,
                        re.IGNORECASE,
                    )
                    m_fe = re.search(
                        r"Detalle\s+de\s+la\s+orden[\s\S]{0,250}?\b(\d{2})/(\d{2})/(\d{4})\s+\d{2}:\d{2}",
                        texto_layout,
                        re.IGNORECASE,
                    ) or re.search(
                        r"Fecha\s+(?:de\s+)?ejecuci[oó]n(?:\s+y\s+hora)?\s*:?[\s\S]{0,120}?\b(\d{2})/(\d{2})/(\d{4})\b",
                        texto_layout,
                        re.IGNORECASE,
                    )
                    if m_fv:
                        dia, mes, anio = m_fv.groups()
                        fecha_fmt = f"{anio}{mes}{dia}"
                    elif m_fe:
                        dia, mes, anio = m_fe.groups()
                        fecha_fmt = f"{anio}{mes}{dia}"
                    else:
                        fechas_all = re.findall(r"\b(\d{2})/(\d{2})/(\d{4})\b", texto_limpio)
                        if fechas_all:
                            dia, mes, anio = fechas_all[1] if len(fechas_all) >= 2 else fechas_all[0]
                            fecha_fmt = f"{anio}{mes}{dia}"

                    # 3. Detección de ISIN, campo "Valor:" y traducción a nombre de empresa
                    isins = re.findall(r"\b[A-Z]{2}[A-Z0-9]{10}\b", texto_limpio)
                    isin_det = next((i for i in isins if "XXX" not in i), "")

                    m_valor = re.search(
                        r"\bValor\s*:\s*(.+?)(?=\s+(?:Importe\s+por\s+t[ií]tulo|Mercado|N[uú]mero\s+de\s+t[ií]tulos|ISIN)\b|\n|$)",
                        texto_layout,
                        re.IGNORECASE,
                    )
                    valor_pdf = re.sub(r"\s+", " ", m_valor.group(1)).strip() if m_valor else ""

                    prefijo_d = next((k for k in MAP_DERECHOS_MATRIZ if k in texto_limpio.upper()), None)
                    if prefijo_d or (isin_det and isin_det.startswith("ES06")):
                        es_derecho = True

                    if prefijo_d:
                        entidad = MAP_DERECHOS_MATRIZ[prefijo_d][0]
                    elif isin_det and isin_det in mapa_isin_nombre:
                        entidad = mapa_isin_nombre[isin_det]
                    elif valor_pdf:
                        v_clean = re.sub(r"\s*\([^)]*\)\s*", "", valor_pdf).strip()
                        entidad = mapa_nombre_catalogo.get(v_clean.upper(), v_clean)
                    elif isin_det:
                        entidad = isin_det

                    # Formato CamelCase limpio sin espacios ni guiones (ej. ViscofanDerechos)
                    entidad_sin_par = re.sub(r"\s*\([^)]*\)\s*", "", entidad)
                    palabras = re.sub(r"[^\w\s]", "", entidad_sin_par).strip().split()
                    entidad_limpia = "".join(p.capitalize() for p in palabras) if palabras else "SinIdentificar"
                    if es_derecho and not entidad_limpia.endswith("Derechos"):
                        entidad_limpia += "Derechos"

                    base_nombre = f"{fecha_fmt}-{tipo_doc}{entidad_limpia}"

                    # Evitar colisiones si hay dos operaciones iguales en el mismo día
                    contador = nombres_usados.get(base_nombre, 0) + 1
                    nombres_usados[base_nombre] = contador
                    sufijo = f"-{contador}" if contador > 1 else ""
                    nombre_nuevo = f"{base_nombre}{sufijo}.pdf"

                except Exception as e:
                    tipo_doc = f"Error ({e})"

                zf.writestr(nombre_nuevo, bytes_pdf)
                resultados.append(
                    {
                        "Archivo Original": archivo.name,
                        "Tipo Detectado": tipo_doc,
                        "Fecha": fecha_fmt,
                        "Nuevo Nombre": nombre_nuevo,
                    }
                )

    st.success(f"✅ Se han procesado **{len(resultados)}** archivo(s) correctamente.")
    st.dataframe(pd.DataFrame(resultados), use_container_width=True, hide_index=True)

    zip_buffer.seek(0)
    st.download_button(
        label=f"📦 Descargar {len(resultados)} PDF(s) renombrados (.ZIP)",
        data=zip_buffer.getvalue(),
        file_name=f"PDFs_ING_Renombrados_{datetime.now().strftime('%Y%m%d_%H%M')}.zip",
        mime="application/zip",
        type="primary",
        use_container_width=True,
    )


### ==========================================
### 📄 EXTRACTOR INFORME FISCAL ING
### ==========================================
def mostrar_extractor_ing():
    st.markdown("## Extractor Informe Fiscal ING")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Procesa tu informe fiscal anual de ING para extraer dividendos y retenciones.</p>",
        unsafe_allow_html=True,
    )


### ==========================================
### 🏛️ EXTRACTOR INFORME FISCAL AEAT
### ==========================================
def mostrar_extractor_aeat():
    st.markdown("## Extractor Total del Informe Fiscal AEAT")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Sube el archivo Excel o CSV de tus datos fiscales descargado de Hacienda. Traducirá nombres, cazará ISINs y validará coherencia con tu BD.</p>",
        unsafe_allow_html=True,
    )
