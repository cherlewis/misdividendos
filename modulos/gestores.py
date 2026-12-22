import gc
import re
import time
from datetime import datetime
import pandas as pd
import pdfplumber
import streamlit as st
from modulos.motor_cartera import obtener_equivalencia_derechos
from schema_db import (
    Tablas,
    ColDerechos as D,
    ColCompraVenta as CV,
    ColEmpresas as E,
    ColEquivalenciaDerechos as EQ,
    ColOperacionesCorp as OC,
    cols,
)
from utils import (
    MAP_DERECHOS_MATRIZ,
    euro_a_numero,
    formatear_moneda,
    get_supabase,
    resolver_matriz_operacion,
)


def _fmt_num_derechos(valor: float) -> str:
    """Devuelve '20' si es entero o '2,75' si tiene decimales."""
    if abs(valor - round(valor)) < 1e-6:
        return str(int(round(valor)))
    return f"{valor:.4f}".rstrip("0").rstrip(".").replace(".", ",")


def _buscar_equivalencia_sugerida(df_eq: pd.DataFrame, empresa: str, fecha_compra: str, nombre_amp: str):
    """
    Busca en EquivalenciaDerechos la ampliación más cercana para autocompletar
    la proporción de canje y los derechos gratis recibidos.
    """
    if df_eq is None or df_eq.empty:
        return None, None

    emp_u = str(empresa or "").strip().upper()
    df_emp = df_eq[df_eq["Empresa"].astype(str).str.strip().str.upper() == emp_u].copy()
    if df_emp.empty:
        return None, None

    amp_u = str(nombre_amp or "").strip().upper()
    if amp_u and "Ampliación" in df_emp.columns:
        exact = df_emp[df_emp["Ampliación"].astype(str).str.strip().str.upper() == amp_u]
        if not exact.empty:
            fila = exact.iloc[0].to_dict()
            return float(fila.get("Derechos / 1 Acción") or 0), fila

    try:
        f_ref = pd.to_datetime(fecha_compra, errors="coerce")
        if pd.notna(f_ref) and "Fecha Liberación" in df_emp.columns:
            df_emp["_f_dt"] = pd.to_datetime(df_emp["Fecha Liberación"], errors="coerce")
            df_emp["_diff_dias"] = (df_emp["_f_dt"] - f_ref).abs().dt.days
            cercanas = df_emp[df_emp["_diff_dias"] <= 45].sort_values("_diff_dias")
            if not cercanas.empty:
                fila = cercanas.iloc[0].to_dict()
                return float(fila.get("Derechos / 1 Acción") or 0), fila
    except Exception:
        pass

    fila = df_emp.iloc[0].to_dict()
    return float(fila.get("Derechos / 1 Acción") or 0), fila


