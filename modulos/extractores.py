import gc
import io
import re
import time
import zipfile
from datetime import datetime
import pandas as pd
import pdfplumber
import streamlit as st
from schema_db import Tablas, ColDerechos as D, ColCompraVenta as CV, cols
from utils import (
    MAP_DERECHOS_MATRIZ,
    buscar_dato,
    euro_a_numero,
    formato_numero_tabla,
    get_supabase,
    resolver_matriz_operacion,
)


# ==========================================
# 📊 EXTRACTOR DE DIVIDENDOS A EXCEL
# ==========================================
def mostrar_dividendos_excel():
    st.markdown("## Extractor de Dividendos a Excel")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Sube tus PDFs de dividendos de ING. Optimizado para detectar importes 'totales' y fechas de abono.</p>",
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        archivos_pdf = st.file_uploader(
            "Arrastra aquí tus PDFs de Dividendos", type=["pdf"], accept_multiple_files=True, key="divs"
        )

    if archivos_pdf:
        nombres_archivos = "".join([a.name for a in archivos_pdf])

        if "divs_df" not in st.session_state or st.session_state.get("divs_archivos") != nombres_archivos:
            datos_dividendos, archivos_fallidos = [], []
            total_archivos = len(archivos_pdf)
            barra_progreso = st.progress(0)
            texto_estado = st.empty()

            for i, archivo in enumerate(archivos_pdf):
                texto_estado.text(f"⏳ Procesando ({i+1}/{total_archivos}): {archivo.name}...")
                try:
                    with pdfplumber.open(archivo) as pdf:
                        texto = pdf.pages[0].extract_text()
                        if not texto:
                            raise ValueError("El PDF está vacío o protegido.")

                        match_empresa = re.search(
                            r"(?<!Fecha\s)Valor\s*[:\-]?\s*([A-Za-z0-9\.\-\&\' ]+)", texto, re.IGNORECASE
                        )
                        empresa = match_empresa.group(1).strip() if match_empresa else "Empresa"

                        if empresa == "Empresa" or "Cuenta de abono" in empresa:
                            match_fallback = re.search(
                                r"([A-Z][A-Z\s\.]+(?:INC|CORP|SA|PLC|AG|NV).*)", texto
                            )
                            if match_fallback:
                                empresa = match_fallback.group(1).strip()

                        if empresa != "Empresa":
                            empresa = empresa.split("   ")[0].split("(")[0].strip()

                        match_concepto = re.search(
                            r"(Primas?\s+de\s+asistencia|Primas?\s+de\s+emisi[oó]n|Stock\s+Dividend)",
                            texto,
                            re.IGNORECASE,
                        )
                        concepto = match_concepto.group(1).strip().upper() if match_concepto else "DIVIDENDO"

                        fechas_todas = re.findall(r"(\d{2}/\d{2}/\d{4})", texto)
                        match_fecha_clara = re.search(
                            r"(?<!valor\s)Fecha\s*[:\-]?\s*(\d{2}/\d{2}/\d{4})", texto, re.IGNORECASE
                        )
                        fecha_abono = (
                            match_fecha_clara.group(1)
                            if match_fecha_clara
                            else (fechas_todas[-1] if fechas_todas else "00/00/0000")
                        )

                        def extraer_dinero(etiqueta, txt):
                            patron = etiqueta + r".*?([\d\.,]+\s*[A-Z€$]{1,3})"
                            res = re.search(patron, txt, re.IGNORECASE | re.DOTALL)
                            return res.group(1).strip() if res else "0,00 EUR"

                        importe_bruto = extraer_dinero("bruto", texto)
                        retencion_origen = extraer_dinero("origen", texto)
                        retencion_destino = extraer_dinero("destino", texto)
                        if retencion_destino == "0,00 EUR":
                            retencion_destino = extraer_dinero("Retención:", texto)

                        importe_neto = extraer_dinero("neto", texto)
                        if importe_neto == "0,00 EUR":
                            importe_neto = extraer_dinero("líquido", texto)

                        cambio_divisa = buscar_dato([r"Cambio\s*[:\-]?\s*([\d\.,]+)"], texto, "1,000")
                        titulos = buscar_dato([r"títulos\s*[:\-]?\s*([\d\.,]+)"], texto, "0")

                        datos_dividendos.append(
                            {
                                "Fecha": fecha_abono,
                                "Concepto": concepto,
                                "Empresa_PDF": empresa,
                                "Títulos": titulos,
                                "Importe Bruto": importe_bruto,
                                "Ret. Origen": retencion_origen,
                                "Ret. Destino": retencion_destino,
                                "Importe Neto": importe_neto,
                                "Divisa / Cambio": cambio_divisa,
                                "Archivo": archivo.name,
                            }
                        )
                except Exception:
                    archivos_fallidos.append(archivo.name)

                gc.collect()
                time.sleep(0.05)
                barra_progreso.progress((i + 1) / total_archivos)

            texto_estado.empty()

            if datos_dividendos:
                df = pd.DataFrame(datos_dividendos)

                with st.spinner("🧠 Cruzando con tu Base de Datos..."):
                    try:
                        supabase = get_supabase()
                        respuesta = (
                            supabase.table(Tablas.EMPRESAS)
                            .select("ISIN, NombreING, Pais, Sector, Subsector, NombreHacienda")
                            .execute()
                        )
                        df_db = pd.DataFrame(respuesta.data)
                        db_nombre = (
                            {str(row["NombreING"]).upper().strip(): row.to_dict() for _, row in df_db.iterrows()}
                            if not df_db.empty
                            else {}
                        )

                        sectores, subsectores, paises, nombres_ing, nombres_hac, isins = [], [], [], [], [], []
                        for _, row in df.iterrows():
                            emp_pdf = str(row["Empresa_PDF"]).upper().strip()
                            for pref, (nom_r, _) in MAP_DERECHOS_MATRIZ.items():
                                if emp_pdf.startswith(pref):
                                    emp_pdf = nom_r
                                    break

                            match = db_nombre.get(emp_pdf)
                            if not match:
                                for n_db, d_db in db_nombre.items():
                                    if n_db in emp_pdf or emp_pdf in n_db:
                                        match = d_db
                                        break

                            if match:
                                sectores.append(match.get("Sector", "Pendiente"))
                                subsectores.append(match.get("Subsector", "Pendiente"))
                                paises.append(match.get("Pais", "Desconocido"))
                                isins.append(match.get("ISIN", ""))
                                nombres_ing.append(match.get("NombreING", row["Empresa_PDF"]))
                                nombres_hac.append(match.get("NombreHacienda", ""))
                            else:
                                sectores.append("Pendiente")
                                subsectores.append("Pendiente")
                                paises.append("Desconocido")
                                isins.append("")
                                nombres_ing.append(row["Empresa_PDF"])
                                nombres_hac.append("Revisar")

                        df["Sector"], df["Subsector"], df["Pais"] = sectores, subsectores, paises
                        df["ISIN"], df["NombreING"], df["NombreHacienda"] = isins, nombres_ing, nombres_hac
                        cols_finales = [
                            "Fecha",
                            "Concepto",
                            "NombreING",
                            "ISIN",
                            "Pais",
                            "Sector",
                            "Subsector",
                            "Títulos",
                            "Importe Bruto",
                            "Ret. Origen",
                            "Ret. Destino",
                            "Importe Neto",
                            "Divisa / Cambio",
                            "NombreHacienda",
                            "Archivo",
                        ]
                        df = df[cols_finales]
                    except Exception as e:
                        st.error(f"⚠️ Error al cruzar datos: {e}")

                st.session_state["divs_df"] = df
                st.session_state["divs_archivos"] = nombres_archivos
                st.session_state["divs_fallidos"] = archivos_fallidos
                st.success(f"¡Se procesaron {len(df)} archivo(s) con éxito!")

        if st.session_state.get("divs_fallidos"):
            lista_fallos = "\n".join([f"- {f}" for f in st.session_state["divs_fallidos"]])
            st.warning(
                f"⚠️ **Atención:** Hubo {len(st.session_state['divs_fallidos'])} archivo(s) que no se pudieron leer:\n\n{lista_fallos}"
            )

        if "divs_df" in st.session_state:
            df_mostrar = st.session_state["divs_df"].copy()
            df_mostrar["Fecha_Temporal"] = pd.to_datetime(df_mostrar["Fecha"], format="%d/%m/%Y", errors="coerce")
            df_mostrar = df_mostrar.sort_values(by="Fecha_Temporal", ascending=True).drop(columns=["Fecha_Temporal"])

            df_mostrar["Año"] = df_mostrar["Fecha"].apply(lambda x: str(x).split("/")[2] if isinstance(x, str) and "/" in x else "")
            df_mostrar["Mes"] = df_mostrar["Fecha"].apply(lambda x: str(x).split("/")[1] if isinstance(x, str) and "/" in x else "")
            df_mostrar["% retencion en origen"] = ""
            df_mostrar["% retencion en destino"] = ""
            df_mostrar["Cuenta de valores"] = ""
            df_mostrar["Cuenta Abono"] = ""
            df_mostrar["% € por titulo"] = ""

            def calc_importe_por_titulo(row):
                try:
                    bruto = euro_a_numero(str(row["Importe Bruto"]))
                    titulos = euro_a_numero(str(row["Títulos"]))
                    if titulos > 0:
                        return f"{round(bruto / titulos, 6)}"
                except Exception:
                    pass
                return ""

            df_mostrar["Importe por título"] = df_mostrar.apply(calc_importe_por_titulo, axis=1)
            df_mostrar = df_mostrar.rename(
                columns={
                    "Fecha": "Fecha Abono",
                    "Importe Neto": "Importe neto",
                    "Ret. Origen": "Retención en origen",
                    "Ret. Destino": "Retención en destino",
                    "Importe Bruto": "Importe bruto",
                    "NombreING": "Valor",
                    "Títulos": "Número de títulos",
                    "Pais": "PAIS",
                }
            )

            cols_excel = [
                "Año",
                "Mes",
                "Fecha Abono",
                "Concepto",
                "Importe neto",
                "Retención en origen",
                "% retencion en origen",
                "Retención en destino",
                "% retencion en destino",
                "Importe bruto",
                "Valor",
                "Cuenta de valores",
                "Número de títulos",
                "Importe por título",
                "Cuenta Abono",
                "% € por titulo",
                "PAIS",
            ]
            df_mostrar = df_mostrar[cols_excel]

            fila_totales = {col: "" for col in df_mostrar.columns}
            fila_totales["Fecha Abono"] = "TOTALES"
            for col in ["Importe bruto", "Retención en origen", "Retención en destino", "Importe neto"]:
                suma = (
                    df_mostrar[col]
                    .apply(lambda x: euro_a_numero(str(x)) if pd.notnull(x) and x != "" and str(x) != "0,00 EUR" else 0)
                    .sum()
                )
                fila_totales[col] = f"{formato_numero_tabla(suma)} EUR"

            df_mostrar = pd.concat([df_mostrar, pd.DataFrame([fila_totales])], ignore_index=True)
            st.dataframe(df_mostrar, use_container_width=True, hide_index=True)

            col1, col2 = st.columns(2)
            with col1:
                csv = df_mostrar.to_csv(index=False, sep=";").encode("utf-8-sig")
                st.download_button(
                    label="⬇️ Descargar Excel Enriquecido",
                    data=csv,
                    file_name="dividendos_enriquecidos.csv",
                    mime="text/csv",
                    use_container_width=True,
                )

            with col2:
                if st.button("☁️ Añadir datos a base de datos", type="primary", use_container_width=True):
                    with st.spinner("Comprobando duplicados y subiendo datos..."):
                        try:
                            supabase = get_supabase()
                            res_db = (
                                supabase.table(Tablas.DIVIDENDOS).select("fecha, empresa, bruto_ing").execute()
                            )

                            db_existentes = set()
                            if res_db.data:
                                for row_db in res_db.data:
                                    f_db = str(row_db.get("fecha", ""))
                                    e_db = str(row_db.get("empresa", "")).strip().upper()
                                    b_db = round(float(row_db.get("bruto_ing") or 0), 2)
                                    db_existentes.add(f"{f_db}_{e_db}_{b_db}")

                            registros_a_subir, duplicados_omitidos = [], 0
                            for _, row in st.session_state["divs_df"].iterrows():
                                try:
                                    dia, mes, anio = str(row["Fecha"]).split("/")
                                    fecha_sql = f"{anio}-{mes}-{dia}"
                                    ejercicio_fiscal = int(anio)
                                except Exception:
                                    fecha_sql, ejercicio_fiscal = None, None

                                bruto_ing = euro_a_numero(str(row["Importe Bruto"]))
                                ret_origen = euro_a_numero(str(row["Ret. Origen"]))
                                ret_destino = euro_a_numero(str(row["Ret. Destino"]))
                                neto_ing = euro_a_numero(str(row["Importe Neto"]))
                                empresa_limpia = str(row["NombreING"]).strip().upper()
                                titulos_num = euro_a_numero(str(row["Títulos"]))
                                importe_por_titulo = round(bruto_ing / titulos_num, 6) if titulos_num > 0 else 0.0

                                firma_actual = f"{fecha_sql}_{empresa_limpia}_{round(bruto_ing, 2)}"
                                if firma_actual in db_existentes:
                                    duplicados_omitidos += 1
                                else:
                                    registros_a_subir.append(
                                        {
                                            "fecha": fecha_sql,
                                            "concepto": str(row["Concepto"]),
                                            "empresa": empresa_limpia,
                                            "isin": str(row["ISIN"]).strip(),
                                            "bruto_ing": bruto_ing,
                                            "ret_origen_ing": ret_origen,
                                            "ret_destino_ing": ret_destino,
                                            "neto_ing": neto_ing,
                                            "ejercicio_fiscal": ejercicio_fiscal,
                                            "titulos": int(titulos_num),
                                            "importe_por_titulo": importe_por_titulo,
                                        }
                                    )
                                    db_existentes.add(firma_actual)

                            if registros_a_subir:
                                supabase.table(Tablas.DIVIDENDOS).insert(registros_a_subir).execute()
                                if duplicados_omitidos > 0:
                                    st.success(
                                        f"✅ ¡{len(registros_a_subir)} movimientos subidos! (Omitidos {duplicados_omitidos} duplicados)"
                                    )
                                else:
                                    st.success(f"✅ ¡{len(registros_a_subir)} movimientos subidos correctamente!")
                                st.balloons()
                            else:
                                st.info(f"ℹ️ No se subió nada. Los {duplicados_omitidos} dividendos ya estaban guardados.")
                        except Exception as e:
                            st.error(f"❌ Error al subir a la Base de Datos: {e}")


