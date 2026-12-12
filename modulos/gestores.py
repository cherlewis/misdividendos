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

    # 1. Coincidencia exacta por nombre de ampliación si existe
    amp_u = str(nombre_amp or "").strip().upper()
    if amp_u and "Ampliación" in df_emp.columns:
        exact = df_emp[df_emp["Ampliación"].astype(str).str.strip().str.upper() == amp_u]
        if not exact.empty:
            fila = exact.iloc[0].to_dict()
            return float(fila.get("Derechos / 1 Acción") or 0), fila

    # 2. Coincidencia por cercanía de fecha (dentro de +/- 45 días)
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

    # 3. Última equivalencia registrada de esa empresa
    fila = df_emp.iloc[0].to_dict()
    return float(fila.get("Derechos / 1 Acción") or 0), fila


def _leer_pdfs_derechos_ing(archivos_pdf, supabase):
    """
    Lee PDFs de operaciones de ING y extrae compras/ventas de derechos resueltas al ISIN matriz.
    Devuelve: (datos_extraidos, archivos_no_derecho, archivos_fallidos, debug_info)
    """
    datos_extraidos = []
    archivos_fallidos = []
    archivos_no_derecho = []
    debug_info = []

    # Cargamos catálogo de empresas para resolver ISINs ES06 -> ES01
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

            # 1. Detección de ISIN y comprobación de si es realmente un derecho (.D o ES06)
            isins = re.findall(r"\b[A-Z]{2}[A-Z0-9]{10}\b", texto_limpio)
            isin_op = next((i for i in isins if "XXX" not in i), "")

            prefijo_d = next(
                (k for k in MAP_DERECHOS_MATRIZ if re.search(r"\b" + re.escape(k) + r"\b", texto_limpio.upper())),
                None,
            )
            tiene_sufijo_d = bool(re.search(r"\b[A-Z]{2,6}\.D\b", texto_limpio.upper()))
            es_derecho = bool(prefijo_d or tiene_sufijo_d or isin_op.startswith("ES06") or "DERECHO" in texto_limpio.upper())

            if not es_derecho:
                archivos_no_derecho.append(f"{archivo.name} ({isin_op or 'Sin ISIN derecho'})")
                continue

            # 2. Detección de tipo de operación (Compra / Venta)
            match_op = re.search(r"\b(Compra|Venta)\b", texto_limpio, re.IGNORECASE)
            if not match_op:
                archivos_fallidos.append(f"{archivo.name} (no se detecta si es Compra o Venta)")
                continue
            tipo_op = match_op.group(1).capitalize()

            # 3. Texto previo al ISIN (para extraer el nombre de valor / ticker del derecho, ej. "IBE.D", "ACS.D")
            texto_antes = ""
            if isin_op and isin_op in texto_limpio:
                idx_isin = texto_limpio.index(isin_op)
                texto_antes = texto_limpio[max(0, idx_isin - 120) : idx_isin].strip()

            # Nombre del derecho (ej. "IBE.D", "VIS.D")
            m_ticker_d = re.search(r"\b([A-Z]{2,6}\.D)\b", texto_limpio.upper())
            nombre_ampliacion = m_ticker_d.group(1) if m_ticker_d else (prefijo_d or "Ampliación")

            # 4. Bloque de importes tras Tipo de operación (Compra/Venta)
            bloque_importes = ""
            m_zona = re.search(r"\b(Compra|Venta)\b\s+([\s\S]{0,320})", texto_limpio, re.IGNORECASE)
            if m_zona:
                bloque_importes = re.split(
                    r"(?:Detalle\s+de\s+la\s+orden|Cuenta\s+de\s+(?:cargo|abono)|Podr[aá]\s+solicitar)",
                    m_zona.group(2),
                    flags=re.IGNORECASE,
                )[0].strip()

            importes_detectados = re.findall(r"\d{1,3}(?:\.\d{3})*,\d{2,4}", bloque_importes)

            precio_ud = 0.0
            importe_op = 0.0
            comision = 0.0
            gastos = 0.0
            coste_total = 0.0

            if len(importes_detectados) >= 5:
                # Orden habitual en tabla ING: Precio | Importe operación | Comisión ING | Gastos bolsa/impuestos | Importe total
                precio_ud = round(float(euro_a_numero(importes_detectados[0])), 4)
                importe_op = round(float(euro_a_numero(importes_detectados[1])), 2)
                comision = round(float(euro_a_numero(importes_detectados[2])), 2)
                gastos = round(float(euro_a_numero(importes_detectados[-2])), 2)
                coste_total = round(float(euro_a_numero(importes_detectados[-1])), 2)
            elif len(importes_detectados) >= 2:
                precio_ud = round(float(euro_a_numero(importes_detectados[0])), 4)
                importe_op = round(float(euro_a_numero(importes_detectados[1])), 2)
                coste_total = round(float(euro_a_numero(importes_detectados[-1])), 2)
                diff_com = round(abs(coste_total - importe_op), 2)
                comision = diff_com

            # 5. Número de derechos (desde "Detalle de la orden" o calculado como Importe operación / Precio)
            num_derechos = 0
            m_tit_det = re.search(
                r"Detalle\s+de\s+la\s+orden[\s\S]{0,260}?\b\d{2}/\d{2}/\d{4}(?:\s+\d{2}:\d{2})?\s+(\d+(?:\.\d{3})*)\s+(?:Limitada|Mercado|Por\s+lo\s+mejor)",
                texto_limpio,
                re.IGNORECASE,
            )
            if m_tit_det:
                num_derechos = int(m_tit_det.group(1).replace(".", ""))
            elif texto_antes:
                m_qty_antes = re.search(r"\b(\d+(?:\.\d{3})*)\s+(?:M\.CONTINUO|MERCADO|BOLSA)", texto_antes, re.IGNORECASE)
                if m_qty_antes:
                    num_derechos = int(m_qty_antes.group(1).replace(".", ""))

            if num_derechos <= 0 and precio_ud > 0 and importe_op > 0:
                num_derechos = int(round(importe_op / precio_ud))

            # 6. Fecha de ejecución (priorizando Detalle de la orden -> Fecha ejecución y hora)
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

            # 7. Resolución de empresa e ISIN matriz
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
                                empresa_matriz = str(info_m.get(E.NOMBRE_ING) or info_m.get("empresa") or "").strip().upper()
                    except Exception:
                        pass

            if not isin_matriz:
                isin_matriz = isin_op
            if not empresa_matriz:
                empresa_matriz = mapa_emp_isin.get(isin_matriz, {}).get("NombreING") or nombre_ampliacion.replace(".D", "")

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
                    D.NOMBRE_AMPLIACION: f"{nombre_ampliacion} {fecha_sql[:4]}".strip() if fecha_sql else nombre_ampliacion,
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


# ... existing code ...