def _leer_drips_informe_fiscal_ing(archivos_pdf, mapa_emp_isin: dict):
    """
    Extrae operaciones 'STOCK DIVIDEND' (DRIPs de empresas UK / internacionales)
    desde el PDF del Informe Fiscal anual de ING (apartado G2).
    Usa extract_tables() para evitar que los nombres en varias líneas
    (ej. BRITISH AMERICAN / TOBACCO) descoloquen el ISIN y el importe.
    Incluye respaldo para el formato antiguo de 2022 (ISIN antes del mercado).
    """
    drips_detectados = []
    errores = []

    # Formato moderno (ISIN al final de la línea)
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

    # Formato antiguo 2022 (ISIN justo después del nombre, antes de Internacional/Nacional)
    patron_stock_div_2022 = re.compile(
        r"([A-Z0-9][A-Z0-9\s\.\-&/]+?)\s*"
        r"\(([A-Z]{2}[A-Z0-9]{10})\)\s+"
        r"(?:Internacional|Nacional)\s+"
        r"(\d{2}/\d{2}/\d{4})\s+"
        r"STOCK\s+DIVIDEND\s+"
        r"(\d+(?:[.,]\d+)?)\s+"
        r"(\d{1,3}(?:\.\d{3})*,\d{2})\s*€?",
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
                                    if not re.match(r"^(?:\d+|\d{2}/\d{2}/\d{4}|Internacional|Nacional)$", c, re.IGNORECASE)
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

                        # 1) Formato antiguo 2022: EMPRESA (ISIN) Internacional FECHA STOCK DIVIDEND TITULOS IMPORTE
                        for m in patron_stock_div_2022.finditer(texto_limpio):
                            nombre_raw = re.sub(r"\s+", " ", m.group(1)).strip().upper()
                            nombre_raw = re.sub(
                                r"^(?:.*?\b\d{10}\s+\d+\s+|.*?\d+,\d{2}\s*€?\s+|.*?TOTAL\s+(?:ADQUISICI[OÓ]N|TRANSMISI[OÓ]N)\s+)",
                                "",
                                nombre_raw,
                            ).strip()
                            isin_val = m.group(2).strip().upper()
                            fecha_raw = m.group(3).strip()
                            titulos_val = float(euro_a_numero(m.group(4)))
                            importe_val = round(float(euro_a_numero(m.group(5))), 2)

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

                    if encontrados_pagina == 0:
                        texto_limpio = re.sub(r"\s+", " ", t_plain).strip()
                        for m in patron_stock_div_fallback.finditer(texto_limpio):
                            nombre_raw = re.sub(r"\s+", " ", m.group(1)).strip().upper()
                            nombre_raw = re.sub(r"^(?:.*?\b\d{10}\s+\d+\s+|.*?\d+,\d{2}\s*€?\s+)", "", nombre_raw).strip()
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


def _leer_pdfs_derechos_ing(archivos_pdf, supabase):
    """
    Lee PDFs de operaciones de ING (tanto formato moderno como formato clásico 2021-2023)
    y extrae compras/ventas de derechos resueltas al ISIN matriz.
    Devuelve: (datos_extraidos, archivos_no_derecho, archivos_fallidos, debug_info)
    """
    datos_extraidos = []
    archivos_fallidos = []
    archivos_no_derecho = []
    debug_info = []

    mapa_emp_isin = {}
    mapa_emp_nombre = {}
    try:
        res_emp = supabase.table(Tablas.EMPRESAS).select(cols(E.ISIN, E.NOMBRE_ING)).execute()
        for r in res_emp.data or []:
            isn = str(r.get(E.ISIN) or "").strip().upper()
            nom = str(r.get(E.NOMBRE_ING) or "").strip().upper()
            if isn:
                mapa_emp_isin[isn] = {"ISIN": isn, "NombreING": nom}
            if nom:
                mapa_emp_nombre[nom] = {"ISIN": isn, "NombreING": nom}
    except Exception:
        pass

    for archivo in archivos_pdf:
        try:
            with pdfplumber.open(archivo) as pdf:
                texto_layout = "\n".join(p.extract_text(layout=True) or "" for p in pdf.pages)
                texto_plano = "\n".join(p.extract_text() or "" for p in pdf.pages)

            texto_comb = f"{texto_layout}\n{texto_plano}"
            texto_limpio = re.sub(r"\s+", " ", texto_comb).strip()

            if not texto_limpio:
                archivos_fallidos.append(f"{archivo.name} (PDF vacío o escaneado sin texto)")
                continue

            isins = re.findall(r"\b[A-Z]{2}[A-Z0-9]{10}\b", texto_limpio)
            isin_op = next((i for i in isins if "XXX" not in i), "")

            prefijo_d = next(
                (k for k in MAP_DERECHOS_MATRIZ if re.search(r"\b" + re.escape(k) + r"(?:\b|\.)", texto_limpio.upper())),
                None,
            )
            tiene_sufijo_d = bool(re.search(r"\b[A-Z]{2,6}\.D(?:\b|\.)", texto_limpio.upper()))
            es_derecho = bool(
                prefijo_d or tiene_sufijo_d or isin_op.startswith("ES06") or "DERECHO" in texto_limpio.upper()
            )

            if not es_derecho:
                archivos_no_derecho.append(f"{archivo.name} ({isin_op or 'Sin ISIN derecho'})")
                continue

            # Anclamos la búsqueda a partir del ISIN de la fila de datos para evitar las cabeceras de columna
            texto_antes = ""
            texto_desde_isin = texto_limpio
            if isin_op and isin_op in texto_limpio:
                idx_isin = texto_limpio.index(isin_op)
                texto_antes = texto_limpio[max(0, idx_isin - 120) : idx_isin].strip()
                texto_desde_isin = texto_limpio[idx_isin:]

            match_op = re.search(r"\b(Compra|Venta)\b\s+(?=\d)", texto_desde_isin, re.IGNORECASE)
            if not match_op:
                match_op = re.search(r"\b(Compra|Venta)\b\s+(?=\d)", texto_limpio, re.IGNORECASE)
            if not match_op:
                archivos_fallidos.append(f"{archivo.name} (no se detecta si es Compra o Venta)")
                continue
            tipo_op = match_op.group(1).capitalize()

            # Captura tanto "VIS.D 11.26" como "IBE.D.07-23" o "IBE.D"
            m_amp_full = re.search(
                r"\b([A-Z]{2,6}\.D(?:[\.\s]+\d{1,2}[\./-]\d{2,4})?)\b",
                texto_limpio.upper(),
            )
            nombre_ampliacion = m_amp_full.group(1) if m_amp_full else (prefijo_d or "Ampliación")

            # Extraemos el bloque numérico inmediatamente posterior a Compra/Venta en la fila del ISIN
            zona_post_op = match_op.string[match_op.end() : match_op.end() + 260]
            bloque_importes = re.split(
                r"(?:ES\d{2}\s*\d{4}|Detalle\s+de\s+la\s+orden|Cuenta\s+de\s+(?:cargo|abono)|Podr[aá]\s+solicitar|Titular)",
                zona_post_op,
                flags=re.IGNORECASE,
            )[0].strip()

            importes_detectados = re.findall(r"\d{1,3}(?:\.\d{3})*,\d{2,4}", bloque_importes)[:6]

            precio_ud = 0.0
            importe_op = 0.0
            comision = 0.0
            gastos = 0.0
            coste_total = 0.0

            es_formato_clasico = bool(re.search(r"Comisi[oó]n\s+compra\s*/\s*venta", texto_limpio, re.IGNORECASE))

            if len(importes_detectados) >= 6:
                precio_ud = round(float(euro_a_numero(importes_detectados[0])), 4)
                importe_op = round(float(euro_a_numero(importes_detectados[1])), 2)
                comision = round(float(euro_a_numero(importes_detectados[2])), 2)
                if es_formato_clasico:
                    gastos = round(float(euro_a_numero(importes_detectados[3])), 2)
                else:
                    gastos_bolsa = float(euro_a_numero(importes_detectados[3]))
                    impuestos = float(euro_a_numero(importes_detectados[4]))
                    gastos = round(gastos_bolsa + impuestos, 2)
                coste_total = round(float(euro_a_numero(importes_detectados[-1])), 2)
            elif len(importes_detectados) >= 5:
                precio_ud = round(float(euro_a_numero(importes_detectados[0])), 4)
                importe_op = round(float(euro_a_numero(importes_detectados[1])), 2)
                comision = round(float(euro_a_numero(importes_detectados[2])), 2)
                gastos = round(float(euro_a_numero(importes_detectados[-2])), 2)
                coste_total = round(float(euro_a_numero(importes_detectados[-1])), 2)
            elif len(importes_detectados) >= 2:
                precio_ud = round(float(euro_a_numero(importes_detectados[0])), 4)
                importe_op = round(float(euro_a_numero(importes_detectados[1])), 2)
                coste_total = round(float(euro_a_numero(importes_detectados[-1])), 2)
                comision = round(abs(coste_total - importe_op), 2)

            # Detección del número de derechos
            num_derechos = 0
            if texto_antes:
                m_qty_antes_val = re.search(
                    r"(?:Importe\s+total|\b)\s*(\d+(?:\.\d{3})*)\s+[A-Z]{2,6}\.D(?:\b|\.)",
                    texto_antes,
                    re.IGNORECASE,
                )
                if m_qty_antes_val:
                    num_derechos = int(m_qty_antes_val.group(1).replace(".", ""))
                else:
                    nums_antes = re.findall(r"\b(\d+(?:\.\d{3})*)\b", texto_antes)
                    candidatos = [int(n.replace(".", "")) for n in nums_antes if len(n.replace(".", "")) <= 7]
                    if candidatos:
                        num_derechos = candidatos[-1]

            if num_derechos <= 0:
                m_tit_det = re.search(
                    r"N[ºo°]\s+de\s+t[ií]tulos[\s\S]{0,120}?\b(\d+(?:\.\d{3})*)\b",
                    texto_layout,
                    re.IGNORECASE,
                )
                if m_tit_det:
                    num_derechos = int(m_tit_det.group(1).replace(".", ""))

            if num_derechos <= 0 and precio_ud > 0 and importe_op > 0:
                num_derechos = int(round(importe_op / precio_ud))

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
                fechas_all = re.findall(r"\b(\d{2}/\d{2}/\d{4})\b", texto_limpio)
                fecha_raw = fechas_all[1] if len(fechas_all) >= 2 else (fechas_all[0] if fechas_all else "")

            fecha_sql = ""
            if fecha_raw:
                try:
                    fecha_sql = datetime.strptime(fecha_raw, "%d/%m/%Y").strftime("%Y-%m-%d")
                except Exception:
                    fecha_sql = fecha_raw

            empresa_matriz = ""
            isin_matriz = ""

            if prefijo_d and prefijo_d in MAP_DERECHOS_MATRIZ:
                empresa_matriz, isin_matriz = MAP_DERECHOS_MATRIZ[prefijo_d]
            else:
                isin_match = next(
                    (
                        k
                        for k in mapa_emp_isin
                        if k.startswith("ES01") and len(k) >= 9 and len(isin_op) >= 9 and k[4:9] == isin_op[4:9]
                    ),
                    "",
                )
                if isin_match:
                    isin_matriz = isin_match
                    empresa_matriz = mapa_emp_isin[isin_match].get("NombreING", "")
                else:
                    try:
                        res_mat = resolver_matriz_operacion(isin_op, texto_antes, "", "")
                        if isinstance(res_mat, tuple) and len(res_mat) == 2:
                            info_m, isin_m_res = res_mat
                            isin_matriz = str(isin_m_res or isin_op).strip().upper()
                            if isinstance(info_m, dict):
                                empresa_matriz = (
                                    str(info_m.get(E.NOMBRE_ING) or info_m.get("empresa") or "").strip().upper()
                                )
                    except Exception:
                        pass

            if not isin_matriz:
                isin_matriz = isin_op
            if not empresa_matriz:
                empresa_matriz = mapa_emp_isin.get(isin_matriz, {}).get("NombreING") or nombre_ampliacion.split(".D")[0]

            debug_info.append(
                {
                    "Archivo": archivo.name,
                    "texto_antes": texto_antes,
                    "bloque_importes": bloque_importes,
                    "importes_detectados": importes_detectados,
                    "precio_detectado": precio_ud,
                    "fecha_detectada": fecha_sql,
                }
            )

            if num_derechos <= 0 or coste_total <= 0:
                archivos_fallidos.append(
                    f"{archivo.name} (datos incompletos: {num_derechos} der., {coste_total:.2f} €)"
                )
                continue

            datos_extraidos.append(
                {
                    "Guardar": tipo_op == "Compra",
                    "Operación": tipo_op,
                    D.FECHA_COMPRA: fecha_sql,
                    D.EMPRESA: empresa_matriz.upper(),
                    D.ISIN_MATRIZ: isin_matriz.upper(),
                    D.ISIN_DERECHO: isin_op.upper(),
                    D.NOMBRE_AMPLIACION: nombre_ampliacion,
                    D.NUM_DERECHOS: int(num_derechos),
                    D.IMPORTE_OP: round(importe_op, 2),
                    D.COMISION: round(comision, 2),
                    D.GASTOS: round(gastos, 2),
                    D.COSTE_TOTAL: round(coste_total, 2),
                    D.NOTAS: f"Importado de {archivo.name}",
                }
            )

        except Exception as e:
            archivos_fallidos.append(f"{archivo.name} ({e})")
        finally:
            gc.collect()

    return datos_extraidos, archivos_no_derecho, archivos_fallidos, debug_info


### ==========================================
### 🏢 GESTOR DE EMPRESAS
### ==========================================
def mostrar_gestor_empresas():
    st.markdown("## Gestor de Empresas")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Administra el catálogo maestro de empresas, tickers, sectores y divisas de cotización.</p>",
        unsafe_allow_html=True,
    )

    try:
        supabase = get_supabase()
    except Exception as e:
        st.error(f"⚠️ Error de conexión: {e}")
        st.stop()

    def cargar_empresas():
        respuesta = supabase.table(Tablas.EMPRESAS).select("*").order("NombreING").execute()
        return pd.DataFrame(respuesta.data)

    df_empresas = cargar_empresas()
    tab1, tab2, tab3, tab4, tab5 = st.tabs(
        ["➕ Añadir", "✏️ Editar", "📋 Ver Tabla", "🔄 Importar / Exportar", "🚨 Peligro"]
    )

    with tab1:
        st.subheader("Añadir una nueva empresa")
        with st.form("form_add", clear_on_submit=True):
            col1, col2, col3 = st.columns(3)
            with col1:
                isin_add = st.text_input("ISIN (ej. US7134481081)")
                nombre_add = st.text_input("Nombre en ING")
                nombre_hac_add = st.text_input("Nombre en Hacienda")
            with col2:
                pais_add = st.text_input("País (ej. 🇺🇸 USA)")
                sector_add = st.text_input("Sector")
                subsector_add = st.text_input("Subsector")
            with col3:
                cap_add = st.text_input("Capitalización (ej. Large CAP)")
                ticker_add = st.text_input("Ticker (Google, ej. NASDAQ:PEP)")
                ticker_y_add = st.text_input("Ticker Yahoo (ej. PEP)")
                moneda_add = st.text_input("Moneda (ej. USD, EUR)")

            if st.form_submit_button("💾 Guardar Empresa", type="primary"):
                if nombre_add and isin_add:
                    nueva_empresa = {
                        "ISIN": isin_add,
                        "NombreING": nombre_add,
                        "NombreHacienda": nombre_hac_add,
                        "Pais": pais_add,
                        "Sector": sector_add,
                        "Subsector": subsector_add,
                        "Capitalizacion": cap_add,
                        "Ticker": ticker_add,
                        "TickerYahoo": ticker_y_add,
                        "MonedaCotizacion": moneda_add,
                    }
                    supabase.table(Tablas.EMPRESAS).insert(nueva_empresa).execute()
                    st.success(f"✅ ¡{nombre_add} guardada correctamente!")
                    time.sleep(1.5)
                    st.rerun()
                else:
                    st.warning("⚠️ El Nombre en ING y el ISIN son obligatorios.")

    with tab2:
        st.subheader("Editar datos de una empresa")
        if not df_empresas.empty:
            empresa_seleccionada = st.selectbox("Selecciona la empresa:", df_empresas["NombreING"].tolist())
            datos_actuales = df_empresas[df_empresas["NombreING"] == empresa_seleccionada].iloc[0]

            with st.form("form_edit"):
                col1, col2, col3 = st.columns(3)
                with col1:
                    isin_ed = st.text_input("ISIN", value=datos_actuales.get("ISIN", ""))
                    nombre_ed = st.text_input("Nombre en ING", value=datos_actuales.get("NombreING", ""))
                    nombre_hac_ed = st.text_input(
                        "Nombre Hacienda", value=datos_actuales.get("NombreHacienda", "") or ""
                    )
                with col2:
                    pais_ed = st.text_input("País", value=datos_actuales.get("Pais", "") or "")
                    sector_ed = st.text_input("Sector", value=datos_actuales.get("Sector", "") or "")
                    subsector_ed = st.text_input("Subsector", value=datos_actuales.get("Subsector", "") or "")
                with col3:
                    cap_ed = st.text_input("Capitalización", value=datos_actuales.get("Capitalizacion", "") or "")
                    ticker_ed = st.text_input("Ticker (Google)", value=datos_actuales.get("Ticker", "") or "")
                    ticker_y_ed = st.text_input("Ticker Yahoo", value=datos_actuales.get("TickerYahoo", "") or "")
                    moneda_ed = st.text_input("Moneda", value=datos_actuales.get("MonedaCotizacion", "") or "")

                if st.form_submit_button("🔄 Actualizar Cambios", type="primary"):
                    cambios = {
                        "ISIN": isin_ed,
                        "NombreING": nombre_ed,
                        "NombreHacienda": nombre_hac_ed,
                        "Pais": pais_ed,
                        "Sector": sector_ed,
                        "Subsector": subsector_ed,
                        "Capitalizacion": cap_ed,
                        "Ticker": ticker_ed,
                        "TickerYahoo": ticker_y_ed,
                        "MonedaCotizacion": moneda_ed,
                    }
                    supabase.table(Tablas.EMPRESAS).update(cambios).eq("id", str(datos_actuales["id"])).execute()
                    st.success(f"✅ ¡Datos de {nombre_ed} actualizados!")
                    time.sleep(1.5)
                    st.rerun()
        else:
            st.info("No hay empresas en la base de datos todavía.")

    with tab3:
        st.subheader("Base de Datos Actual")
        if not df_empresas.empty:
            columnas_mostrar = ["ISIN", "NombreING", "Ticker", "TickerYahoo", "Pais", "Sector", "Capitalizacion"]
            cols_existentes = [col for col in columnas_mostrar if col in df_empresas.columns]
            st.dataframe(df_empresas[cols_existentes], use_container_width=True, hide_index=True)

            st.markdown("---")
            st.write("📈 **Añadir datos del mercado en tiempo real**")
            if st.button("🔄 Cargar Cotizaciones en Vivo", type="primary"):
                if "TickerYahoo" not in df_empresas.columns:
                    st.error("Necesitas asegurar que la columna 'TickerYahoo' esté cargada desde Supabase.")
                else:
                    import yfinance as yf

                    with st.spinner("Conectando con Wall Street para descargar precios..."):
                        precios_actuales, variaciones = [], []
                        for _, row in df_empresas.iterrows():
                            ticker_bursatil = row.get("TickerYahoo", "")
                            if pd.isna(ticker_bursatil) or str(ticker_bursatil).strip() == "":
                                ticker_bursatil = row.get("Ticker", "")

                            if pd.notna(ticker_bursatil) and str(ticker_bursatil).strip() != "":
                                try:
                                    info = yf.Ticker(str(ticker_bursatil).strip()).info
                                    precio = info.get("currentPrice", info.get("regularMarketPrice", 0))
                                    moneda = info.get("currency", row.get("MonedaCotizacion", "EUR"))
                                    cierre_ant = info.get("previousClose", 0)
                                    if precio > 0:
                                        precios_actuales.append(f"{precio:.2f} {moneda}")
                                        var_pct = ((precio - cierre_ant) / cierre_ant) * 100 if cierre_ant > 0 else 0
                                        variaciones.append(f"{var_pct:+.2f}%")
                                    else:
                                        precios_actuales.append("No disp.")
                                        variaciones.append("-")
                                except Exception:
                                    precios_actuales.append("Error Ticker")
                                    variaciones.append("-")
                            else:
                                precios_actuales.append("Sin Ticker")
                                variaciones.append("-")

                        df_empresas_vivo = df_empresas.copy()
                        df_empresas_vivo["Precio Actual"] = precios_actuales
                        df_empresas_vivo["Variación Hoy"] = variaciones

                        st.success("¡Cotizaciones actualizadas al segundo!")
                        cols_finales = [
                            c
                            for c in ["NombreING", "TickerYahoo", "Precio Actual", "Variación Hoy", "Sector"]
                            if c in df_empresas_vivo.columns
                        ]
                        st.dataframe(df_empresas_vivo[cols_finales], use_container_width=True, hide_index=True)

            st.metric("Total de Empresas", len(df_empresas))
        else:
            st.write("La base de datos está vacía.")

    with tab4:
        col_imp, col_exp = st.columns(2)
        with col_exp:
            st.subheader("📤 Copia de Seguridad")
            st.write("Descarga todas tus empresas en formato Excel/CSV.")
            if not df_empresas.empty:
                columnas_export = [
                    "ISIN",
                    "NombreING",
                    "NombreHacienda",
                    "Pais",
                    "Sector",
                    "Subsector",
                    "Capitalizacion",
                    "Ticker",
                    "TickerYahoo",
                    "MonedaCotizacion",
                ]
                cols_exp_existentes = [c for c in columnas_export if c in df_empresas.columns]
                csv_export = df_empresas[cols_exp_existentes].to_csv(index=False, sep=";").encode("utf-8-sig")
                st.download_button(
                    label="⬇️ Descargar CSV", data=csv_export, file_name="BaseDatos_Empresas.csv", mime="text/csv"
                )
            else:
                st.warning("No hay datos para exportar.")

        with col_imp:
            st.subheader("📥 Carga Masiva (Anti-Duplicados)")
            st.write(
                "Sube tu CSV con tus datos. **Asegúrate de que los nombres de las columnas coincidan con la base de datos**."
            )
            archivo_csv = st.file_uploader("Sube tu archivo CSV", type=["csv"])

            if archivo_csv:
                try:
                    df_import = pd.read_csv(archivo_csv, sep=None, engine="python", encoding="utf-8-sig").fillna("")
                    st.write(f"📊 Detectadas {len(df_import)} filas:")
                    st.dataframe(df_import, use_container_width=True)

                    if st.button("🚀 Confirmar e Importar / Actualizar", type="primary"):
                        empresas_existentes = (
                            dict(zip(df_empresas["NombreING"], df_empresas["id"])) if not df_empresas.empty else {}
                        )
                        registros_preparados, nuevos, actualizados = [], 0, 0

                        for _, row in df_import.iterrows():
                            nombre = row.get("NombreING", "")
                            registro = row.to_dict()
                            registro.pop("id", None)
                            if nombre in empresas_existentes:
                                registro["id"] = int(empresas_existentes[nombre])
                                actualizados += 1
                            else:
                                nuevos += 1
                            registros_preparados.append(registro)

                        supabase.table(Tablas.EMPRESAS).upsert(registros_preparados).execute()
                        st.success(f"✅ ¡Proceso completado! {nuevos} nuevas empresas y {actualizados} actualizadas.")
                        time.sleep(3)
                        st.rerun()
                except Exception as e:
                    st.error(f"❌ Error al leer o importar. Detalles: {e}")

    with tab5:
        st.subheader("⚠️ Zona de Peligro")
        st.write("Opciones destructivas para el mantenimiento de tu base de datos.")
        with st.expander("Desplegar opciones para borrar la base de datos"):
            st.warning(
                "🚨 ¡ATENCIÓN! Si pulsas este botón, se borrarán absolutamente todos los registros de la tabla `Empresas`."
            )
            if st.button("🗑️ SÍ, BORRAR TODA LA BASE DE DATOS", type="primary"):
                try:
                    supabase.table(Tablas.EMPRESAS).delete().gt("id", 0).execute()
                    st.success("✅ ¡Base de datos vaciada por completo!")
                    time.sleep(2.5)
                    st.rerun()
                except Exception as e:
                    st.error(f"❌ Error al intentar borrar: {e}")