# ==========================================
# 🛒 EXTRACTOR DE COMPRAS Y VENTAS (CON INTEGRACIÓN DE DERECHOS)
# ==========================================
def mostrar_compras_ventas():
    st.markdown("## Extractor de Compras y Ventas")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Sube tus justificantes de operaciones de bolsa (ING). Los derechos (.D / ES06) se detectan y resuelven automáticamente al ISIN de la empresa matriz.</p>",
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        archivos_pdf_op = st.file_uploader(
            "Sube tus PDFs de Operaciones aquí", type=["pdf"], accept_multiple_files=True, key="ops"
        )

    if archivos_pdf_op:
        nombres_archivos = "".join([a.name for a in archivos_pdf_op])

        if "ops_df" not in st.session_state or st.session_state.get("ops_archivos") != nombres_archivos:
            datos_operaciones, archivos_fallidos = [], []
            total_archivos = len(archivos_pdf_op)
            barra_progreso = st.progress(0)
            texto_estado = st.empty()

            for i, archivo in enumerate(archivos_pdf_op):
                texto_estado.text(f"⏳ Procesando ({i+1}/{total_archivos}): {archivo.name}...")
                try:
                    with pdfplumber.open(archivo) as pdf:
                        texto = pdf.pages[0].extract_text(layout=True) or pdf.pages[0].extract_text()
                        if texto:
                            texto_unido = re.sub(r"\s+", " ", texto)

                            def fix_currency(val):
                                if not val:
                                    return "0,00 EUR"
                                val = val.strip().upper()
                                val = re.sub(r"EUF|EU(?!\w)", "EUR", val)
                                val = re.sub(r"USF|US(?!\w)", "USD", val)
                                return val

                            match_isin = re.search(r"([A-Z]{2}[A-Z0-9]{10})", texto_unido)
                            if match_isin:
                                isin = match_isin.group(1).strip()
                                texto_antes_raw = texto_unido[: match_isin.start()].strip()

                                match_cuenta_base = re.search(
                                    r"(?:\b\d{4}\s+\d{4}\s+\d{2}\s+\d{10}\b(?:\s+Base)?|\bBase)\s+(.*)$",
                                    texto_antes_raw,
                                    re.IGNORECASE,
                                )
                                if match_cuenta_base:
                                    texto_antes = match_cuenta_base.group(1).strip()
                                else:
                                    texto_antes = re.sub(
                                        r".*\b(?:Importe total|total|divisa|Título|Valor|operación)\b\s*",
                                        "",
                                        texto_antes_raw,
                                        flags=re.IGNORECASE,
                                    ).strip()

                                titulos, empresa = "0", "Desconocida"
                                match_tit_emp = re.search(r"^(\d{1,3}(?:\.\d{3})*|\d+)\s+(.*?)$", texto_antes)
                                if match_tit_emp:
                                    titulos, empresa = match_tit_emp.group(1).strip(), match_tit_emp.group(2).strip()
                                else:
                                    match_emp_tit = re.search(r"^(.*?)\s+(\d{1,3}(?:\.\d{3})+|\d+)$", texto_antes)
                                    if match_emp_tit:
                                        empresa, titulos = match_emp_tit.group(1).strip(), match_emp_tit.group(2).strip()
                                    else:
                                        empresa = texto_antes

                                texto_despues = texto_unido[match_isin.end() :].strip()
                                match_despues = re.search(
                                    r"^([A-Za-z0-9\.\-\(\) ]+?)\s+(Compra|Venta)\s+(.*?)(?=\b[A-Z]{2}\d{2}[A-Z0-9]{10,}\b|\b\d{2}/\d{2}/\d{4}\b|Detalle|Desglose|Cuenta de|1007|Fecha y hora|Tipo de orden|Limitada|Por lo mejor|A mercado|$)",
                                    texto_despues,
                                    re.IGNORECASE,
                                )

                                if match_despues:
                                    mercado = match_despues.group(1).strip()
                                    tipo_op = match_despues.group(2).capitalize()
                                    bloque_importes = match_despues.group(3).strip()
                                    importes = re.findall(
                                        r"[\d\.,]+\s*(?:EUR|EUF|EU|USD|USF|US|GBP|CHF|CAD|€|\$|£)(?![A-Za-z])",
                                        bloque_importes,
                                        re.IGNORECASE,
                                    )

                                    if len(importes) >= 6:
                                        vals = [euro_a_numero(fix_currency(x)) for x in importes]
                                        signo_com = 1 if tipo_op == "Compra" else -1
                                        comision_ing = fix_currency(importes[2])
                                        gastos_bolsa = fix_currency(importes[3])
                                        impuestos = fix_currency(importes[4])

                                        if len(importes) >= 7:
                                            comision_cambio = fix_currency(importes[5])
                                            importe_total = fix_currency(importes[6])
                                            fees_tot = vals[2] + vals[3] + vals[4] + vals[5]
                                            tot_num = vals[6]
                                        else:
                                            comision_cambio = "0,00 EUR"
                                            importe_total = fix_currency(importes[5])
                                            fees_tot = vals[2] + vals[3] + vals[4]
                                            tot_num = vals[5]

                                        t_num = int(re.sub(r"[^\d]", "", str(titulos).split(",")[0]) or 0)
                                        if t_num > 1 and abs((t_num * vals[0]) - vals[1]) <= max(0.5, vals[1] * 0.02):
                                            precio = fix_currency(importes[0])
                                            importe_op = fix_currency(importes[1])
                                        elif t_num > 1 and abs((t_num * vals[1]) - vals[0]) <= max(0.5, vals[0] * 0.02):
                                            importe_op = fix_currency(importes[0])
                                            precio = fix_currency(importes[1])
                                        elif abs((vals[1] + signo_com * fees_tot) - tot_num) < abs((vals[0] + signo_com * fees_tot) - tot_num):
                                            precio = fix_currency(importes[0])
                                            importe_op = fix_currency(importes[1])
                                        else:
                                            importe_op = fix_currency(importes[0])
                                            precio = fix_currency(importes[1])

                                        # Validación de títulos contra Importe Op. / Precio
                                        p_num = euro_a_numero(precio)
                                        op_num = euro_a_numero(importe_op)
                                        if p_num > 0 and op_num > 0:
                                            est = int(round(op_num / p_num))
                                            if est > 0 and (
                                                t_num == 0
                                                or (
                                                    abs(t_num * p_num - op_num) > max(1.0, op_num * 0.05)
                                                    and abs(est * p_num - op_num) <= max(0.5, op_num * 0.02)
                                                )
                                            ):
                                                titulos = str(est)

                                        match_f_ejec = re.search(r"(\d{2}/\d{2}/\d{4})\s+\d{2}:\d{2}", texto_despues)
                                        if match_f_ejec:
                                            fecha_ejecucion = match_f_ejec.group(1)
                                        else:
                                            fechas_desp = re.findall(r"(\d{2}/\d{2}/\d{4})", texto_despues)
                                            if fechas_desp:
                                                fecha_ejecucion = fechas_desp[1] if len(fechas_desp) > 1 else fechas_desp[0]
                                            else:
                                                fechas = re.findall(r"(\d{2}/\d{2}/\d{4})", texto_unido)
                                                fecha_ejecucion = (
                                                    fechas[1] if len(fechas) > 1 else (fechas[0] if fechas else "No encontrada")
                                                )

                                        match_tipo_orden = re.search(
                                            r"\b(Limitada|Por lo mejor|A mercado)\b", texto_unido, re.IGNORECASE
                                        )
                                        tipo_orden = (
                                            match_tipo_orden.group(1).capitalize() if match_tipo_orden else "Desconocido"
                                        )

                                        if len(importes) >= 7:
                                            match_cambio = re.search(
                                                r"(\d+,\d{2,6})\s*EUR\s+[\d\.,]+\s*EUR", texto_unido
                                            )
                                            cambio_divisa = match_cambio.group(1) + " EUR" if match_cambio else "Revisar"
                                        else:
                                            cambio_divisa = "1,000 EUR"

                                        es_derecho = (
                                            ".D " in empresa.upper()
                                            or ".D." in empresa.upper()
                                            or empresa.upper().endswith(".D")
                                            or "DERECHO" in empresa.upper()
                                            or isin.startswith("ES06")
                                        )

                                        datos_operaciones.append(
                                            {
                                                "Fecha": fecha_ejecucion,
                                                "Operación": tipo_op,
                                                "Tipo Orden": tipo_orden,
                                                "Empresa_PDF": empresa,
                                                "ISIN": isin,
                                                "ISIN_Original_PDF": isin,
                                                "Títulos": titulos,
                                                "Precio": precio,
                                                "Importe Op.": importe_op,
                                                "Comisión ING": comision_ing,
                                                "Gastos Bolsa": gastos_bolsa,
                                                "Impuestos": impuestos,
                                                "Comisión Cambio": comision_cambio,
                                                "Importe Total": importe_total,
                                                "Mercado": mercado,
                                                "Divisa / Cambio": cambio_divisa,
                                                "Archivo": archivo.name,
                                                "Es_Derecho": es_derecho,
                                                "Titulos_Originales_PDF": titulos,
                                            }
                                        )
                                    else:
                                        archivos_fallidos.append(archivo.name)
                                else:
                                    archivos_fallidos.append(archivo.name)
                            else:
                                archivos_fallidos.append(archivo.name)
                        else:
                            archivos_fallidos.append(archivo.name)
                except Exception:
                    archivos_fallidos.append(archivo.name)

                gc.collect()
                time.sleep(0.05)
                barra_progreso.progress((i + 1) / total_archivos)

            texto_estado.empty()

            if datos_operaciones:
                df_op = pd.DataFrame(datos_operaciones)
                with st.spinner("🧠 Cruzando datos y resolviendo ISINs matriz..."):
                    try:
                        supabase = get_supabase()
                        respuesta = (
                            supabase.table(Tablas.EMPRESAS)
                            .select("ISIN, NombreING, Pais, Sector, Subsector, NombreHacienda")
                            .execute()
                        )
                        df_db = pd.DataFrame(respuesta.data)

                        if not df_db.empty:
                            df_db_limpio = df_db.dropna(subset=["ISIN"]).drop_duplicates(subset=["ISIN"])
                            db_isin = {
                                str(k).strip().upper(): v
                                for k, v in df_db_limpio.set_index("ISIN").to_dict("index").items()
                            }
                            db_nombre = {
                                str(row["NombreING"]).strip().upper(): row.to_dict() for _, row in df_db.iterrows()
                            }
                        else:
                            db_isin, db_nombre = {}, {}

                        sectores, subsectores, paises, nombres_ing, nombres_hac, isins_matriz = [], [], [], [], [], []
                        for _, row in df_op.iterrows():
                            match, isin_m = resolver_matriz_operacion(
                                row["ISIN"], row["Empresa_PDF"], db_isin, db_nombre
                            )
                            isins_matriz.append(isin_m)
                            if match:
                                sectores.append(match.get("Sector", "Pendiente de Clasificar"))
                                subsectores.append(match.get("Subsector", "Pendiente de Clasificar"))
                                paises.append(match.get("Pais", "Desconocido"))
                                nombres_ing.append(match.get("NombreING", row["Empresa_PDF"]))
                                nombres_hac.append(match.get("NombreHacienda", ""))
                            else:
                                sectores.append("Pendiente de Clasificar")
                                subsectores.append("Pendiente de Clasificar")
                                paises.append("Desconocido")
                                nombres_ing.append(row["Empresa_PDF"])
                                nombres_hac.append(f"CODIGO: {row['ISIN']}")

                        df_op["ISIN_Matriz"] = isins_matriz
                        df_op["Sector"] = sectores
                        df_op["Subsector"] = subsectores
                        df_op["Pais"] = paises
                        df_op["NombreING"] = nombres_ing
                        df_op["NombreHacienda"] = nombres_hac
                    except Exception as e:
                        st.error(f"⚠️ Error técnico real del cruce: {e}")

                st.session_state["ops_df"] = df_op
                st.session_state["ops_archivos"] = nombres_archivos
                st.session_state["ops_fallidos"] = archivos_fallidos
                st.success(f"¡Se procesaron {len(df_op)} archivo(s) con éxito!")

        if st.session_state.get("ops_fallidos"):
            lista_fallos = "\n".join([f"- {f}" for f in st.session_state["ops_fallidos"]])
            st.warning(
                f"⚠️ **Archivos omitidos ({len(st.session_state['ops_fallidos'])}):**\n\n{lista_fallos}"
            )

        if "ops_df" in st.session_state and not st.session_state["ops_df"].empty:
            df_mostrar = st.session_state["ops_df"].copy()
            hay_derechos = df_mostrar["Es_Derecho"].any()

            if hay_derechos:
                derechos_indices = df_mostrar[df_mostrar["Es_Derecho"]].index
                with st.container(border=True):
                    st.warning(f"🎟️ **¡Se han detectado {len(derechos_indices)} compra(s) de Derechos!**")
                    tab_bandeja, tab_rapida = st.tabs(
                        [
                            "🎟️ Enviar a Bandeja de Derechos (Recomendado)",
                            "⚡ Conversión rápida a Acciones (Si ya los canjeaste)",
                        ]
                    )

                    with tab_bandeja:
                        st.write(
                            "Guarda estas compras como **PENDIENTES** en tu módulo *Gestor de Derechos (Scrip)*. Cuando ING te entregue las acciones definitivas, cierra la ampliación en 1 clic."
                        )
                        ampliacion_auto = st.text_input(
                            "🏷️ Nombre de la ampliación:", value=f"Ampliación {datetime.now().year}", key="camp_auto_ops"
                        )
                        for idx in derechos_indices:
                            r = df_mostrar.loc[idx]
                            st.info(
                                f"**{r['NombreING']}** (ISIN matriz: `{r['ISIN_Matriz']}`) | Fecha: **{r['Fecha']}** | **{r['Titulos_Originales_PDF']} derechos** | Total: **{r['Importe Total']}**"
                            )

                        if st.button(
                            f"🎟️ Guardar derechos en Bandeja Pendiente ({Tablas.DERECHOS})",
                            type="primary",
                            use_container_width=True,
                        ):
                            with st.spinner("Enviando compras de derechos a Supabase..."):
                                try:
                                    supabase = get_supabase()
                                    res_ex = (
                                        supabase.table(Tablas.DERECHOS)
                                        .select(cols(D.FECHA_COMPRA, D.ISIN_MATRIZ, D.NUM_DERECHOS, D.COSTE_TOTAL))
                                        .execute()
                                    )
                                    firmas_ex = set()
                                    if res_ex.data:
                                        for rd in res_ex.data:
                                            firmas_ex.add(
                                                f"{rd.get(D.FECHA_COMPRA)}_{rd.get(D.ISIN_MATRIZ)}_{rd.get(D.NUM_DERECHOS)}_{round(float(rd.get(D.COSTE_TOTAL) or 0), 2)}"
                                            )

                                    nuevos_der, omitidos = [], 0
                                    for idx in derechos_indices:
                                        r = df_mostrar.loc[idx]
                                        try:
                                            f_sql = datetime.strptime(r["Fecha"], "%d/%m/%Y").strftime("%Y-%m-%d")
                                        except Exception:
                                            f_sql = datetime.now().strftime("%Y-%m-%d")
                                        isin_m = str(r["ISIN_Matriz"]).strip().upper()
                                        solo_ent = str(r["Titulos_Originales_PDF"]).split(",")[0]
                                        der_qty = int(re.sub(r"[^\d]", "", solo_ent) or 0)
                                        imp_op_n = round(euro_a_numero(str(r["Importe Op."])), 2)
                                        com_n = round(euro_a_numero(str(r["Comisión ING"])), 2)
                                        gast_n = round(
                                            euro_a_numero(str(r["Gastos Bolsa"])) + euro_a_numero(str(r["Impuestos"])), 2
                                        )
                                        coste_n = round(euro_a_numero(str(r["Importe Total"])), 2)

                                        firma_act = f"{f_sql}_{isin_m}_{der_qty}_{coste_n}"
                                        if firma_act in firmas_ex:
                                            omitidos += 1
                                        else:
                                            nuevos_der.append(
                                                {
                                                    D.EMPRESA: str(r["NombreING"]).strip().upper(),
                                                    D.ISIN_MATRIZ: isin_m,
                                                    D.ISIN_DERECHO: str(r["ISIN_Original_PDF"]).strip().upper(),
                                                    D.NOMBRE_AMPLIACION: ampliacion_auto.strip(),
                                                    D.ESTADO: "PENDIENTE",
                                                    D.FECHA_COMPRA: f_sql,
                                                    D.NUM_DERECHOS: der_qty,
                                                    D.IMPORTE_OP: imp_op_n,
                                                    D.COMISION: com_n,
                                                    D.GASTOS: gast_n,
                                                    D.COSTE_TOTAL: coste_n,
                                                    D.NOTAS: f"Importado de PDF: {r['Archivo']}",
                                                }
                                            )
                                            firmas_ex.add(firma_act)

                                    if nuevos_der:
                                        supabase.table(Tablas.DERECHOS).insert(nuevos_der).execute()
                                        st.success(
                                            f"✅ ¡{len(nuevos_der)} compra(s) enviadas a tu Bandeja Pendiente! (Omitidos {omitidos} duplicados)"
                                        )
                                    else:
                                        st.info(f"ℹ️ Estas compras de derechos ya estaban registradas en `{Tablas.DERECHOS}`.")

                                    st.session_state["ops_df"] = (
                                        st.session_state["ops_df"].drop(index=derechos_indices).reset_index(drop=True)
                                    )
                                    time.sleep(1.2)
                                    st.rerun()
                                except Exception as e:
                                    st.error(f"❌ Error al guardar en `{Tablas.DERECHOS}`: {e}")

                    with tab_rapida:
                        st.info(
                            "💡 **PISTA:** Busca en ING **SUSCRIPCIÓN - EMPRESA AÑO - 0,00€ - X Tit**. El ISIN se sustituirá automáticamente por el ISIN matriz."
                        )
                        with st.form("form_derechos"):
                            nuevos_titulos_dict = {}
                            for idx in derechos_indices:
                                row = df_mostrar.loc[idx]
                                col1, col2 = st.columns([2, 1])
                                with col1:
                                    st.info(
                                        f"**{row['NombreING']}** (`{row['ISIN_Matriz']}`) | El **{row['Fecha']}** gastaste **{row['Importe Total']}** en **{row['Titulos_Originales_PDF']}** derechos."
                                    )
                                with col2:
                                    nuevos_titulos_dict[idx] = st.number_input(
                                        "Acciones obtenidas", min_value=1, value=1, step=1, key=f"acc_{idx}"
                                    )

                            if st.form_submit_button("✅ Aplicar conversiones a Acciones", type="primary"):
                                for idx, nuevas_acciones in nuevos_titulos_dict.items():
                                    dinero_total = euro_a_numero(df_mostrar.loc[idx, "Importe Total"])
                                    nuevo_precio = dinero_total / nuevas_acciones if nuevas_acciones > 0 else 0
                                    st.session_state["ops_df"].at[idx, "ISIN"] = df_mostrar.loc[idx, "ISIN_Matriz"]
                                    st.session_state["ops_df"].at[idx, "Títulos"] = str(nuevas_acciones)
                                    st.session_state["ops_df"].at[idx, "Precio"] = f"{nuevo_precio:.4f} EUR".replace(".", ",")
                                    st.session_state["ops_df"].at[idx, "Operación"] = "Compra (Derechos Scrip)"
                                    st.session_state["ops_df"].at[idx, "Es_Derecho"] = False
                                st.success("¡Conversiones aplicadas con el ISIN matriz! Recalculando tabla...")
                                time.sleep(1)
                                st.rerun()

            if not df_mostrar.empty and not df_mostrar["Es_Derecho"].any():
                columnas_finales = [
                    "Fecha",
                    "Operación",
                    "NombreING",
                    "ISIN",
                    "Pais",
                    "Sector",
                    "Subsector",
                    "Títulos",
                    "Precio",
                    "Importe Op.",
                    "Comisión ING",
                    "Gastos Bolsa",
                    "Impuestos",
                    "Comisión Cambio",
                    "Importe Total",
                    "Mercado",
                    "Divisa / Cambio",
                    "NombreHacienda",
                    "Archivo",
                ]
                df_export = df_mostrar[columnas_finales].copy()
                df_export["Fecha_Temporal"] = pd.to_datetime(df_export["Fecha"], format="%d/%m/%Y", errors="coerce")
                df_export = df_export.sort_values(by="Fecha_Temporal", ascending=True).drop(columns=["Fecha_Temporal"])

                fila_totales = {col: "" for col in df_export.columns}
                fila_totales["Fecha"] = "TOTALES"
                for col in [
                    "Importe Op.",
                    "Comisión ING",
                    "Gastos Bolsa",
                    "Impuestos",
                    "Comisión Cambio",
                    "Importe Total",
                ]:
                    suma = df_export[col].apply(lambda x: euro_a_numero(str(x)) if pd.notnull(x) and x != "" else 0).sum()
                    fila_totales[col] = f"{formato_numero_tabla(suma)} EUR"

                df_export_visual = pd.concat([df_export, pd.DataFrame([fila_totales])], ignore_index=True)
                st.dataframe(df_export_visual, use_container_width=True, hide_index=True)
                st.markdown("---")

                col_excel, col_db = st.columns(2)
                with col_excel:
                    csv_op = df_export_visual.to_csv(index=False, sep=";").encode("utf-8-sig")
                    st.download_button(
                        label="⬇️ Descargar Excel Enriquecido",
                        data=csv_op,
                        file_name="operaciones_bolsa_enriquecido.csv",
                        mime="text/csv",
                        use_container_width=True,
                    )

                with col_db:
                    if st.button(f"☁️ Guardar en {Tablas.COMPRA_VENTA} (DB)", type="primary", use_container_width=True):
                        with st.spinner("Comprobando duplicados y guardando en Supabase..."):
                            try:
                                supabase = get_supabase()
                                res_db = (
                                    supabase.table(Tablas.COMPRA_VENTA)
                                    .select(cols(CV.FECHA_EJECUCION, CV.ISIN, CV.TIPO_OPERACION, CV.IMPORTE_TOTAL))
                                    .execute()
                                )
                                db_existentes = set()
                                if res_db.data:
                                    for row_db in res_db.data:
                                        imp_db = round(float(row_db.get(CV.IMPORTE_TOTAL, 0)), 2)
                                        db_existentes.add(
                                            f"{row_db.get(CV.FECHA_EJECUCION)}_{row_db.get(CV.ISIN)}_{row_db.get(CV.TIPO_OPERACION)}_{imp_db}"
                                        )

                                registros_a_subir = []
                                for _, row in df_export.iterrows():
                                    if row["Fecha"] == "TOTALES":
                                        continue
                                    try:
                                        fecha_sql = datetime.strptime(row["Fecha"], "%d/%m/%Y").strftime("%Y-%m-%d")
                                    except Exception:
                                        fecha_sql = None

                                    isin = str(row["ISIN"]).strip()
                                    tipo_op = str(row["Operación"]).strip()
                                    imp_total = round(euro_a_numero(str(row["Importe Total"])), 2)
                                    firma_actual = f"{fecha_sql}_{isin}_{tipo_op}_{imp_total}"

                                    if firma_actual not in db_existentes and fecha_sql:
                                        titulos = round(euro_a_numero(str(row["Títulos"])), 4)
                                        precio = round(euro_a_numero(str(row["Precio"])), 4)
                                        imp_op = round(euro_a_numero(str(row["Importe Op."])), 2)
                                        comision_ing = round(euro_a_numero(str(row["Comisión ING"])), 2)
                                        gastos_bolsa = round(euro_a_numero(str(row["Gastos Bolsa"])), 2)
                                        impuestos = round(euro_a_numero(str(row["Impuestos"])), 2)
                                        com_cambio = round(euro_a_numero(str(row["Comisión Cambio"])), 2)
                                        gastos_totales = round(gastos_bolsa + impuestos, 2)
                                        total_comision = round(comision_ing + gastos_totales + com_cambio, 2)

                                        registros_a_subir.append(
                                            {
                                                CV.ISIN: isin,
                                                CV.TITULOS: titulos,
                                                CV.TIPO_OPERACION: tipo_op,
                                                CV.PRECIO: precio,
                                                CV.IMPORTE_OP: imp_op,
                                                CV.COMISION: comision_ing,
                                                CV.GASTOS: gastos_totales,
                                                CV.TOTAL_COMISION: total_comision,
                                                CV.IMPORTE_TOTAL: imp_total,
                                                CV.FECHA_EJECUCION: fecha_sql,
                                                CV.COMISION_CAMBIO: com_cambio,
                                            }
                                        )

                                if registros_a_subir:
                                    supabase.table(Tablas.COMPRA_VENTA).insert(registros_a_subir).execute()
                                    st.success(f"✅ ¡Se han guardado {len(registros_a_subir)} movimientos NUEVOS!")
                                    st.balloons()
                                else:
                                    st.info("ℹ️ No se han guardado datos. Todos los PDFs ya estaban registrados en Supabase.")
                            except Exception as e:
                                st.error(f"❌ Error al conectar o guardar en la base de datos: {e}")
            elif not df_mostrar.empty:
                st.markdown("#### Vista previa actual (gestiona primero los derechos arriba)")
                cols_prev = [
                    c for c in df_mostrar.columns if c not in ["Es_Derecho", "Titulos_Originales_PDF", "ISIN_Original_PDF"]
                ]
                st.dataframe(df_mostrar[cols_prev], use_container_width=True, hide_index=True)
        elif "ops_df" in st.session_state and st.session_state["ops_df"].empty:
            st.success("✅ Todos los archivos de este lote ya han sido gestionados.")


