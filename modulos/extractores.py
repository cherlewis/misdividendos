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
        operaciones = []
        for archivo in archivos_cv:
            try:
                with pdfplumber.open(archivo) as pdf:
                    texto_limpio = re.sub(
                        r"\s+",
                        " ",
                        (pdf.pages[0].extract_text(layout=True) or "")
                        + " "
                        + (pdf.pages[0].extract_text() or ""),
                    )
                    tipo_op, importe_total, titulos = "Desconocido", "0,00", "0"
                    precio_ud = 0.0
                    efectivo = 0.0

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
                            "Archivo": archivo.name,
                            "Tipo": tipo_op,
                            "ISIN": isin,
                            "Fecha": fecha,
                            "Títulos": titulos,
                            "Precio": precio_ud,
                            "Importe Op.": efectivo,
                            "Importe Total": importe_total,
                        }
                    )
            except Exception as e:
                st.error(f"Error procesando {archivo.name}: {e}")

        if operaciones:
            st.dataframe(pd.DataFrame(operaciones), use_container_width=True, hide_index=True)

        compra = next((op for op in operaciones if op["Tipo"] == "Compra"), None)
        venta = next((op for op in operaciones if op["Tipo"] == "Venta"), None)

        if compra and venta and len(archivos_cv) == 2:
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

            st.markdown(
                "💡 **Tip Fiscal:** Copia directamente el **Valor de Adquisición** y el **Valor de Transmisión** en *Transmisión de acciones negociadas* de Renta Web. Las comisiones de ING ya están sumadas en la compra y restadas en la venta."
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

    # Cargamos catálogo de Empresas (ISIN -> NombreING) para nombrar con precisión
    mapa_isin_nombre = {}
    try:
        supabase = get_supabase()
        res_emp = supabase.table(Tablas.EMPRESAS).select(cols(E.ISIN, E.NOMBRE_ING)).execute()
        for r in res_emp.data or []:
            isn = str(r.get(E.ISIN) or "").strip().upper()
            nom = str(r.get(E.NOMBRE_ING) or "").strip()
            if isn and nom:
                mapa_isin_nombre[isn] = nom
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
                        texto = " ".join(
                            (p.extract_text(layout=True) or "") + " " + (p.extract_text() or "")
                            for p in pdf.pages
                        )
                        texto_limpio = re.sub(r"\s+", " ", texto).strip()

                    # 1. Detección de tipo de operación
                    if re.search(r"\bdividendo\b|\bcup[oó]n\b|\babono\s+de\s+dividendo\b", texto_limpio, re.IGNORECASE):
                        tipo_doc = "Dividendo"
                    elif re.search(r"\bcompra\b", texto_limpio, re.IGNORECASE):
                        tipo_doc = "Compra"
                    elif re.search(r"\bventa\b", texto_limpio, re.IGNORECASE):
                        tipo_doc = "Venta"
                    elif re.search(r"\bderechos\b|\bsuscripci[oó]n\b", texto_limpio, re.IGNORECASE):
                        tipo_doc = "Derechos"

                    # 2. Detección de fecha compacta (DD/MM/YYYY -> YYYYMMDD)
                    match_fecha = re.search(r"\b(\d{2})/(\d{2})/(\d{4})\b", texto_limpio)
                    if match_fecha:
                        dia, mes, anio = match_fecha.groups()
                        fecha_fmt = f"{anio}{mes}{dia}"

                    # 3. Detección de ISIN y traducción a nombre de empresa
                    isins = re.findall(r"\b[A-Z]{2}[A-Z0-9]{10}\b", texto_limpio)
                    isin_det = next((i for i in isins if "XXX" not in i), "")

                    prefijo_d = next((k for k in MAP_DERECHOS_MATRIZ if k in texto_limpio.upper()), None)
                    if prefijo_d or (isin_det and isin_det.startswith("ES06")):
                        es_derecho = True

                    if prefijo_d:
                        entidad = MAP_DERECHOS_MATRIZ[prefijo_d][0]
                    elif isin_det and isin_det in mapa_isin_nombre:
                        entidad = mapa_isin_nombre[isin_det]
                    elif isin_det:
                        entidad = isin_det

                    # Formato CamelCase limpio sin espacios ni guiones (ej. ViscofanDerechos)
                    palabras = re.sub(r"[^\w\s]", "", entidad).strip().split()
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