### ==========================================
### 🎟️ GESTOR DE DERECHOS (SCRIP DIVIDENDS Y DRIPs)
### ==========================================
def mostrar_gestor_derechos():
    st.markdown("## Gestor de Derechos, Scrip Dividends y DRIPs")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Gestiona tus compras de derechos de ING, cierra ampliaciones de capital y registra los DRIPs (Stock Dividends) desde el Informe Fiscal.</p>",
        unsafe_allow_html=True,
    )

    try:
        supabase = get_supabase()
    except Exception as e:
        st.error(f"⚠️ Error de conexión con Supabase: {e}")
        st.stop()

    mapa_emp_isin = {}
    try:
        res_emp_db = supabase.table(Tablas.EMPRESAS).select("ISIN, NombreING").order("NombreING").execute()
        df_emp_sel = pd.DataFrame(res_emp_db.data) if res_emp_db.data else pd.DataFrame()
        for r_e in res_emp_db.data or []:
            isn = str(r_e.get("ISIN") or "").strip().upper()
            nom = str(r_e.get("NombreING") or "").strip().upper()
            if isn:
                mapa_emp_isin[isn] = {"ISIN": isn, "NombreING": nom}
    except Exception:
        df_emp_sel = pd.DataFrame()

    try:
        res_der = supabase.table(Tablas.DERECHOS).select("*").order(D.CREATED_AT, desc=True).execute()
        df_der = pd.DataFrame(res_der.data) if res_der.data else pd.DataFrame()
    except Exception as e:
        st.warning(
            f"⚠️ Todavía no existe la tabla `{Tablas.DERECHOS}` en tu Supabase (o alguna columna no coincide con `schema_db.py`)."
        )
        st.info("Revisa el script SQL o los nombres definidos en `schema_db.py` y recarga esta página.")
        st.caption(f"Detalle técnico: {e}")
        st.stop()

    df_eq_info, err_eq = obtener_equivalencia_derechos()

    df_pend = df_der[df_der[D.ESTADO] == "PENDIENTE"].copy() if not df_der.empty else pd.DataFrame()
    df_cerr = df_der[df_der[D.ESTADO] == "CERRADO"].copy() if not df_der.empty else pd.DataFrame()

    capital_pendiente = pd.to_numeric(df_pend[D.COSTE_TOTAL], errors="coerce").sum() if not df_pend.empty else 0.0
    acciones_scrip_tot = pd.to_numeric(df_cerr[D.ACCIONES_OBTENIDAS], errors="coerce").sum() if not df_cerr.empty else 0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Compras Pendientes", len(df_pend))
    k2.metric("Capital en Tránsito", formatear_moneda(capital_pendiente))
    k3.metric("Ampliaciones / DRIPs Cerrados", len(df_cerr))
    k4.metric("Acciones por Scrip / DRIP", int(acciones_scrip_tot))

    st.markdown("<br>", unsafe_allow_html=True)
    tab_pdf, tab_pend, tab_drip, tab_reg, tab_hist, tab_eq, tab_opcorp = st.tabs(
        [
            "📄 Subir PDFs de Derechos (Automático)",
            "⏳ Pendientes (Cerrar y pasar a Cartera)",
            "🇬🇧 DRIP (Stock Dividend)",
            "➕ Registro Manual / Scrip Gratis",
            "📜 Histórico Completo",
            "📋 Equivalencias",
            "🔄 Ops. Corporativas",
        ]
    )

    # -------------------------------------------------------------
    # PESTAÑA 1: LECTOR AUTOMÁTICO DE PDFs DE DERECHOS
    # -------------------------------------------------------------
    with tab_pdf:
        st.subheader("Importar compras de derechos desde PDFs de ING")
        st.caption(
            "Arrastra aquí uno o varios justificantes PDF de compra de derechos (IBE.D, ACS.D, VIS.D, VID.D...). El sistema leerá todos los datos automáticamente."
        )

        archivos_der_pdf = st.file_uploader(
            "Sube tus PDFs de Derechos aquí",
            type=["pdf"],
            accept_multiple_files=True,
            key="uploader_derechos_pdf",
        )

        if archivos_der_pdf:
            firma_lote = "".join([f"{a.name}_{a.size}" for a in archivos_der_pdf])
            if st.session_state.get("der_pdf_firma") != firma_lote:
                extraidos, no_derechos, fallidos, debug_info = _leer_pdfs_derechos_ing(archivos_der_pdf, supabase)
                st.session_state["der_pdf_firma"] = firma_lote
                st.session_state["der_pdf_data"] = extraidos
                st.session_state["der_pdf_no_der"] = no_derechos
                st.session_state["der_pdf_fallos"] = fallidos
                st.session_state["der_pdf_debug"] = debug_info

            if st.session_state.get("der_pdf_no_der"):
                lista_nd = "\n".join([f"- {x}" for x in st.session_state["der_pdf_no_der"]])
                st.info(
                    f"ℹ️ **Omitidos por ser operaciones normales (no derechos):** Súbelos en *Compras y Ventas*:\n\n{lista_nd}"
                )

            if st.session_state.get("der_pdf_fallos"):
                lista_fl = "\n".join([f"- {x}" for x in st.session_state["der_pdf_fallos"]])
                st.warning(f"⚠️ **No se pudieron leer estos PDFs:**\n\n{lista_fl}")

            extraidos = st.session_state.get("der_pdf_data", [])
            if extraidos:
                df_prev = pd.DataFrame(extraidos)

                df_ventas_der = df_prev[df_prev["Operación"] == "Venta"]
                if not df_ventas_der.empty:
                    st.info(
                        "💡 Has subido también PDF(s) de **Venta de derechos**. Los dejamos desmarcados por defecto; puedes consultar aquí su importe y cantidad."
                    )

                st.markdown(
                    "##### 👀 Revisa los datos leídos (puedes editar el nombre de la ampliación o notas si quieres):"
                )
                df_editado = st.data_editor(
                    df_prev,
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Guardar": st.column_config.CheckboxColumn("Guardar", default=True),
                        "Operación": st.column_config.TextColumn("Operación", disabled=True),
                        D.FECHA_COMPRA: st.column_config.TextColumn("Fecha", disabled=True),
                        D.EMPRESA: st.column_config.TextColumn("Empresa"),
                        D.ISIN_MATRIZ: st.column_config.TextColumn("ISIN Matriz"),
                        D.ISIN_DERECHO: st.column_config.TextColumn("ISIN Derecho", disabled=True),
                        D.NOMBRE_AMPLIACION: st.column_config.TextColumn("Nombre Ampliación"),
                        D.NUM_DERECHOS: st.column_config.NumberColumn("Nº Derechos", format="%d"),
                        D.IMPORTE_OP: st.column_config.NumberColumn("Importe Op. (€)", format="%.2f €"),
                        D.COMISION: st.column_config.NumberColumn("Comisión (€)", format="%.2f €"),
                        D.GASTOS: st.column_config.NumberColumn("Gastos (€)", format="%.2f €"),
                        D.COSTE_TOTAL: st.column_config.NumberColumn("Coste Total (€)", format="%.2f €"),
                        D.NOTAS: st.column_config.TextColumn("Notas"),
                    },
                    key="editor_pdf_derechos",
                )

                df_marcado = df_editado[df_editado["Guardar"] == True]
                if not df_marcado.empty:
                    if st.button(
                        f"☁️ Guardar {len(df_marcado)} compra(s) en Bandeja Pendiente",
                        type="primary",
                        use_container_width=True,
                    ):
                        with st.spinner(f"Comprobando duplicados y guardando en {Tablas.DERECHOS}..."):
                            try:
                                res_ex = (
                                    supabase.table(Tablas.DERECHOS)
                                    .select(cols(D.FECHA_COMPRA, D.ISIN_MATRIZ, D.NUM_DERECHOS, D.COSTE_TOTAL))
                                    .execute()
                                )
                                firmas_ex = set()
                                for rd in res_ex.data or []:
                                    firmas_ex.add(
                                        f"{rd.get(D.FECHA_COMPRA)}_{rd.get(D.ISIN_MATRIZ)}_{rd.get(D.NUM_DERECHOS)}_{round(float(rd.get(D.COSTE_TOTAL) or 0), 2)}"
                                    )

                                registros_nuevos, omitidos = [], 0
                                for _, r in df_marcado.iterrows():
                                    f_sql = str(r[D.FECHA_COMPRA]).strip()
                                    isin_m = str(r[D.ISIN_MATRIZ]).strip().upper()
                                    qty = int(r[D.NUM_DERECHOS])
                                    coste = round(float(r[D.COSTE_TOTAL]), 2)
                                    firma_act = f"{f_sql}_{isin_m}_{qty}_{coste}"

                                    if firma_act in firmas_ex:
                                        omitidos += 1
                                    else:
                                        registros_nuevos.append(
                                            {
                                                D.EMPRESA: str(r[D.EMPRESA]).strip().upper(),
                                                D.ISIN_MATRIZ: isin_m,
                                                D.ISIN_DERECHO: str(r[D.ISIN_DERECHO]).strip().upper(),
                                                D.NOMBRE_AMPLIACION: str(r[D.NOMBRE_AMPLIACION]).strip(),
                                                D.ESTADO: "PENDIENTE",
                                                D.FECHA_COMPRA: f_sql,
                                                D.NUM_DERECHOS: qty,
                                                D.IMPORTE_OP: round(float(r[D.IMPORTE_OP]), 2),
                                                D.COMISION: round(float(r[D.COMISION]), 2),
                                                D.GASTOS: round(float(r[D.GASTOS]), 2),
                                                D.COSTE_TOTAL: coste,
                                                D.NOTAS: str(r[D.NOTAS]).strip(),
                                            }
                                        )
                                        firmas_ex.add(firma_act)

                                if registros_nuevos:
                                    supabase.table(Tablas.DERECHOS).insert(registros_nuevos).execute()
                                    st.success(
                                        f"✅ ¡{len(registros_nuevos)} compra(s) de derechos guardadas como PENDIENTES! (Omitidos {omitidos} duplicados)"
                                    )
                                    st.balloons()
                                    st.session_state.pop("der_pdf_firma", None)
                                    st.session_state.pop("der_pdf_data", None)
                                    time.sleep(1.5)
                                    st.rerun()
                                else:
                                    st.info(
                                        f"ℹ️ No se ha guardado nada. Los {omitidos} PDF(s) seleccionados ya estaban en `{Tablas.DERECHOS}`."
                                    )
                            except Exception as e:
                                st.error(f"❌ Error al guardar en `{Tablas.DERECHOS}`: {e}")

            if st.session_state.get("der_pdf_debug"):
                with st.expander("🔍 Depuración: ver texto leído del PDF (solo si algún dato no cuadra)"):
                    for dbg in st.session_state["der_pdf_debug"]:
                        st.markdown(f"**{dbg['Archivo']}**")
                        st.code(
                            f"Antes del ISIN : {dbg['texto_antes']}\n"
                            f"Bloque importes: {dbg['bloque_importes']}\n"
                            f"Importes       : {dbg['importes_detectados']}\n"
                            f"Precio unit.   : {dbg['precio_detectado']}\n"
                            f"Fecha ejec.    : {dbg['fecha_detectada']}",
                            language="text",
                        )

    # -------------------------------------------------------------
    # PESTAÑA 2: PENDIENTES DE CANJE (OPERACIÓN POR OPERACIÓN)
    # -------------------------------------------------------------
    with tab_pend:
        if df_pend.empty:
            st.info(
                "🎉 No tienes compras de derechos pendientes de canje. Sube tus PDFs en la primera pestaña para empezar."
            )
        else:
            df_pend_ord = df_pend.sort_values(by=[D.FECHA_COMPRA, D.ID], ascending=[True, True]).reset_index(drop=True)

            st.subheader("Compras de derechos en curso")
            cols_p = [
                c
                for c in [
                    D.ID,
                    D.FECHA_COMPRA,
                    D.EMPRESA,
                    D.ISIN_MATRIZ,
                    D.NOMBRE_AMPLIACION,
                    D.NUM_DERECHOS,
                    D.COSTE_TOTAL,
                    D.COMISION,
                    D.GASTOS,
                ]
                if c in df_pend_ord.columns
            ]
            st.dataframe(df_pend_ord[cols_p], use_container_width=True, hide_index=True)

            st.markdown("---")
            st.subheader("Cerrar Operación y Generar Movimientos en Cartera")
            st.caption(
                "Cada compra de derechos se gestiona de forma independiente con sus propios derechos gratis, proporción de canje y fecha de entrega."
            )

            opciones_ops = {}
            for _, r in df_pend_ord.iterrows():
                etiqueta = (
                    f"{r.get(D.FECHA_COMPRA, '')} · {r.get(D.EMPRESA, '')} · "
                    f"{int(r.get(D.NUM_DERECHOS) or 0)} der. · "
                    f"{formatear_moneda(float(r.get(D.COSTE_TOTAL) or 0))} "
                    f"({r.get(D.NOMBRE_AMPLIACION) or 'Sin nombre'}) [ID {int(r[D.ID])}]"
                )
                opciones_ops[etiqueta] = int(r[D.ID])

            op_seleccionada_lbl = st.selectbox(
                "🎟️ Selecciona la operación / ampliación que quieres cerrar:",
                list(opciones_ops.keys()),
            )
            id_principal = opciones_ops[op_seleccionada_lbl]
            fila_principal = df_pend_ord[df_pend_ord[D.ID] == id_principal].iloc[0]
            emp_cerrar = str(fila_principal[D.EMPRESA]).strip().upper()

            ids_seleccionados = [id_principal]
            df_otras_emp = df_pend_ord[
                (df_pend_ord[D.EMPRESA] == emp_cerrar) & (df_pend_ord[D.ID] != id_principal)
            ]
            if not df_otras_emp.empty:
                with st.expander(
                    f"🔗 ¿Compraste más derechos en otro día para esta misma ampliación de {emp_cerrar}? (Opcional)"
                ):
                    st.caption(
                        "Úsalo únicamente si hiciste varias compras parciales para la misma ampliación y fecha de entrega. Déjalo vacío para cerrar solo la operación seleccionada."
                    )
                    otras_opts = {
                        f"{r.get(D.FECHA_COMPRA, '')} · {int(r.get(D.NUM_DERECHOS) or 0)} der. · {formatear_moneda(float(r.get(D.COSTE_TOTAL) or 0))} ({r.get(D.NOMBRE_AMPLIACION) or 'Sin nombre'}) [ID {int(r[D.ID])}]": int(
                            r[D.ID]
                        )
                        for _, r in df_otras_emp.iterrows()
                    }
                    extras_lbl = st.multiselect(
                        "Añadir otra compra a este mismo cierre:",
                        list(otras_opts.keys()),
                        default=[],
                        key=f"extras_{id_principal}",
                    )
                    ids_seleccionados.extend([otras_opts[x] for x in extras_lbl])

            df_sel = df_pend_ord[df_pend_ord[D.ID].isin(ids_seleccionados)]
            isin_matriz_sel = str(fila_principal[D.ISIN_MATRIZ]).strip().upper()
            nombre_amp_sel = str(fila_principal.get(D.NOMBRE_AMPLIACION) or "").strip()
            fecha_compra_ref = str(fila_principal.get(D.FECHA_COMPRA) or "")

            tot_der_comp = int(pd.to_numeric(df_sel[D.NUM_DERECHOS], errors="coerce").fillna(0).sum())
            tot_imp_op = round(float(pd.to_numeric(df_sel[D.IMPORTE_OP], errors="coerce").fillna(0).sum()), 2)
            tot_com = round(float(pd.to_numeric(df_sel[D.COMISION], errors="coerce").fillna(0).sum()), 2)
            tot_gastos = round(float(pd.to_numeric(df_sel[D.GASTOS], errors="coerce").fillna(0).sum()), 2)
            tot_coste = round(float(pd.to_numeric(df_sel[D.COSTE_TOTAL], errors="coerce").fillna(0).sum()), 2)

            with st.container(border=True):
                titulo_res = f"**Resumen de la operación: `{emp_cerrar}` (`{isin_matriz_sel}`)**"
                if nombre_amp_sel:
                    titulo_res += f" · {nombre_amp_sel}"
                if len(ids_seleccionados) > 1:
                    titulo_res += f" *(agrupando {len(ids_seleccionados)} compras)*"
                st.markdown(titulo_res)
                s1, s2, s3 = st.columns(3)
                s1.metric("Derechos Comprados", f"{tot_der_comp:,}".replace(",", "."))
                s2.metric("Coste Total (con comisiones)", formatear_moneda(tot_coste))
                s3.metric("Comisiones + Gastos", formatear_moneda(tot_com + tot_gastos))

            try:
                fecha_default = datetime.strptime(fecha_compra_ref, "%Y-%m-%d").date()
            except Exception:
                fecha_default = datetime.now().date()

            prop_sugerida, eq_match = _buscar_equivalencia_sugerida(
                df_eq_info, emp_cerrar, fecha_compra_ref, nombre_amp_sel
            )
            prop_default = float(prop_sugerida) if prop_sugerida and prop_sugerida > 0 else 20.0
            der_gratis_default = int(eq_match.get("Derechos Gratis") or 0) if eq_match else 0

            c_f1, c_f2, c_f3 = st.columns(3)
            fecha_entrega = c_f1.date_input(
                "📅 Fecha entrega acciones (ING)",
                value=fecha_default,
                key=f"fecha_ent_{id_principal}",
            )
            der_gratis = c_f2.number_input(
                "🎁 Derechos gratis recibidos",
                min_value=0,
                value=der_gratis_default,
                step=1,
                key=f"der_gr_{id_principal}",
                help="Derechos gratuitos recibidos al inicio de esta ampliación concreta.",
            )
            prop_canje = c_f3.number_input(
                "⚖️ Proporción canje (der. por 1 acción)",
                min_value=0.01,
                value=prop_default,
                step=1.0,
                format="%.2f",
                key=f"prop_canje_{id_principal}",
                help="Número de derechos necesarios para conseguir 1 acción nueva en esta ampliación (admite decimales como 2,75).",
            )

            if eq_match is not None:
                etiq_amp = eq_match.get("Ampliación") or eq_match.get("Fecha Liberación")
                extra_gr = f" · **{der_gratis_default} derechos gratis**" if der_gratis_default > 0 else ""
                st.caption(
                    f"✨ Datos autocompletados desde tu tabla **Equivalencias**: `{eq_match['Empresa']}` · `{etiq_amp}` → **{eq_match['Equivalencia']}**{extra_gr}."
                )

            acc_gratis = int((der_gratis / prop_canje) + 1e-9)
            sobrantes_gratis = round(der_gratis - (acc_gratis * prop_canje), 4)
            if abs(sobrantes_gratis) < 1e-4:
                sobrantes_gratis = 0.0
            total_derechos = der_gratis + tot_der_comp
            total_acciones = int((total_derechos / prop_canje) + 1e-9)
            acc_redondeo = total_acciones - acc_gratis
            sobrantes_finales = round(total_derechos - (total_acciones * prop_canje), 4)
            if abs(sobrantes_finales) < 1e-4:
                sobrantes_finales = 0.0

            prop_txt = _fmt_num_derechos(prop_canje)
            sobr_gr_txt = _fmt_num_derechos(sobrantes_gratis)
            sobr_fin_txt = _fmt_num_derechos(sobrantes_finales)

            with st.container(border=True):
                st.markdown("**🧮 Cálculo automático del canje:**")
                m1, m2, m3 = st.columns(3)
                m1.metric("Acciones Gratis (0 €)", int(acc_gratis))
                m2.metric("Acciones Totales Obtenidas", int(total_acciones))
                m3.metric("Derechos Sobrantes", sobr_fin_txt)

                if der_gratis > 0:
                    st.caption(
                        f"Con **{der_gratis}** derechos gratis ({prop_txt}x1) obtienes **{acc_gratis}** acción(es) gratis y sobran **{sobr_gr_txt}** derechos. "
                        f"Al sumar tus **{tot_der_comp}** derechos comprados (**{_fmt_num_derechos(sobrantes_gratis + tot_der_comp)}** derechos), obtienes **{acc_redondeo}** acción(es) adicionales, "
                        f"lo que hace un total de **{total_acciones}** acción(es) ({acc_redondeo} + {acc_gratis})."
                    )

                if total_acciones > 0 and sobrantes_finales == 0:
                    st.success(f"✅ Cuadre exacto: **{total_acciones}** acción(es) nuevas en total y **0** derechos sobrantes.")
                elif sobrantes_finales > 0:
                    st.info(
                        f"ℹ️ Tras obtener **{total_acciones}** acción(es) en total, sobran **{sobr_fin_txt}** derechos sin canjear."
                    )

            filas_preview = []
            fecha_sql = fecha_entrega.strftime("%Y-%m-%d")
            if acc_gratis > 0:
                filas_preview.append(
                    {
                        CV.ISIN: isin_matriz_sel,
                        CV.TITULOS: float(acc_gratis),
                        CV.TIPO_OPERACION: "Suscripción Liberada (Scrip)",
                        CV.PRECIO: 0.0,
                        CV.IMPORTE_OP: 0.0,
                        CV.COMISION: 0.0,
                        CV.GASTOS: 0.0,
                        CV.TOTAL_COMISION: 0.0,
                        CV.IMPORTE_TOTAL: 0.0,
                        CV.FECHA_EJECUCION: fecha_sql,
                        CV.COMISION_CAMBIO: 0.0,
                    }
                )
            if acc_redondeo > 0:
                precio_unit = round(tot_coste / acc_redondeo, 4)
                imp_op_final = tot_imp_op if tot_imp_op > 0 else round(tot_coste - tot_com - tot_gastos, 2)
                filas_preview.append(
                    {
                        CV.ISIN: isin_matriz_sel,
                        CV.TITULOS: float(acc_redondeo),
                        CV.TIPO_OPERACION: "Compra (Derechos Scrip)",
                        CV.PRECIO: precio_unit,
                        CV.IMPORTE_OP: round(imp_op_final, 2),
                        CV.COMISION: tot_com,
                        CV.GASTOS: tot_gastos,
                        CV.TOTAL_COMISION: round(tot_com + tot_gastos, 2),
                        CV.IMPORTE_TOTAL: tot_coste,
                        CV.FECHA_EJECUCION: fecha_sql,
                        CV.COMISION_CAMBIO: 0.0,
                    }
                )

            if tot_coste > 0 and acc_redondeo == 0:
                st.warning(
                    "⚠️ Con esta proporción de canje y derechos gratis, tus derechos comprados no llegan a completar ninguna acción adicional "
                    "(el coste pagado no se imputaría a ninguna acción). Revisa los datos antes de cerrar."
                )

            if filas_preview:
                st.markdown(f"##### Vista previa exacta que se guardará en `{Tablas.COMPRA_VENTA}`:")
                st.dataframe(pd.DataFrame(filas_preview), use_container_width=True, hide_index=True)

                bloquear_cierre = tot_coste > 0 and acc_redondeo == 0
                if st.button(
                    f"✅ Cerrar operación y registrar en {Tablas.COMPRA_VENTA}",
                    type="primary",
                    use_container_width=True,
                    disabled=bloquear_cierre,
                ):
                    with st.spinner("Registrando acciones en Cartera y cerrando ampliación..."):
                        try:
                            supabase.table(Tablas.COMPRA_VENTA).insert(filas_preview).execute()
                            for idx_id in ids_seleccionados:
                                upd_payload = {
                                    D.ESTADO: "CERRADO",
                                    D.FECHA_ENTREGA: fecha_sql,
                                    D.PROPORCION_CANJE: int(round(prop_canje)),
                                }
                                if idx_id == id_principal:
                                    upd_payload.update(
                                        {
                                            D.DERECHOS_GRATIS: int(der_gratis),
                                            D.ACCIONES_GRATIS: int(acc_gratis),
                                            D.ACCIONES_REDONDEO: int(acc_redondeo),
                                            D.ACCIONES_OBTENIDAS: int(total_acciones),
                                            D.DERECHOS_VENDIDOS: 0,
                                            D.IMPORTE_VENTA_DER: 0.0,
                                        }
                                    )
                                    if abs(prop_canje - round(prop_canje)) >= 1e-4:
                                        nota_previa = str(fila_principal.get(D.NOTAS) or "").strip()
                                        extra_ratio = f"Proporción exacta: {prop_txt}x1"
                                        upd_payload[D.NOTAS] = (
                                            f"{nota_previa} | {extra_ratio}" if nota_previa else extra_ratio
                                        )
                                else:
                                    upd_payload.update({D.NOTAS: f"Consolidado en cierre con ID {id_principal}"})
                                supabase.table(Tablas.DERECHOS).update(upd_payload).eq(D.ID, idx_id).execute()

                            st.success(
                                f"🎉 ¡Ampliación de {emp_cerrar} ({fecha_sql}) cerrada! Registradas {total_acciones} acciones bajo el ISIN `{isin_matriz_sel}`."
                            )
                            st.balloons()
                            time.sleep(1.5)
                            st.rerun()
                        except Exception as e:
                            st.error(f"❌ Error al cerrar la ampliación: {e}")
            else:
                st.warning(
                    "Con la proporción de canje y los derechos actuales no se obtiene ninguna acción todavía. Revisa los datos introducidos."
                )

    # -------------------------------------------------------------
    # PESTAÑA 3: DRIP / STOCK DIVIDEND (EMPRESAS UK / INTERNACIONALES)
    # -------------------------------------------------------------
    with tab_drip:
        st.subheader("🇬🇧 DRIP / Stock Dividend (Reinversión de Dividendos UK)")
        st.caption(
            "Las reinversiones de dividendo en acciones (DRIP) aparecen en el apartado **G2** del Informe Fiscal de ING como **`STOCK DIVIDEND`**. "
            "Sube el PDF del Informe Fiscal para detectarlas automáticamente o regístralas a mano."
        )

        # 1. Importación automática desde PDF de Informe Fiscal de ING
        archivos_inf_fiscal = st.file_uploader(
            "📄 Sube el PDF del Informe Fiscal anual de ING (detecta automáticamente las filas STOCK DIVIDEND)",
            type=["pdf"],
            accept_multiple_files=True,
            key="uploader_drip_informe_fiscal",
        )

        if archivos_inf_fiscal:
            firma_drip = "".join([f"{a.name}_{a.size}" for a in archivos_inf_fiscal])
            if st.session_state.get("drip_pdf_firma") != firma_drip:
                drips_leidos, errs_drip = _leer_drips_informe_fiscal_ing(archivos_inf_fiscal, mapa_emp_isin)
                st.session_state["drip_pdf_firma"] = firma_drip
                st.session_state["drip_pdf_data"] = drips_leidos
                st.session_state["drip_pdf_errs"] = errs_drip

            for err_d in st.session_state.get("drip_pdf_errs", []):
                st.warning(f"⚠️ Error leyendo `{err_d}`")

            drips_leidos = st.session_state.get("drip_pdf_data", [])
            if drips_leidos:
                st.markdown(f"##### 👀 Se han detectado **{len(drips_leidos)}** operaciones `STOCK DIVIDEND` (DRIP):")
                df_drip_edit = st.data_editor(
                    pd.DataFrame(drips_leidos),
                    use_container_width=True,
                    hide_index=True,
                    key="editor_drip_informe_fiscal",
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

                drips_marcados = df_drip_edit[df_drip_edit["Guardar"] == True]
                if not drips_marcados.empty:
                    if st.button(
                        f"☁️ Registrar {len(drips_marcados)} DRIP(s) en Cartera (`{Tablas.COMPRA_VENTA}`) e Histórico",
                        type="primary",
                        use_container_width=True,
                        key="btn_guardar_drips_pdf",
                    ):
                        with st.spinner("Comprobando duplicados y registrando DRIPs..."):
                            try:
                                res_cv_ex = (
                                    supabase.table(Tablas.COMPRA_VENTA)
                                    .select(cols(CV.FECHA_EJECUCION, CV.ISIN, CV.TITULOS, CV.IMPORTE_TOTAL))
                                    .execute()
                                )
                                firmas_cv = {
                                    f"{r.get(CV.FECHA_EJECUCION)}_{str(r.get(CV.ISIN) or '').upper()}_{round(float(r.get(CV.TITULOS) or 0), 4)}_{round(float(r.get(CV.IMPORTE_TOTAL) or 0), 2)}"
                                    for r in (res_cv_ex.data or [])
                                }

                                nuevos_cv = []
                                nuevos_der = []
                                duplicados_drip = 0

                                for _, r in drips_marcados.iterrows():
                                    f_sql = str(r["Fecha"]).strip()
                                    emp_d = str(r["Empresa"]).strip().upper()
                                    isin_d = str(r["ISIN"]).strip().upper()
                                    tit_d = round(float(r["Titulos"] or 0.0), 4)
                                    imp_d = round(float(r["ImporteTotalEUR"] or 0.0), 2)
                                    precio_d = round(imp_d / tit_d, 4) if tit_d > 0 else 0.0
                                    notas_d = str(r.get("Notas") or "DRIP / Stock Dividend").strip()

                                    firma_act = f"{f_sql}_{isin_d}_{tit_d}_{imp_d}"
                                    if firma_act in firmas_cv:
                                        duplicados_drip += 1
                                        continue

                                    nuevos_cv.append(
                                        {
                                            CV.ISIN: isin_d,
                                            CV.TITULOS: tit_d,
                                            CV.TIPO_OPERACION: "Compra (DRIP)",
                                            CV.PRECIO: precio_d,
                                            "Divisa": "GBP" if isin_d.startswith("GB") else "EUR",
                                            "TipoCambio": 1.0,
                                            CV.IMPORTE_OP: imp_d,
                                            CV.COMISION: 0.0,
                                            CV.GASTOS: 0.0,
                                            CV.TOTAL_COMISION: 0.0,
                                            CV.IMPORTE_TOTAL: imp_d,
                                            CV.FECHA_EJECUCION: f_sql,
                                            CV.COMISION_CAMBIO: 0.0,
                                        }
                                    )
                                    nuevos_der.append(
                                        {
                                            D.EMPRESA: emp_d,
                                            D.ISIN_MATRIZ: isin_d,
                                            D.NOMBRE_AMPLIACION: f"DRIP {f_sql}",
                                            D.ESTADO: "CERRADO",
                                            D.FECHA_COMPRA: f_sql,
                                            D.FECHA_ENTREGA: f_sql,
                                            D.NUM_DERECHOS: 0,
                                            D.IMPORTE_OP: imp_d,
                                            D.COMISION: 0.0,
                                            D.GASTOS: 0.0,
                                            D.COSTE_TOTAL: imp_d,
                                            D.ACCIONES_GRATIS: 0,
                                            D.ACCIONES_REDONDEO: int(round(tit_d)),
                                            D.ACCIONES_OBTENIDAS: int(round(tit_d)),
                                            D.NOTAS: notas_d,
                                        }
                                    )
                                    firmas_cv.add(firma_act)

                                if nuevos_cv:
                                    try:
                                        supabase.table(Tablas.COMPRA_VENTA).insert(nuevos_cv).execute()
                                    except Exception as ins_err:
                                        if "Divisa" in str(ins_err) or "TipoCambio" in str(ins_err):
                                            for reg_clean in nuevos_cv:
                                                reg_clean.pop("Divisa", None)
                                                reg_clean.pop("TipoCambio", None)
                                            supabase.table(Tablas.COMPRA_VENTA).insert(nuevos_cv).execute()
                                        else:
                                            raise ins_err

                                    supabase.table(Tablas.DERECHOS).insert(nuevos_der).execute()
                                    st.success(
                                        f"🎉 ¡Registrados **{len(nuevos_cv)}** DRIP(s) en `{Tablas.COMPRA_VENTA}` e Histórico! "
                                        f"(Omitidos {duplicados_drip} duplicados)."
                                    )
                                    st.balloons()
                                    st.session_state.pop("drip_pdf_firma", None)
                                    st.session_state.pop("drip_pdf_data", None)
                                    time.sleep(1.5)
                                    st.rerun()
                                else:
                                    st.info(
                                        f"ℹ️ Todos los DRIPs seleccionados ({duplicados_drip}) ya estaban registrados en `{Tablas.COMPRA_VENTA}`."
                                    )
                            except Exception as e:
                                st.error(f"❌ Error al registrar los DRIPs: {e}")
            else:
                st.info("ℹ️ No se encontraron líneas `STOCK DIVIDEND` en el PDF subido.")

        st.markdown("---")
        # 2. Alta manual de un DRIP suelto
        with st.expander("✍️ Registrar un DRIP manualmente (sin subir PDF)", expanded=False):
            mapa_emp_drip = {}
            if not df_emp_sel.empty:
                for _, r in df_emp_sel.iterrows():
                    nom = str(r.get("NombreING", "")).strip()
                    isn = str(r.get("ISIN", "")).strip()
                    if nom and isn:
                        mapa_emp_drip[f"{nom} ({isn})"] = (nom.upper(), isn.upper())
            for nom_f, isin_f in [
                ("DIAGEO", "GB0002374006"),
                ("BRITISH AMERICAN TOBACCO", "GB0002875804"),
                ("UNILEVER PLC", "GB00BVZK7T90"),
            ]:
                if not any(v[1] == isin_f for v in mapa_emp_drip.values()):
                    mapa_emp_drip[f"{nom_f} ({isin_f})"] = (nom_f, isin_f)

            with st.form("form_manual_drip", clear_on_submit=True):
                cd1, cd2 = st.columns(2)
                sel_emp_drip = cd1.selectbox("🏢 Empresa", sorted(list(mapa_emp_drip.keys())))
                fecha_drip_m = cd2.date_input("📅 Fecha operación (Informe Fiscal)", value=datetime.now().date())
                tit_drip_m = cd1.number_input("📈 Nº de títulos recibidos", min_value=0.0001, value=1.0, step=1.0, format="%.4f")
                imp_drip_m = cd2.number_input("💶 Importe total (€)", min_value=0.0, value=0.0, step=0.01, format="%.2f")
                notas_drip_m = st.text_input("📝 Notas (opcional)", value="DRIP / Stock Dividend")

                if st.form_submit_button("💾 Guardar DRIP en Cartera e Histórico", type="primary"):
                    nom_d, isin_d = mapa_emp_drip[sel_emp_drip]
                    f_sql = fecha_drip_m.strftime("%Y-%m-%d")
                    imp_val = round(float(imp_drip_m), 2)
                    tit_val = round(float(tit_drip_m), 4)
                    precio_u = round(imp_val / tit_val, 4) if tit_val > 0 else 0.0

                    reg_cv = {
                        CV.ISIN: isin_d,
                        CV.TITULOS: tit_val,
                        CV.TIPO_OPERACION: "Compra (DRIP)",
                        CV.PRECIO: precio_u,
                        "Divisa": "GBP" if isin_d.startswith("GB") else "EUR",
                        "TipoCambio": 1.0,
                        CV.IMPORTE_OP: imp_val,
                        CV.COMISION: 0.0,
                        CV.GASTOS: 0.0,
                        CV.TOTAL_COMISION: 0.0,
                        CV.IMPORTE_TOTAL: imp_val,
                        CV.FECHA_EJECUCION: f_sql,
                        CV.COMISION_CAMBIO: 0.0,
                    }
                    try:
                        supabase.table(Tablas.COMPRA_VENTA).insert(reg_cv).execute()
                    except Exception as ins_err:
                        if "Divisa" in str(ins_err) or "TipoCambio" in str(ins_err):
                            reg_cv.pop("Divisa", None)
                            reg_cv.pop("TipoCambio", None)
                            supabase.table(Tablas.COMPRA_VENTA).insert(reg_cv).execute()
                        else:
                            raise ins_err

                    supabase.table(Tablas.DERECHOS).insert(
                        {
                            D.EMPRESA: nom_d,
                            D.ISIN_MATRIZ: isin_d,
                            D.NOMBRE_AMPLIACION: f"DRIP {f_sql}",
                            D.ESTADO: "CERRADO",
                            D.FECHA_COMPRA: f_sql,
                            D.FECHA_ENTREGA: f_sql,
                            D.NUM_DERECHOS: 0,
                            D.IMPORTE_OP: imp_val,
                            D.COMISION: 0.0,
                            D.GASTOS: 0.0,
                            D.COSTE_TOTAL: imp_val,
                            D.ACCIONES_GRATIS: 0,
                            D.ACCIONES_REDONDEO: int(round(tit_val)),
                            D.ACCIONES_OBTENIDAS: int(round(tit_val)),
                            D.NOTAS: notas_drip_m.strip(),
                        }
                    ).execute()
                    st.success(f"🎉 ¡DRIP de {nom_d} ({tit_val:g} acc. por {formatear_moneda(imp_val)}) registrado!")
                    st.balloons()
                    time.sleep(1.2)
                    st.rerun()

    # -------------------------------------------------------------
    # PESTAÑA 4: REGISTRO MANUAL / SCRIP 100% LIBERADO
    # -------------------------------------------------------------
    with tab_reg:
        modo_reg = st.radio(
            "¿Qué quieres registrar?",
            [
                "🎁 Scrip 100% Liberado (Acciones gratis a 0 € sin comprar derechos)",
                "🎟️ Compra de derechos manual (sin PDF)",
            ],
            horizontal=True,
        )

        mapa_emp_opciones = {}
        if not df_emp_sel.empty:
            for _, r in df_emp_sel.iterrows():
                nom = str(r.get("NombreING", "")).strip()
                isn = str(r.get("ISIN", "")).strip()
                if nom and isn:
                    mapa_emp_opciones[f"{nom} ({isn})"] = (nom.upper(), isn.upper())
        for nom_f, isin_f in [
            ("IBERDROLA", "ES0144580Y14"),
            ("ACS", "ES0167050915"),
            ("VISCOFAN", "ES0184262212"),
            ("VIDRALA", "ES0183746314"),
        ]:
            etq = f"{nom_f} ({isin_f})"
            if not any(v[1] == isin_f for v in mapa_emp_opciones.values()):
                mapa_emp_opciones[etq] = (nom_f, isin_f)

        lista_emp_keys = sorted(list(mapa_emp_opciones.keys()))

        if modo_reg.startswith("🎟️"):
            st.subheader("Registrar compra de derechos manualmente (Estado: PENDIENTE)")
            with st.form("form_manual_derechos", clear_on_submit=True):
                c1, c2 = st.columns(2)
                sel_emp = c1.selectbox("🏢 Empresa matriz", lista_emp_keys)
                ampliacion_m = c2.text_input("🏷️ Nombre de la ampliación", value=f"Ampliación {datetime.now().year}")
                fecha_c = c1.date_input("📅 Fecha compra derechos", value=datetime.now().date())
                der_comp_m = c2.number_input("🎟️ Nº de derechos comprados", min_value=1, value=10, step=1)
                imp_op_m = c1.number_input(
                    "💶 Importe derechos sin comisiones (€)", min_value=0.0, step=0.01, format="%.2f"
                )
                com_m = c2.number_input("🏦 Comisión ING (€)", min_value=0.0, step=0.01, format="%.2f")
                gastos_m = c1.number_input("📑 Gastos bolsa / impuestos (€)", min_value=0.0, step=0.01, format="%.2f")
                isin_der_m = c2.text_input("🆔 ISIN del derecho (opcional, ej. ES06...)", value="")
                notas_m = st.text_input("📝 Notas (opcional)")

                if st.form_submit_button("💾 Guardar en Bandeja Pendiente", type="primary"):
                    nom_sel, isin_sel = mapa_emp_opciones[sel_emp]
                    coste_tot_m = round(imp_op_m + com_m + gastos_m, 2)
                    supabase.table(Tablas.DERECHOS).insert(
                        {
                            D.EMPRESA: nom_sel,
                            D.ISIN_MATRIZ: isin_sel,
                            D.ISIN_DERECHO: isin_der_m.strip().upper(),
                            D.NOMBRE_AMPLIACION: ampliacion_m.strip(),
                            D.ESTADO: "PENDIENTE",
                            D.FECHA_COMPRA: fecha_c.strftime("%Y-%m-%d"),
                            D.NUM_DERECHOS: int(der_comp_m),
                            D.IMPORTE_OP: round(float(imp_op_m), 2),
                            D.COMISION: round(float(com_m), 2),
                            D.GASTOS: round(float(gastos_m), 2),
                            D.COSTE_TOTAL: coste_tot_m,
                            D.NOTAS: notas_m.strip(),
                        }
                    ).execute()
                    st.success(f"✅ Compra de {der_comp_m} derechos de {nom_sel} guardada como PENDIENTE.")
                    time.sleep(1.2)
                    st.rerun()
        else:
            st.subheader("Registrar Scrip 100% Liberado (Acciones gratis directo a Cartera)")
            st.caption("Ideal cuando no compraste derechos y simplemente recibiste acciones nuevas gratis en ING.")
            with st.form("form_scrip_gratis", clear_on_submit=True):
                c1, c2 = st.columns(2)
                sel_emp_g = c1.selectbox("🏢 Empresa matriz", lista_emp_keys)
                ampliacion_g = c2.text_input(
                    "🏷️ Nombre de la ampliación", value=f"Ampliación Liberada {datetime.now().year}"
                )
                fecha_ent_g = c1.date_input("📅 Fecha entrega acciones (ING)", value=datetime.now().date())
                acc_g = c2.number_input("🎁 Acciones recibidas (a 0,00 €)", min_value=1, value=1, step=1)
                der_g = c1.number_input("🎟️ Derechos gratuitos usados (opcional)", min_value=0, value=0, step=1)
                prop_g = c2.number_input("⚖️ Proporción del canje (opcional)", min_value=0, value=0, step=1)

                if st.form_submit_button("✅ Registrar en Cartera y Histórico", type="primary"):
                    nom_sel, isin_sel = mapa_emp_opciones[sel_emp_g]
                    f_sql = fecha_ent_g.strftime("%Y-%m-%d")

                    supabase.table(Tablas.COMPRA_VENTA).insert(
                        {
                            CV.ISIN: isin_sel,
                            CV.TITULOS: float(acc_g),
                            CV.TIPO_OPERACION: "Suscripción Liberada (Scrip)",
                            CV.PRECIO: 0.0,
                            CV.IMPORTE_OP: 0.0,
                            CV.COMISION: 0.0,
                            CV.GASTOS: 0.0,
                            CV.TOTAL_COMISION: 0.0,
                            CV.IMPORTE_TOTAL: 0.0,
                            CV.FECHA_EJECUCION: f_sql,
                            CV.COMISION_CAMBIO: 0.0,
                        }
                    ).execute()

                    supabase.table(Tablas.DERECHOS).insert(
                        {
                            D.EMPRESA: nom_sel,
                            D.ISIN_MATRIZ: isin_sel,
                            D.NOMBRE_AMPLIACION: ampliacion_g.strip(),
                            D.ESTADO: "CERRADO",
                            D.PROPORCION_CANJE: int(prop_g),
                            D.DERECHOS_GRATIS: int(der_g),
                            D.NUM_DERECHOS: 0,
                            D.COSTE_TOTAL: 0.0,
                            D.ACCIONES_GRATIS: int(acc_g),
                            D.ACCIONES_REDONDEO: 0,
                            D.ACCIONES_OBTENIDAS: int(acc_g),
                            D.FECHA_ENTREGA: f_sql,
                            D.NOTAS: "Scrip 100% liberado sin compra de derechos",
                        }
                    ).execute()

                    st.success(f"🎉 ¡{acc_g} acciones liberadas de {nom_sel} añadidas a `{Tablas.COMPRA_VENTA}` a 0,00 €!")
                    st.balloons()
                    time.sleep(1.2)
                    st.rerun()

    # -------------------------------------------------------------
    # PESTAÑA 5: HISTÓRICO Y BORRADO
    # -------------------------------------------------------------
    with tab_hist:
        if df_der.empty:
            st.info(f"Todavía no hay historial en `{Tablas.DERECHOS}`.")
        else:
            filtro_est = st.selectbox("Filtrar por estado:", ["Todos", "PENDIENTE", "CERRADO"])
            df_h = df_der if filtro_est == "Todos" else df_der[df_der[D.ESTADO] == filtro_est]
            cols_h = [
                c
                for c in [
                    D.ID,
                    D.ESTADO,
                    D.EMPRESA,
                    D.ISIN_MATRIZ,
                    D.NOMBRE_AMPLIACION,
                    D.FECHA_COMPRA,
                    D.NUM_DERECHOS,
                    D.COSTE_TOTAL,
                    D.ACCIONES_GRATIS,
                    D.ACCIONES_REDONDEO,
                    D.ACCIONES_OBTENIDAS,
                    D.FECHA_ENTREGA,
                    D.NOTAS,
                ]
                if c in df_h.columns
            ]
            st.dataframe(df_h[cols_h], use_container_width=True, hide_index=True)

            st.markdown("---")
            with st.expander(f"🗑️ Eliminar un registro erróneo de {Tablas.DERECHOS}"):
                st.caption(f"Si borras un registro ya CERRADO aquí, recuerda revisar también `{Tablas.COMPRA_VENTA}`.")
                opts_del = [
                    f"ID {int(r[D.ID])} | {r[D.ESTADO]} | {r[D.EMPRESA]} | {r.get(D.NOMBRE_AMPLIACION) or ''} | {formatear_moneda(float(r.get(D.COSTE_TOTAL) or 0))}"
                    for _, r in df_der.iterrows()
                ]
                sel_del_d = st.selectbox("Selecciona registro a eliminar:", opts_del)
                if st.button("❌ Borrar registro de derechos"):
                    id_borrar = int(sel_del_d.split(" | ")[0].replace("ID ", ""))
                    supabase.table(Tablas.DERECHOS).delete().eq(D.ID, id_borrar).execute()
                    st.success("🗑️ Registro eliminado.")
                    time.sleep(1)
                    st.rerun()

    # -------------------------------------------------------------
    # PESTAÑA 6: TABLA DE EQUIVALENCIAS DE DERECHOS (CONSULTA Y EDICIÓN)
    # -------------------------------------------------------------
    with tab_eq:
        st.subheader("Tabla de Equivalencia de Derechos (Referencia)")
        st.caption(
            "Consulta, añade o modifica tus equivalencias y derechos gratis recibidos por empresa. El sistema los usará para autocompletar al cerrar ampliaciones."
        )

        if err_eq:
            st.warning(
                f"⚠️ Todavía no existe la tabla `{Tablas.EQUIVALENCIA_DERECHOS}` en tu Supabase (o falta alguna columna)."
            )
            st.info(
                "Ejecuta el script `cargar_equivalencia_derechos.sql` en el SQL Editor de Supabase y recarga esta página."
            )
            st.caption(f"Detalle técnico: {err_eq}")
        else:
            set_emps = set()
            if not df_emp_sel.empty and E.NOMBRE_ING in df_emp_sel.columns:
                set_emps.update(
                    str(x).strip().upper() for x in df_emp_sel[E.NOMBRE_ING].dropna() if str(x).strip()
                )
            if not df_eq_info.empty:
                set_emps.update(
                    str(x).strip().upper() for x in df_eq_info["Empresa"].dropna() if str(x).strip()
                )
            empresas_catalogo = sorted(set_emps) if set_emps else ["IBERDROLA", "ACS", "VISCOFAN", "VIDRALA"]

            if not df_eq_info.empty:
                f_eq1, f_eq2, f_eq3 = st.columns([1.4, 1, 1.6])
                emps_disp = ["Todas"] + sorted(df_eq_info["Empresa"].dropna().unique().tolist())
                anios_disp = ["Todos"] + sorted(df_eq_info["Año"].dropna().unique().tolist(), reverse=True)
                sel_emp_eq = f_eq1.selectbox("🏢 Filtrar por empresa", emps_disp, key="eq_filtro_emp")
                sel_anio_eq = f_eq2.selectbox("📅 Filtrar por año", anios_disp, key="eq_filtro_anio")
                txt_busq_eq = f_eq3.text_input(
                    "🔍 Buscar ampliación o notas", placeholder="Ej. VID.D, 10.26, 2025...", key="eq_busq"
                )

                df_eq_f = df_eq_info.copy()
                if sel_emp_eq != "Todas":
                    df_eq_f = df_eq_f[df_eq_f["Empresa"] == sel_emp_eq]
                if sel_anio_eq != "Todos":
                    df_eq_f = df_eq_f[df_eq_f["Año"] == sel_anio_eq]
                if txt_busq_eq.strip():
                    q = txt_busq_eq.strip().lower()
                    df_eq_f = df_eq_f[
                        df_eq_f["Ampliación"].astype(str).str.lower().str.contains(q, na=False)
                        | df_eq_f["Notas"].astype(str).str.lower().str.contains(q, na=False)
                        | df_eq_f["Empresa"].astype(str).str.lower().str.contains(q, na=False)
                    ]

                cols_eq_ver = [
                    "Fecha Liberación",
                    "Empresa",
                    "Ampliación",
                    "Derechos Gratis",
                    "Equivalencia",
                    "Derechos / 1 Acción",
                    "Notas",
                ]
                st.dataframe(
                    df_eq_f[cols_eq_ver],
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Derechos Gratis": st.column_config.NumberColumn("Derechos Gratis", format="%d"),
                        "Derechos / 1 Acción": st.column_config.NumberColumn("Ratio", format="%.2f"),
                    },
                )

                col_dl, col_cnt = st.columns([1.5, 2.5])
                with col_dl:
                    csv_eq = df_eq_f[cols_eq_ver].to_csv(index=False, sep=";").encode("utf-8-sig")
                    st.download_button(
                        label="⬇️ Descargar Equivalencias (CSV)",
                        data=csv_eq,
                        file_name="Equivalencia_Derechos.csv",
                        mime="text/csv",
                        use_container_width=True,
                    )
                with col_cnt:
                    st.caption(f"Mostrando **{len(df_eq_f)}** de **{len(df_eq_info)}** ampliaciones registradas.")
            else:
                st.info("Todavía no hay registros en esta tabla. Añade el primero justo debajo o ejecuta el SQL de carga.")

            st.markdown("---")

            with st.expander("➕ Añadir nueva equivalencia de derechos", expanded=df_eq_info.empty):
                with st.form("form_add_equivalencia", clear_on_submit=True):
                    c1, c2, c3, c4 = st.columns([1, 1.3, 0.9, 1])
                    f_lib = c1.date_input("📅 Fecha liberación", value=datetime.now().date())
                    opciones_emp_form = empresas_catalogo + ["➕ Otra empresa (escribir abajo)"]
                    emp_sel = c2.selectbox("🏢 Empresa", opciones_emp_form)
                    der_gr_add = c3.number_input("🎁 Derechos gratis", min_value=0, value=0, step=1)
                    der_acc = c4.number_input(
                        "⚖️ Derechos / 1 acción",
                        min_value=0.01,
                        value=20.0,
                        step=1.0,
                        format="%.2f",
                        help="Ejemplo: 58 para 58x1, o 2.75 para 11 derechos = 4 acciones.",
                    )

                    c5, c6, c7 = st.columns([1.1, 1.2, 1.7])
                    amp_add = c5.text_input("🏷️ Ampliación", placeholder="Ej. VID.D 10.26")
                    emp_manual = c6.text_input(
                        "✏️ Empresa manual (solo si 'Otra')",
                        placeholder="Ej. FERROVIAL",
                    )
                    notas_eq = c7.text_input("📝 Notas (opcional)", placeholder="Ej. 100 der. totales -> 5 acc.")

                    if st.form_submit_button("💾 Guardar equivalencia", type="primary", use_container_width=True):
                        empresa_final = (
                            emp_manual.strip().upper()
                            if emp_sel == "➕ Otra empresa (escribir abajo)"
                            else emp_sel.strip().upper()
                        )
                        if not empresa_final:
                            st.warning("⚠️ Indica el nombre de la empresa.")
                        else:
                            try:
                                valor_ratio = (
                                    int(round(der_acc))
                                    if abs(der_acc - round(der_acc)) < 1e-6
                                    else round(float(der_acc), 4)
                                )
                                supabase.table(Tablas.EQUIVALENCIA_DERECHOS).insert(
                                    {
                                        EQ.FECHA_LIBERACION: f_lib.strftime("%Y-%m-%d"),
                                        EQ.EMPRESA: empresa_final,
                                        EQ.NOMBRE_AMPLIACION: amp_add.strip(),
                                        EQ.DERECHOS_GRATIS: int(der_gr_add),
                                        EQ.DERECHOS_POR_ACCION: valor_ratio,
                                        EQ.NOTAS: notas_eq.strip(),
                                    }
                                ).execute()
                                st.success(
                                    f"✅ Guardado: **{empresa_final}** ({f_lib.strftime('%Y-%m-%d')}) · **{int(der_gr_add)} der. gratis** → **{_fmt_num_derechos(der_acc)} derechos = 1 acción**."
                                )
                                time.sleep(1)
                                st.rerun()
                            except Exception as e:
                                st.error(f"❌ Error al guardar en `{Tablas.EQUIVALENCIA_DERECHOS}`: {e}")

            if not df_eq_info.empty:
                with st.expander("✏️ Editar o eliminar un registro"):
                    opts_eq_edit = {}
                    for _, r in df_eq_info.iterrows():
                        amp_lbl = f" · {r['Ampliación']}" if r.get("Ampliación") else ""
                        gr_lbl = f" · {int(r.get('Derechos Gratis') or 0)} gratis"
                        lbl = f"ID {int(r['ID'])} | {r['Fecha Liberación']} | {r['Empresa']}{amp_lbl}{gr_lbl} | {r['Equivalencia']}"
                        opts_eq_edit[lbl] = int(r["ID"])

                    sel_lbl_ed = st.selectbox("Selecciona registro:", list(opts_eq_edit.keys()), key="sel_eq_edit")
                    id_ed = opts_eq_edit[sel_lbl_ed]
                    fila_ed = df_eq_info[df_eq_info["ID"] == id_ed].iloc[0]

                    try:
                        f_ed_def = datetime.strptime(str(fila_ed["Fecha Liberación"]), "%Y-%m-%d").date()
                    except Exception:
                        f_ed_def = datetime.now().date()

                    with st.form("form_edit_equivalencia"):
                        ce1, ce2, ce3, ce4 = st.columns([1, 1.3, 0.9, 1])
                        ed_fecha = ce1.date_input("📅 Fecha liberación", value=f_ed_def)
                        ed_emp = ce2.text_input("🏢 Empresa", value=str(fila_ed["Empresa"]))
                        ed_der_gr = ce3.number_input(
                            "🎁 Derechos gratis",
                            min_value=0,
                            value=int(fila_ed.get("Derechos Gratis") or 0),
                            step=1,
                        )
                        ed_der = ce4.number_input(
                            "⚖️ Derechos / 1 acción",
                            min_value=0.01,
                            value=max(0.01, float(fila_ed["Derechos / 1 Acción"])),
                            step=1.0,
                            format="%.2f",
                        )

                        ce5, ce6 = st.columns([1.2, 2.2])
                        ed_amp = ce5.text_input("🏷️ Ampliación", value=str(fila_ed.get("Ampliación") or ""))
                        ed_notas = ce6.text_input("📝 Notas", value=str(fila_ed["Notas"]))

                        b1, b2 = st.columns(2)
                        guardar_ed = b1.form_submit_button("🔄 Actualizar registro", type="primary", use_container_width=True)
                        borrar_ed = b2.form_submit_button("🗑️ Eliminar registro", use_container_width=True)

                        if guardar_ed:
                            try:
                                valor_ratio_ed = (
                                    int(round(ed_der))
                                    if abs(ed_der - round(ed_der)) < 1e-6
                                    else round(float(ed_der), 4)
                                )
                                supabase.table(Tablas.EQUIVALENCIA_DERECHOS).update(
                                    {
                                        EQ.FECHA_LIBERACION: ed_fecha.strftime("%Y-%m-%d"),
                                        EQ.EMPRESA: ed_emp.strip().upper(),
                                        EQ.NOMBRE_AMPLIACION: ed_amp.strip(),
                                        EQ.DERECHOS_GRATIS: int(ed_der_gr),
                                        EQ.DERECHOS_POR_ACCION: valor_ratio_ed,
                                        EQ.NOTAS: ed_notas.strip(),
                                    }
                                ).eq(EQ.ID, id_ed).execute()
                                st.success("✅ Registro actualizado.")
                                time.sleep(1)
                                st.rerun()
                            except Exception as e:
                                st.error(f"❌ Error al actualizar: {e}")

                        if borrar_ed:
                            try:
                                supabase.table(Tablas.EQUIVALENCIA_DERECHOS).delete().eq(EQ.ID, id_ed).execute()
                                st.success("🗑️ Registro eliminado.")
                                time.sleep(1)
                                st.rerun()
                            except Exception as e:
                                st.error(f"❌ Error al eliminar: {e}")

    # -------------------------------------------------------------
    # PESTAÑA 7: OPERACIONES CORPORATIVAS (SPLIT, CONTRASPLIT, CANJE, SPINOFF)
    # -------------------------------------------------------------
    with tab_opcorp:
        st.subheader("🔄 Operaciones Corporativas (Splits, Contrasplits, Canjes y Spin-offs)")
        st.caption(
            "Registra aquí tus splits (ej. 1→4), contrasplits (ej. Mondi 10:11), canjes de ISIN o spin-offs "
            "(ej. 3M → Solventum). El motor FIFO de **Mi Cartera** los aplicará automáticamente sin alterar `MovimientosCompraVenta`."
        )

        try:
            res_oc = (
                supabase.table(Tablas.OPERACIONES_CORP)
                .select("*")
                .order(OC.FECHA_EFECTIVA, desc=True)
                .execute()
            )
            df_oc = pd.DataFrame(res_oc.data) if res_oc.data else pd.DataFrame()
        except Exception as e:
            st.warning(f"⚠️ No se pudo leer la tabla `{Tablas.OPERACIONES_CORP}` en Supabase.")
            st.caption(f"Detalle técnico: {e}")
            df_oc = None

        if df_oc is not None:
            # 1) Listado actual
            if df_oc.empty:
                st.info("Todavía no hay operaciones corporativas registradas.")
            else:
                cols_oc_ver = [
                    c
                    for c in [
                        OC.ID,
                        OC.FECHA_EFECTIVA,
                        OC.TIPO,
                        OC.EMPRESA,
                        OC.ISIN_ORIGEN,
                        OC.ISIN_DESTINO,
                        OC.RATIO_NUEVO,
                        OC.RATIO_ANTIGUO,
                        OC.PCT_COSTE,
                        OC.NOTAS,
                    ]
                    if c in df_oc.columns
                ]
                st.dataframe(df_oc[cols_oc_ver], use_container_width=True, hide_index=True)

            st.markdown("---")

            # 2) Formulario para añadir nueva operación corporativa
            with st.expander("➕ Añadir nueva Operación Corporativa", expanded=df_oc.empty):
                with st.form("form_add_op_corp", clear_on_submit=True):
                    oc1, oc2, oc3 = st.columns([1.1, 1.1, 1.8])
                    f_ef_oc = oc1.date_input("📅 Fecha efectiva", value=datetime.now().date())
                    tipo_oc = oc2.selectbox(
                        "🏷️ Tipo",
                        options=["SPINOFF", "SPLIT", "CONTRASPLIT", "CANJE"],
                        help="Usa SPINOFF para escisiones (3M → Solventum, Unilever → Magnum), SPLIT/CONTRASPLIT para multiplicar/agrupar acciones y CANJE para cambios de ISIN.",
                    )
                    emp_oc = oc3.text_input("🏢 Empresa (origen)", placeholder="Ej. 3M COMPANY, MONDI PLC...")

                    oc4, oc5 = st.columns(2)
                    isin_ori_oc = oc4.text_input("🆔 ISIN Origen", placeholder="Ej. US88579Y1010")
                    isin_dst_oc = oc5.text_input(
                        "🆔 ISIN Destino (si es el mismo, déjalo igual)",
                        placeholder="Ej. US83444M1018 (Solventum)",
                    )

                    oc6, oc7, oc8 = st.columns(3)
                    r_nuevo_oc = oc6.number_input(
                        "⚖️ Ratio Nuevo (recibes)",
                        min_value=0.0001,
                        value=1.0,
                        step=1.0,
                        format="%.4f",
                    )
                    r_ant_oc = oc7.number_input(
                        "⚖️ Ratio Antiguo (por cada)",
                        min_value=0.0001,
                        value=4.0,
                        step=1.0,
                        format="%.4f",
                    )
                    pct_coste_oc = oc8.number_input(
                        "💯 % Coste traspasado",
                        min_value=0.0,
                        max_value=100.0,
                        value=100.0,
                        step=0.1,
                        format="%.3f",
                        help="100% para SPLIT/CONTRASPLIT/CANJE. En un SPINOFF pon el % fiscal que se lleva la nueva empresa (ej. ~9.5% en Solventum).",
                    )

                    notas_oc = st.text_input("📝 Notas (opcional)", placeholder="Ej. Spin-off 1 Solventum por cada 4 3M")

                    if st.form_submit_button("💾 Guardar Operación Corporativa", type="primary", use_container_width=True):
                        if not emp_oc.strip() or not isin_ori_oc.strip():
                            st.warning("⚠️ El nombre de la empresa y el ISIN de origen son obligatorios.")
                        else:
                            try:
                                isin_ori_limp = isin_ori_oc.strip().upper()
                                isin_dst_limp = isin_dst_oc.strip().upper() or isin_ori_limp
                                supabase.table(Tablas.OPERACIONES_CORP).insert(
                                    {
                                        OC.FECHA_EFECTIVA: f_ef_oc.strftime("%Y-%m-%d"),
                                        OC.TIPO: tipo_oc,
                                        OC.EMPRESA: emp_oc.strip().upper(),
                                        OC.ISIN_ORIGEN: isin_ori_limp,
                                        OC.ISIN_DESTINO: isin_dst_limp,
                                        OC.RATIO_NUEVO: float(r_nuevo_oc),
                                        OC.RATIO_ANTIGUO: float(r_ant_oc),
                                        OC.PCT_COSTE: float(pct_coste_oc),
                                        OC.NOTAS: notas_oc.strip(),
                                    }
                                ).execute()
                                st.success(f"✅ Operación corporativa **{tipo_oc}** de **{emp_oc.strip().upper()}** guardada.")
                                time.sleep(1.2)
                                st.rerun()
                            except Exception as e:
                                st.error(f"❌ Error al guardar en `{Tablas.OPERACIONES_CORP}`: {e}")

            # 3) Eliminar un registro existente
            if not df_oc.empty:
                with st.expander("🗑️ Eliminar una operación corporativa"):
                    opts_oc_del = [
                        f"ID {int(r[OC.ID])} | {r[OC.FECHA_EFECTIVA]} | {r[OC.TIPO]} | {r[OC.EMPRESA]} ({r[OC.ISIN_ORIGEN]} → {r[OC.ISIN_DESTINO]})"
                        for _, r in df_oc.iterrows()
                    ]
                    sel_oc_del = st.selectbox("Selecciona registro a eliminar:", opts_oc_del, key="sel_oc_del")
                    if st.button("❌ Borrar operación corporativa", key="btn_del_oc"):
                        id_oc_del = int(sel_oc_del.split(" | ")[0].replace("ID ", ""))
                        try:
                            supabase.table(Tablas.OPERACIONES_CORP).delete().eq(OC.ID, id_oc_del).execute()
                            st.success("🗑️ Operación corporativa eliminada.")
                            time.sleep(1)
                            st.rerun()
                        except Exception as e:
                            st.error(f"❌ Error al eliminar: {e}")