# ==========================================
# 🗂️ RENOMBRADOR DE PDFs
# ==========================================
def mostrar_renombrador_pdfs():
    st.markdown("## Renombrador Automático Inteligente")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Sube cualquier PDF de ING (dividendos, compras o ventas mezclados). El sistema los identificará y nombrará automáticamente.</p>",
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        archivos_pdf_ren = st.file_uploader("Sube tus PDFs aquí", type=["pdf"], accept_multiple_files=True, key="ren")

    if archivos_pdf_ren:
        zip_buffer = io.BytesIO()
        total_archivos = len(archivos_pdf_ren)
        barra_progreso = st.progress(0)
        texto_estado = st.empty()

        with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
            for i, archivo in enumerate(archivos_pdf_ren):
                texto_estado.text(f"⏳ Analizando y renombrando ({i+1}/{total_archivos}): {archivo.name}...")
                try:
                    with pdfplumber.open(archivo) as pdf:
                        texto = pdf.pages[0].extract_text(layout=True) or pdf.pages[0].extract_text()
                        if texto:
                            fechas = re.findall(r"\d{2}/\d{2}/\d{4}", texto)
                            match_isin = re.search(r"([A-Z]{2}[A-Z0-9]{10})", texto)
                            match_tipo = re.search(r"\b(Compra|Venta)\b", texto, re.IGNORECASE)

                            if match_isin and match_tipo and "Tipo de orden" in texto:
                                es_trade = True
                                tipo_operacion = match_tipo.group(1).capitalize()
                                match_ejecucion = re.search(r"(\d{2}/\d{2}/\d{4})\s+\d{2}:\d{2}", texto)
                                if match_ejecucion:
                                    fecha_ordenada = match_ejecucion.group(1)
                                else:
                                    fecha_ordenada = fechas[1] if len(fechas) >= 2 else (fechas[0] if fechas else "00000000")

                                match_linea = re.search(
                                    rf"(\d[\d\.]*)[ \t]+([A-Za-z0-9\.\-\&\' ]+?)[ \t]+{match_isin.group(1)}", texto
                                )
                                empresa = match_linea.group(2).strip() if match_linea else match_isin.group(1)
                            else:
                                es_trade = False
                                fecha_ordenada = (
                                    sorted(fechas, key=lambda f: f[6:] + f[3:5] + f[0:2])[0] if fechas else "00000000"
                                )
                                empresa = buscar_dato(
                                    [r"Valor:\s*(.+?)(?=\s{2,}|$)", r"REALTY INCOME.*|VIDRALA.*"], texto, "Empresa"
                                )
                                empresa = empresa.split("   ")[0].strip()

                            fecha_formateada = (
                                datetime.strptime(fecha_ordenada, "%d/%m/%Y").strftime("%Y%m%d")
                                if fecha_ordenada != "00000000"
                                else "00000000"
                            )

                            n_upper = empresa.upper()
                            if n_upper.startswith("IBE.D"): empresa = "DerechosIberdrola"
                            elif n_upper.startswith("VIS.D"): empresa = "DerechosViscofan"
                            elif n_upper.startswith("VID.D"): empresa = "DerechosVidrala"
                            elif n_upper.startswith("REP.D"): empresa = "DerechosRepsol"
                            elif n_upper.startswith("TEF.D"): empresa = "DerechosTelefonica"
                            elif n_upper.startswith("ACS.D"): empresa = "DerechosACS"
                            elif n_upper.startswith("FER.D"): empresa = "DerechosFerrovial"
                            elif n_upper.startswith("SAB.D"): empresa = "DerechosBancoSabadell"
                            elif n_upper.startswith("ELE.D"): empresa = "DerechosEndesa"
                            else:
                                empresa_limpia = re.sub(r"\(.*?\)", "", empresa)
                                empresa_limpia = re.sub(r"[^a-zA-Z0-9]", " ", empresa_limpia)
                                empresa = "".join([palabra.capitalize() for palabra in empresa_limpia.split()])

                            nuevo_nombre = (
                                f"{fecha_formateada}-{tipo_operacion}{empresa}.pdf"
                                if es_trade
                                else f"{fecha_formateada}-Dividendo{empresa}.pdf"
                            )
                            archivo.seek(0)
                            zip_file.writestr(nuevo_nombre, archivo.read())
                except Exception:
                    st.warning(f"⚠️ Error al renombrar '{archivo.name}'. Se ha omitido.")

                gc.collect()
                barra_progreso.progress((i + 1) / total_archivos)

        texto_estado.empty()
        st.success("¡Todos los archivos procesables han sido empaquetados!")
        st.download_button(
            label="📦 Descargar ZIP con PDFs renombrados",
            data=zip_buffer.getvalue(),
            file_name="Movimientos_Organizados.zip",
            mime="application/zip",
        )


# ==========================================
# 📄 EXTRACTOR INFORME FISCAL ING
# ==========================================
def mostrar_extractor_ing():
    st.markdown("## Extractor Total del Informe Fiscal ING")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Sube el PDF de Información Fiscal de ING. Extraeremos DRIPs, Dividendos y los enviaremos a tu base de datos.</p>",
        unsafe_allow_html=True,
    )

    anio_fiscal_defecto = datetime.now().year - 1
    ejercicio_fiscal_ing = st.number_input(
        "📅 Año Fiscal del documento (ING):", min_value=2020, max_value=2050, value=anio_fiscal_defecto, key="año_ing"
    )
    archivos_pdf_inf = st.file_uploader(
        "Sube tu PDF de Datos Fiscales de ING aquí", type=["pdf"], accept_multiple_files=True, key="inf_ing"
    )

    def obtener_bandera(isin, empresa):
        if isinstance(isin, str) and len(isin) >= 2 and isin != "ISIN no encontrado":
            banderas = {
                "ES": "España",
                "US": "USA",
                "DE": "Alemania",
                "FR": "Francia",
                "NL": "Países Bajos",
                "GB": "Reino Unido",
            }
            if isin[:2].upper() in banderas:
                return banderas[isin[:2].upper()]
        emp_u = str(empresa).upper()
        if " INC" in emp_u or " CORP" in emp_u: return "USA"
        if " NV" in emp_u: return "Países Bajos"
        if " PLC" in emp_u: return "Reino Unido"
        if any(x in emp_u for x in ["L'OREAL", "LOREAL", "LVMH", "LOUIS VUITTON", "DANONE", "SANOFI"]):
            return "Francia"
        return "Desconocido"

    if archivos_pdf_inf:
        datos_informe = []
        with st.spinner("Analizando Informe Fiscal de ING y cruzando con tu base de datos..."):
            map_empresa_isin = {}
            supabase = None
            try:
                supabase = get_supabase()
                res_empresas = supabase.table(Tablas.EMPRESAS).select("ISIN, NombreING").execute()
                if res_empresas.data:
                    for e in res_empresas.data:
                        if e.get("NombreING") and e.get("ISIN"):
                            map_empresa_isin[str(e["NombreING"]).strip().upper()] = str(e["ISIN"]).strip()
            except Exception as e:
                st.warning(f"⚠️ No se pudo cargar la tabla de Empresas: {e}")

            map_alias = {
                "REDEIA": "ES0173093024", "RED ELECTRICA": "ES0173093024",
                "NATURGY": "ES0116870314", "GAS NATURAL": "ES0116870314",
                "MAPFRE": "ES0124244E34", "LOGISTA": "ES0105027009",
                "VIDRALA": "ES0183746314", "VID": "ES0183746314",
                "VISCOFAN": "ES0184262212", "VIS": "ES0184262212",
                "EBRO": "ES0112501012", "LINEA": "ES0105546008",
                "MIQUEL": "ES0164180012", "GR.C.OCCIDEN": "ES0116920333",
                "IBERPAPEL": "ES0147561015", "ENAGAS": "ES0130960018",
                "ENDESA": "ES0130670112", "BA.SABADELL": "ES0113860A34",
                "TELEFONICA": "ES0178430E18", "ACS": "ES0167050915",
                "IBERDROLA": "ES0144580Y14", "IBE": "ES0144580Y14",
                "BBVA": "ES0113211835",
            }

            for archivo in archivos_pdf_inf:
                try:
                    with pdfplumber.open(archivo) as pdf:
                        texto_completo = ""
                        for page in pdf.pages:
                            texto_pagina = page.extract_text(layout=True) or page.extract_text()
                            if texto_pagina:
                                texto_completo += texto_pagina + "\n"

                        if texto_completo:
                            lineas = texto_completo.split("\n")
                            patron_drip = r"(?i)(.*?)\s+(Nacional|Internacional)\s+(\d{2}/\d{2}/\d{4})\s+STOCK DIVIDEND\s+(\d+)\s+([\d.,]+)\s*€"
                            patron_div = r"(?i)(.*?)\s+(Nacional|Internacional)\s+(Dividendo|Primas de asistencia|Primas de emisi[oó]n|Primas de emision)\s+([\d,.]+)\s*€\s+([\d,.]+)\s*€(?:\s+([\d,.]+)\s*€)?"

                            for idx, linea in enumerate(lineas):
                                match_drip = re.search(patron_drip, linea)
                                if match_drip:
                                    empresa_full = match_drip.group(1).strip()
                                    fecha = match_drip.group(3).strip()
                                    titulos = match_drip.group(4).strip()
                                    importe = match_drip.group(5).strip()

                                    isin_encontrado = ""
                                    for j in range(1, 4):
                                        if idx + j >= len(lineas):
                                            break
                                        match_isin = re.search(r"\(([A-Z]{2}[A-Z0-9]{10})\)", lineas[idx + j])
                                        if match_isin:
                                            isin_encontrado = match_isin.group(1)
                                            break

                                    if not isin_encontrado:
                                        emp_up_clean = re.sub(r"\.D\..*|\sD\..*|\.D.*", "", empresa_full.upper()).strip()
                                        if emp_up_clean in map_alias:
                                            isin_encontrado = map_alias[emp_up_clean]
                                        elif emp_up_clean in map_empresa_isin:
                                            isin_encontrado = map_empresa_isin[emp_up_clean]
                                        else:
                                            for n_ing, isin_val in map_empresa_isin.items():
                                                if len(emp_up_clean) >= 3 and (n_ing in emp_up_clean or emp_up_clean in n_ing):
                                                    isin_encontrado = isin_val
                                                    break

                                    bruto_num = euro_a_numero(importe)
                                    datos_informe.append(
                                        {
                                            "fecha_abono": fecha,
                                            "isin": isin_encontrado,
                                            "concepto": "STOCK DIVIDEND",
                                            "importe_neto": bruto_num,
                                            "retencion_origen": 0.0,
                                            "porcentaje_retencion_origen": 0.0,
                                            "retencion_destino": 0.0,
                                            "porcentaje_retencion_destino": 0.0,
                                            "importe_bruto": bruto_num,
                                            "empresa": empresa_full,
                                            "pais": obtener_bandera(isin_encontrado, empresa_full),
                                            "cuenta_valores": "",
                                            "numero_titulos": float(titulos) if titulos.isdigit() else 0.0,
                                            "cuenta_abono": "",
                                            "retencion_recuperable": 0.0,
                                        }
                                    )
                                    continue

                                match_div = re.search(patron_div, linea)
                                if match_div:
                                    empresa_raw = match_div.group(1).strip()
                                    mercado = match_div.group(2).strip().capitalize()
                                    concepto_extraido = match_div.group(3).strip().upper()
                                    bruto = match_div.group(4).strip()

                                    if mercado == "Nacional":
                                        ret_origen, ret_destino = "0,00", match_div.group(5).strip()
                                    else:
                                        ret_origen = match_div.group(5).strip()
                                        ret_destino = match_div.group(6).strip() if match_div.group(6) else "0,00"

                                    isin_encontrado = ""
                                    match_isin = re.search(r"\(([A-Z]{2}[A-Z0-9]{10})\)", empresa_raw)
                                    if match_isin:
                                        isin_encontrado = match_isin.group(1)
                                        empresa_full = empresa_raw.replace(f"({isin_encontrado})", "").strip()
                                    else:
                                        empresa_full = empresa_raw
                                        for j in range(1, 3):
                                            if idx + j < len(lineas):
                                                match_isin_next = re.search(
                                                    r"\(([A-Z]{2}[A-Z0-9]{10})\)", lineas[idx + j]
                                                )
                                                if match_isin_next:
                                                    isin_encontrado = match_isin_next.group(1)
                                                    break

                                    if not isin_encontrado:
                                        emp_up_clean = re.sub(r"\.D\..*|\sD\..*|\.D.*", "", empresa_full.upper()).strip()
                                        if emp_up_clean in map_alias:
                                            isin_encontrado = map_alias[emp_up_clean]
                                        elif emp_up_clean in map_empresa_isin:
                                            isin_encontrado = map_empresa_isin[emp_up_clean]
                                        else:
                                            for n_ing, isin_val in map_empresa_isin.items():
                                                if len(emp_up_clean) >= 3 and (n_ing in emp_up_clean or emp_up_clean in n_ing):
                                                    isin_encontrado = isin_val
                                                    break

                                    bruto_num = euro_a_numero(bruto)
                                    ret_ori_num = euro_a_numero(ret_origen)
                                    ret_des_num = euro_a_numero(ret_destino)
                                    neto_num = bruto_num - ret_ori_num - ret_des_num
                                    pct_ori = round((ret_ori_num / bruto_num) * 100, 2) if bruto_num > 0 else 0.0
                                    pct_des = round((ret_des_num / bruto_num) * 100, 2) if bruto_num > 0 else 0.0
                                    pais_origen = obtener_bandera(isin_encontrado, empresa_full)

                                    recuperable = 0.0
                                    if ret_ori_num > 0:
                                        if pais_origen.strip().upper() in ["FRANCIA", "FRANCE", "ALEMANIA", "GERMANY"]:
                                            recuperable = round(min(ret_ori_num, bruto_num * 0.15), 2)
                                        else:
                                            recuperable = ret_ori_num

                                    datos_informe.append(
                                        {
                                            "fecha_abono": f"31/12/{ejercicio_fiscal_ing}",
                                            "isin": isin_encontrado,
                                            "concepto": concepto_extraido,
                                            "importe_neto": round(neto_num, 2),
                                            "retencion_origen": round(ret_ori_num, 2),
                                            "porcentaje_retencion_origen": pct_ori,
                                            "retencion_destino": round(ret_des_num, 2),
                                            "porcentaje_retencion_destino": pct_des,
                                            "importe_bruto": round(bruto_num, 2),
                                            "empresa": empresa_full,
                                            "pais": pais_origen,
                                            "cuenta_valores": "",
                                            "numero_titulos": 0.0,
                                            "cuenta_abono": "",
                                            "retencion_recuperable": recuperable,
                                        }
                                    )
                except Exception as e:
                    st.warning(f"⚠️ Error procesando {archivo.name}: {e}")

        if datos_informe:
            df_ing = pd.DataFrame(datos_informe)
            st.write("📊 **Vista previa de los datos estructurados:**")
            st.dataframe(df_ing, use_container_width=True, hide_index=True)

            st.info(
                "💡 **Filtro Anti-Duplicados Activado:** El sistema identificará operaciones repetidas comparando el ISIN y el Importe Bruto."
            )

            col_excel, col_db = st.columns(2)
            with col_excel:
                csv_ing = df_ing.to_csv(index=False, sep=";").encode("utf-8-sig")
                st.download_button(
                    label="⬇️ Descargar Excel (ING)",
                    data=csv_ing,
                    file_name=f"Informe_ING_{ejercicio_fiscal_ing}.csv",
                    mime="text/csv",
                    use_container_width=True,
                )

            with col_db:
                if st.button(f"☁️ Subir a Base de Datos ({Tablas.INFORME_ING})", type="primary", use_container_width=True):
                    with st.spinner("Comprobando duplicados y guardando en Supabase..."):
                        try:
                            supabase = supabase or get_supabase()
                            res_db = (
                                supabase.table(Tablas.INFORME_ING)
                                .select("isin, importe_bruto")
                                .eq("ejercicio_fiscal", int(ejercicio_fiscal_ing))
                                .execute()
                            )
                            db_existentes = [
                                f"{str(r.get('isin', '')).strip()}_{round(float(r.get('importe_bruto', 0)), 2)}"
                                for r in (res_db.data or [])
                            ]

                            registros_a_subir = []
                            for _, row in df_ing.iterrows():
                                isin_excel = str(row["isin"]).strip()
                                imp_excel = round(float(row["importe_bruto"]), 2)
                                firma_actual = f"{isin_excel}_{imp_excel}"
                                if firma_actual in db_existentes:
                                    db_existentes.remove(firma_actual)
                                else:
                                    registros_a_subir.append(
                                        {
                                            "fecha_abono": str(row["fecha_abono"]),
                                            "isin": isin_excel[:50],
                                            "concepto": str(row["concepto"])[:100],
                                            "importe_neto": float(row["importe_neto"]),
                                            "retencion_origen": float(row["retencion_origen"]),
                                            "porcentaje_retencion_origen": float(row["porcentaje_retencion_origen"]),
                                            "retencion_destino": float(row["retencion_destino"]),
                                            "porcentaje_retencion_destino": float(row["porcentaje_retencion_destino"]),
                                            "importe_bruto": float(row["importe_bruto"]),
                                            "empresa": str(row["empresa"])[:250],
                                            "pais": str(row["pais"])[:100],
                                            "cuenta_valores": str(row["cuenta_valores"]),
                                            "numero_titulos": float(row["numero_titulos"]),
                                            "cuenta_abono": str(row["cuenta_abono"]),
                                            "retencion_recuperable": float(row["retencion_recuperable"]),
                                            "ejercicio_fiscal": int(ejercicio_fiscal_ing),
                                        }
                                    )

                            if registros_a_subir:
                                supabase.table(Tablas.INFORME_ING).insert(registros_a_subir).execute()
                                st.success(
                                    f"✅ ¡{len(registros_a_subir)} registros NUEVOS guardados para {ejercicio_fiscal_ing}!"
                                )
                                st.balloons()
                            else:
                                st.info("ℹ️ No se ha subido nada. Todos los datos ya estaban en tu base de datos.")
                        except Exception as e:
                            st.error(f"❌ Error al guardar en DB: {e}")