### ==========================================
### ✍️ GESTOR MANUAL DE MOVIMIENTOS
### ==========================================
def mostrar_gestor_manual():
    st.markdown("## Gestor Manual de Dividendos")
    st.markdown(
        "<p style='color: #8FA3C2; margin-top:-10px;'>Gestiona tus dividendos manualmente. Selecciona un año para filtrar la vista y los totales.</p>",
        unsafe_allow_html=True,
    )

    try:
        supabase = get_supabase()
        res_all = supabase.table(Tablas.DIVIDENDOS).select("ejercicio_fiscal").execute()

        if res_all.data:
            años_disponibles = sorted(
                list({row["ejercicio_fiscal"] for row in res_all.data if row["ejercicio_fiscal"]}),
                reverse=True,
            )
        else:
            años_disponibles = [datetime.now().year]

        col_f1, _ = st.columns([1, 2])
        año_seleccionado = col_f1.selectbox("📅 Filtrar por Año Fiscal:", ["Todos"] + años_disponibles)

        query = supabase.table(Tablas.DIVIDENDOS).select("*").order("fecha", desc=True)
        if año_seleccionado != "Todos":
            query = query.eq("ejercicio_fiscal", año_seleccionado)

        res = query.execute()
        df_movs = pd.DataFrame(res.data) if res.data else pd.DataFrame()
        st.markdown("---")

        tab1, tab2, tab3, tab4 = st.tabs(["👀 Ver Datos", "➕ Añadir", "✏️ Editar", "🗑️ Borrar"])

        with tab1:
            st.subheader(f"Movimientos registrados: {año_seleccionado}")
            if not df_movs.empty:
                cols_orden = [
                    "id",
                    "fecha",
                    "empresa",
                    "concepto",
                    "pais",
                    "isin",
                    "bruto_ing",
                    "ret_origen_ing",
                    "ret_destino_ing",
                    "neto_ing",
                    "Bruto_Extranjero",
                    "Recupera_ret_origen",
                    "ejercicio_fiscal",
                ]
                df_display = df_movs[[c for c in cols_orden if c in df_movs.columns]].copy()

                f1, f2 = st.columns(2)
                for columna, etiqueta, caja in (("empresa", "🏢 Empresa", f1), ("pais", "🌍 País", f2)):
                    if columna in df_display.columns:
                        valores = df_display[columna].fillna("").astype(str).str.strip()
                        elegidos = caja.multiselect(
                            etiqueta,
                            sorted(v for v in valores.unique() if v),
                            placeholder="Todos",
                            key=f"filtro_div_{columna}",
                        )
                        if elegidos:
                            df_display = df_display[valores.isin(elegidos)]

                st.caption(f"Mostrando {len(df_display)} de {len(df_movs)} movimientos.")

                fila_totales = {col: "" for col in df_display.columns}
                fila_totales["fecha"] = "TOTALES"
                for col in [
                    "bruto_ing",
                    "ret_origen_ing",
                    "ret_destino_ing",
                    "neto_ing",
                    "Bruto_Extranjero",
                    "Recupera_ret_origen",
                ]:
                    if col in df_display.columns:
                        fila_totales[col] = round(pd.to_numeric(df_display[col], errors="coerce").sum(), 2)

                df_final = pd.concat([df_display, pd.DataFrame([fila_totales])], ignore_index=True)
                st.dataframe(df_final, use_container_width=True, hide_index=True)
            else:
                st.info(f"ℹ️ No hay datos para el año {año_seleccionado}.")

        with tab2:
            st.subheader("➕ Añadir Nuevo Movimiento")
            with st.form("form_add_movimiento", clear_on_submit=True):
                col1, col2 = st.columns(2)
                f_fecha = col1.date_input("📅 Fecha de abono")
                f_empresa = col2.text_input("🏢 Empresa")
                f_isin = col1.text_input("🆔 ISIN")
                f_concepto = col2.text_input("📝 Concepto", value="DIVIDENDO")
                f_bruto = col1.number_input("💰 Importe Bruto (€)", step=0.01, format="%.2f")
                f_ret_ori = col2.number_input("🌍 Retención Origen (€)", min_value=0.0, step=0.01, format="%.2f")
                f_ret_des = col1.number_input("🇪🇸 Retención Destino (€)", min_value=0.0, step=0.01, format="%.2f")
                f_neto = col2.number_input("💶 Importe Neto (€)", step=0.01, format="%.2f")

                if st.form_submit_button("Guardar Nuevo Movimiento", type="primary"):
                    supabase.table(Tablas.DIVIDENDOS).insert(
                        {
                            "fecha": f_fecha.strftime("%Y-%m-%d"),
                            "empresa": f_empresa.strip().upper(),
                            "isin": f_isin.strip().upper(),
                            "concepto": f_concepto.strip().upper(),
                            "bruto_ing": float(f_bruto),
                            "ret_origen_ing": float(f_ret_ori),
                            "ret_destino_ing": float(f_ret_des),
                            "neto_ing": float(f_neto),
                            "ejercicio_fiscal": f_fecha.year,
                        }
                    ).execute()
                    st.success("✅ Añadido correctamente.")
                    time.sleep(1)
                    st.rerun()

        with tab3:
            st.subheader(f"✏️ Editar Movimiento ({año_seleccionado})")
            if not df_movs.empty:
                opciones_edit = df_movs.apply(
                    lambda x: f"ID: {x['id']} | {x['fecha']} | {x['empresa']} | {x['bruto_ing']}€", axis=1
                ).tolist()
                seleccion_edit = st.selectbox("📌 Selecciona para editar:", opciones_edit)

                if seleccion_edit:
                    id_sel = int(seleccion_edit.split(" | ")[0].replace("ID: ", ""))
                    fila = df_movs[df_movs["id"] == id_sel].iloc[0]

                    with st.form("form_edit_movimiento"):
                        f_def = (
                            datetime.strptime(fila["fecha"], "%Y-%m-%d").date()
                            if fila["fecha"]
                            else datetime.now().date()
                        )
                        c1, c2 = st.columns(2)
                        e_fecha = c1.date_input("📅 Fecha", value=f_def)
                        e_empresa = c2.text_input("🏢 Empresa", value=str(fila.get("empresa", "")))
                        e_isin = c1.text_input("🆔 ISIN", value=str(fila.get("isin", "")))
                        e_concepto = c2.text_input("📝 Concepto", value=str(fila.get("concepto", "DIVIDENDO")))
                        e_bruto = c1.number_input(
                            "💰 Bruto (€)", value=float(fila.get("bruto_ing", 0.0)), step=0.01, format="%.2f"
                        )
                        e_ret_ori = c2.number_input(
                            "🌍 Ret. Origen (€)", value=float(fila.get("ret_origen_ing", 0.0)), step=0.01, format="%.2f"
                        )
                        e_ret_des = c1.number_input(
                            "🇪🇸 Ret. Destino (€)", value=float(fila.get("ret_destino_ing", 0.0)), step=0.01, format="%.2f"
                        )
                        e_neto = c2.number_input(
                            "💶 Neto (€)", value=float(fila.get("neto_ing", 0.0)), step=0.01, format="%.2f"
                        )

                        if st.form_submit_button("💾 Guardar Cambios", type="primary"):
                            supabase.table(Tablas.DIVIDENDOS).update(
                                {
                                    "fecha": e_fecha.strftime("%Y-%m-%d"),
                                    "empresa": e_empresa.strip().upper(),
                                    "isin": e_isin.strip().upper(),
                                    "concepto": e_concepto.strip().upper(),
                                    "bruto_ing": float(e_bruto),
                                    "ret_origen_ing": float(e_ret_ori),
                                    "ret_destino_ing": float(e_ret_des),
                                    "neto_ing": float(e_neto),
                                    "ejercicio_fiscal": e_fecha.year,
                                }
                            ).eq("id", id_sel).execute()
                            st.success("✅ Actualizado.")
                            time.sleep(1)
                            st.rerun()
            else:
                st.info("ℹ️ Nada que editar aquí.")

        with tab4:
            st.subheader(f"🗑️ Borrar Movimiento ({año_seleccionado})")
            if not df_movs.empty:
                opciones_del = df_movs.apply(
                    lambda x: f"ID: {x['id']} | {x['fecha']} | {x['empresa']} | {x['bruto_ing']}€", axis=1
                ).tolist()
                sel_del = st.selectbox("📌 Selecciona para borrar:", opciones_del)

                if st.button("❌ Eliminar Registro"):
                    id_del = int(sel_del.split(" | ")[0].replace("ID: ", ""))
                    supabase.table(Tablas.DIVIDENDOS).delete().eq("id", id_del).execute()
                    st.success("🗑️ Eliminado.")
                    time.sleep(1)
                    st.rerun()

                st.markdown("---")
                st.markdown("### 🚨 Peligro: Borrado Masivo")
                if st.button(f"🔥 BORRAR TODO EL AÑO {año_seleccionado}", type="primary"):
                    if año_seleccionado == "Todos":
                        supabase.table(Tablas.DIVIDENDOS).delete().neq("id", -1).execute()
                    else:
                        supabase.table(Tablas.DIVIDENDOS).delete().eq("ejercicio_fiscal", año_seleccionado).execute()
                    st.success("💥 Limpieza completada.")
                    time.sleep(1)
                    st.rerun()
            else:
                st.info("ℹ️ No hay datos para borrar.")

    except Exception as e:
        st.error(f"❌ Error: {e}")