# ==========================================
# 🏛️ EXTRACTOR INFORME FISCAL AEAT
# ==========================================
def mostrar_extractor_aeat():
    st.markdown("## Extractor Total del Informe Fiscal AEAT")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Sube el archivo Excel o CSV de tus datos fiscales descargado de Hacienda. Traducirá nombres, cazará ISINs y validará coherencia con tu BD.</p>",
        unsafe_allow_html=True,
    )

    anio_fiscal_defecto = datetime.now().year - 1
    ejercicio_fiscal_aeat = st.number_input(
        "📅 ¿De qué Año Fiscal son estos datos?", min_value=2020, max_value=2050, value=anio_fiscal_defecto
    )
    archivo_aeat = st.file_uploader("Sube el Excel/CSV de Hacienda", type=["csv", "xlsx", "xls"], key="inf_aeat_solo")

    if archivo_aeat:
        with st.spinner("Analizando formato de Hacienda, cazando ISINs y conectando con tu Base de Datos..."):
            try:
                df_aeat = (
                    pd.read_csv(archivo_aeat, sep=None, engine="python")
                    if archivo_aeat.name.endswith(".csv")
                    else pd.read_excel(archivo_aeat)
                ).fillna("")

                cols_actuales = " ".join([str(c).lower() for c in df_aeat.columns])
                if "emisor" not in cols_actuales and "declarante" not in cols_actuales:
                    header_idx = -1
                    for idx, row in df_aeat.head(15).iterrows():
                        fila_texto = " ".join([str(val).lower() for val in row.values])
                        if "emisor" in fila_texto and (
                            "integro" in fila_texto.replace("í", "i") or "retencion" in fila_texto.replace("ó", "o")
                        ):
                            header_idx = idx
                            break
                    if header_idx != -1:
                        df_aeat.columns = [str(c).strip() for c in df_aeat.iloc[header_idx]]
                        df_aeat = df_aeat.iloc[header_idx + 1 :].reset_index(drop=True)

                cols = df_aeat.columns.tolist()

                def encontrar_columna(claves):
                    return next((col for col in cols if any(c.lower() in col.lower() for c in claves)), None)

                col_codigo = encontrar_columna(["emisor", "código", "codigo"])
                col_nif_emi = encontrar_columna(["nif emisor", "nif del emisor"])
                col_nom_emi = encontrar_columna(["nombre emisor", "nombre del emisor"])
                col_nif_dec = encontrar_columna(["nif declarante", "nif del declarante"])
                col_nom_dec = encontrar_columna(["nombre declarante", "apellidos", "razón social declarante", "razon social"])
                col_clave = encontrar_columna(["clave"])
                col_tipo = encontrar_columna(["tipo"])
                col_bruto = encontrar_columna(["íntegro", "integro", "bruto", "rendimiento", "importe"])
                col_penal = encontrar_columna(["penalización", "penalizacion"])
                col_ret = encontrar_columna(["retencion", "retención", "retenciones"])
                col_gastos = encontrar_columna(["gastos", "deducibles"])

                supabase = None
                try:
                    supabase = get_supabase()
                    res_empresas = supabase.table(Tablas.EMPRESAS).select("ISIN, NombreING, NombreHacienda").limit(5000).execute()
                    lista_empresas = res_empresas.data or []

                    map_isin, map_hac, map_ing, map_name_to_isin, isins_en_db = {}, {}, {}, {}, set()
                    for e in lista_empresas:
                        isin_val = str(e.get("ISIN", "")).replace("\xa0", "").strip().upper()
                        nom_ing = str(e.get("NombreING", "")).replace("\xa0", "").strip().upper()
                        nom_hac = str(e.get("NombreHacienda", "")).replace("\xa0", "").strip().upper()
                        if isin_val:
                            isins_en_db.add(isin_val)
                            if nom_ing and isin_val not in map_isin:
                                map_isin[isin_val] = nom_ing
                            if nom_hac:
                                map_name_to_isin[nom_hac] = isin_val
                            if nom_ing:
                                map_name_to_isin[nom_ing] = isin_val
                        if nom_hac and nom_ing:
                            map_hac[nom_hac] = nom_ing
                        if nom_ing:
                            map_ing[nom_ing] = nom_ing
                except Exception as e:
                    st.warning(f"⚠️ No se pudo cargar la tabla de Empresas: {e}")
                    map_isin, map_hac, map_ing, map_name_to_isin, isins_en_db = {}, {}, {}, {}, set()

                map_scrip_dividends = {}
                map_nombres_rebeldes = {
                    "BANCO DE SABADELL, S.A.": "ES0113860A34",
                    "BANCO SABADELL": "ES0113860A34",
                }

                def enriquecer_fila(row):
                    raw_codigo = str(row.get(col_codigo, "")).replace("\xa0", "").strip() if col_codigo else ""
                    raw_emisor = str(row.get(col_nom_emi, "")).replace("\xa0", "").strip() if col_nom_emi else ""
                    if raw_emisor.lower() in ["emisor", "nombre emisor", "nombre del emisor"]:
                        return pd.Series(["", ""])

                    codigo_upper, emisor_upper = raw_codigo.upper(), raw_emisor.upper()
                    t = emisor_upper
                    for r in [", S.A.", " S.A.", " S.A", ", S.L.", " S.L.", " S.L", " INC.", " INC", " CORP.", " CORP", " PLC", " N.V.", ","]:
                        t = t.replace(r, "")
                    emisor_limpio = t.replace("BANCO DE ", "BANCO ").strip()

                    nombre_traducido = raw_emisor
                    if emisor_upper in map_hac:
                        nombre_traducido = map_hac[emisor_upper]
                    elif emisor_limpio in map_hac:
                        nombre_traducido = map_hac[emisor_limpio]
                    else:
                        for n_ing in sorted(map_ing.keys(), key=len, reverse=True):
                            if n_ing and len(n_ing) >= 3 and (n_ing in emisor_upper or n_ing in emisor_limpio):
                                nombre_traducido = map_ing[n_ing]
                                break

                    isin_encontrado = ""
                    if emisor_upper in map_nombres_rebeldes:
                        isin_encontrado = map_nombres_rebeldes[emisor_upper]
                    else:
                        match_isin = re.search(r"([A-Z]{2}[A-Z0-9]{10})", f"{codigo_upper} {emisor_upper}")
                        if match_isin:
                            isin_encontrado = match_isin.group(1)
                            if isin_encontrado in map_scrip_dividends:
                                isin_encontrado = map_scrip_dividends[isin_encontrado]
                        else:
                            if emisor_upper in map_name_to_isin:
                                isin_encontrado = map_name_to_isin[emisor_upper]
                            elif emisor_limpio in map_name_to_isin:
                                isin_encontrado = map_name_to_isin[emisor_limpio]
                            elif nombre_traducido.upper() in map_name_to_isin:
                                isin_encontrado = map_name_to_isin[nombre_traducido.upper()]
                            else:
                                for n_db in sorted(map_name_to_isin.keys(), key=len, reverse=True):
                                    if n_db and len(n_db) >= 3 and (n_db in emisor_upper or n_db in emisor_limpio):
                                        isin_encontrado = map_name_to_isin[n_db]
                                        break

                    if isin_encontrado and isin_encontrado in map_isin:
                        nombre_traducido = map_isin[isin_encontrado]

                    return pd.Series([isin_encontrado, nombre_traducido])

                df_aeat[["ISIN_Detectado", "Empresa_Traducida"]] = df_aeat.apply(enriquecer_fila, axis=1)
                cols_order = ["ISIN_Detectado", "Empresa_Traducida"] + [
                    c for c in df_aeat.columns if c not in ["ISIN_Detectado", "Empresa_Traducida"]
                ]
                df_aeat = df_aeat[cols_order]

                st.write("📊 **Vista previa de los datos enriquecidos (Listos para subir):**")
                st.dataframe(df_aeat, use_container_width=True, hide_index=True)

                empresas_sin_isin, isins_no_registrados = set(), set()
                info_derechos_warning = {
                    "ES06670509O8": " ➡️ *Derechos de ACS*",
                    "ES06670509P5": " ➡️ *Derechos de ACS*",
                    "ES06670509Q3": " ➡️ *Derechos de ACS*",
                    "ES06670509R1": " ➡️ *Derechos de ACS*",
                    "ES06445809S7": " ➡️ *Derechos de Iberdrola*",
                    "ES06445809U3": " ➡️ *Derechos de Iberdrola*",
                    "FR001400UH43": " ➡️ *Acciones de Lealtad de L'Oréal*",
                }

                for _, row in df_aeat.iterrows():
                    isin_val = str(row.get("ISIN_Detectado", "")).strip()
                    nom_val = str(row.get("Empresa_Traducida", "")).strip()
                    raw_nom = str(row.get(col_nom_emi, "")).strip()
                    if raw_nom.lower() in ["emisor", "nombre emisor", "nombre del emisor"] or (
                        row.get(col_bruto, "") == "" and row.get(col_ret, "") == ""
                    ):
                        continue
                    if not isin_val:
                        empresas_sin_isin.add(nom_val if nom_val else raw_nom)
                    elif isin_val not in isins_en_db:
                        etiqueta_extra = info_derechos_warning.get(isin_val, "")
                        if not etiqueta_extra and isin_val.startswith("ES06"):
                            etiqueta_extra = " ➡️ *Posibles derechos de acción matriz*"
                        isins_no_registrados.add(f"{nom_val} (ISIN: {isin_val}){etiqueta_extra}")

                if empresas_sin_isin or isins_no_registrados:
                    st.warning("⚠️ **ATENCIÓN: Tienes tareas pendientes en tu Gestor de Empresas**")
                    if empresas_sin_isin:
                        st.markdown("**1️⃣ Empresas sin ISIN (Añádelas en el Gestor de Empresas):**")
                        for emp in sorted(list(empresas_sin_isin)):
                            st.write(f"- ❌ {emp}")
                    if isins_no_registrados:
                        st.markdown("**2️⃣ ISINs detectados en el Excel que NO están guardados en tu base de datos:**")
                        for isin_f in sorted(list(isins_no_registrados)):
                            st.write(f"- 🔍 {isin_f}")
                    st.info("💡 Añade estas empresas en 'Gestor de Empresas' antes de auditar para un cruce 100% exacto.")
                else:
                    st.success("✅ ¡Matrícula de Honor! Todos los ISINs del Excel están registrados en tu base de datos.")

                st.markdown("---")
                st.info("💡 **Filtro Anti-Duplicados Inteligente Activado:** El sistema cotejará Código + NIF + Importe.")

                if st.button(f"☁️ Subir a Base de Datos ({Tablas.INFORME_AEAT})", type="primary"):
                    with st.spinner("Comprobando duplicados y subiendo a la nube..."):
                        try:
                            supabase = supabase or get_supabase()
                            res_db = (
                                supabase.table(Tablas.INFORME_AEAT)
                                .select("codigo_emisor, nif_emisor, nombre_emisor, importe_integro")
                                .eq("ejercicio_fiscal", int(ejercicio_fiscal_aeat))
                                .execute()
                            )

                            db_existentes = []
                            for row_db in res_db.data or []:
                                cod_db = str(row_db.get("codigo_emisor", "")).strip()
                                nif_db = str(row_db.get("nif_emisor", "")).strip()
                                nom_db = str(row_db.get("nombre_emisor", "")).strip()
                                identificador = nif_db if nif_db else nom_db
                                imp_db = round(float(row_db.get("importe_integro", 0)), 2)
                                db_existentes.append(f"{cod_db}_{identificador}_{imp_db}")

                            registros_aeat = []
                            for _, row in df_aeat.iterrows():
                                val_bruto = euro_a_numero(row.get(col_bruto, 0)) if col_bruto else 0.0
                                val_ret = euro_a_numero(row.get(col_ret, 0)) if col_ret else 0.0
                                if val_bruto == 0 and val_ret == 0:
                                    continue

                                raw_codigo = str(row.get(col_codigo, "")).strip() if col_codigo else ""
                                raw_emisor = str(row.get(col_nom_emi, "")).strip() if col_nom_emi else ""
                                if raw_emisor.lower() in ["emisor", "nombre emisor", "nombre del emisor"]:
                                    continue

                                nombre_traducido = str(row.get("Empresa_Traducida", raw_emisor)).strip()
                                isin_encontrado = str(row.get("ISIN_Detectado", "")).strip()
                                nif_emi_excel = str(row.get(col_nif_emi, "")).strip()[:50] if col_nif_emi else ""
                                identificador_excel = nif_emi_excel if nif_emi_excel else nombre_traducido[:250]
                                importe_excel = round(val_bruto, 2)
                                firma_actual = f"{raw_codigo[:100]}_{identificador_excel}_{importe_excel}"

                                if firma_actual in db_existentes:
                                    db_existentes.remove(firma_actual)
                                else:
                                    registros_aeat.append(
                                        {
                                            "nif_declarante": str(row.get(col_nif_dec, "")).strip()[:50] if col_nif_dec else "",
                                            "nombre_declarante": str(row.get(col_nom_dec, "")).strip()[:250] if col_nom_dec else "",
                                            "codigo_emisor": raw_codigo[:100],
                                            "nif_emisor": nif_emi_excel,
                                            "nombre_emisor": nombre_traducido[:250],
                                            "clave": str(row.get(col_clave, "")).strip()[:50] if col_clave else "",
                                            "tipo": str(row.get(col_tipo, "")).strip()[:50] if col_tipo else "",
                                            "importe_integro": importe_excel,
                                            "penalizacion": round(euro_a_numero(row.get(col_penal, 0)), 2) if col_penal else 0.0,
                                            "retenciones": round(val_ret, 2),
                                            "gastos_deducibles": round(euro_a_numero(row.get(col_gastos, 0)), 2) if col_gastos else 0.0,
                                            "ejercicio_fiscal": int(ejercicio_fiscal_aeat),
                                            "isin": isin_encontrado[:50],
                                        }
                                    )

                            if registros_aeat:
                                supabase.table(Tablas.INFORME_AEAT).insert(registros_aeat).execute()
                                st.success(
                                    f"✅ ¡{len(registros_aeat)} operaciones NUEVAS guardadas con éxito para {ejercicio_fiscal_aeat}!"
                                )
                                st.balloons()
                            else:
                                st.info("ℹ️ No se ha subido nada. Todos los datos ya estaban en tu base de datos.")
                        except Exception as e:
                            st.error(f"❌ Error al comunicar con Supabase: {e}")
            except Exception as e:
                st.error(f"❌ Error procesando el archivo: {e}")
