import re
import time
from collections import Counter
from datetime import datetime

import pandas as pd
import pdfplumber
import streamlit as st

from schema_db import Tablas
from utils import MAP_DERECHOS_MATRIZ, euro_a_numero, formatear_moneda, get_supabase

IMPORTE = r"(-?\d{1,3}(?:\.\d{3})*,\d{2})\s*€"
ISIN = r"[A-Z]{2}[A-Z0-9]{9}\d"
# Filas de la sección B: VALOR MERCADO CONCEPTO BRUTO [RET_ORIGEN] RET_DESTINO
RE_DIVIDENDO = re.compile(
    rf"^(?P<valor>.+?)\s+(?P<mercado>Nacional|Internacional)\s+"
    rf"(?P<concepto>(?i:dividendo|primas? de(?: asistencia| emisi[oó]n)?))\s+"
    rf"(?P<importes>{IMPORTE}(?:\s+{IMPORTE})+)$"
)
# Filas de operaciones (G2): solo interesan los STOCK DIVIDEND y los ISIN
RE_OPERACION = re.compile(
    rf"^(?P<valor>.+?)\s+(?:Nacional|Internacional)\s+(?P<fecha>\d{{2}}/\d{{2}}/\d{{4}})\s+"
    rf"(?P<tipo>.+?)\s+\d+\s+{IMPORTE}$"
)
# Filas de la cartera a 31/12: ISIN - NOMBRE MERCADO ...
RE_CARTERA = re.compile(rf"^({ISIN})\s*-\s*(.*?)\s*(?:Nacional|Internacional)\s")
RE_NOMBRE = re.compile(r"^[A-Z0-9ÁÉÍÓÚÑ .&/\-]+$")
RE_CUENTA = re.compile(r"^\d{10}\s+\d+$")


def _norm(nombre: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(nombre or "").upper())


def _es_continuacion(linea: str) -> bool:
    """Segunda línea de un nombre largo (ej. 'MOET HENNESSY', 'CORP')."""
    return bool(RE_NOMBRE.match(linea)) and not RE_CUENTA.match(linea)


def _isins_del_pdf(lineas: list) -> dict:
    """Relaciona nombre -> ISIN usando la cartera y las operaciones del propio informe."""
    mapa = {}
    for i, linea in enumerate(lineas):
        cartera = RE_CARTERA.match(linea)
        operacion = RE_OPERACION.match(linea)
        if cartera:
            isin, partes = cartera.group(1), [cartera.group(2)]
            for sig in lineas[i + 1 : i + 4]:
                if not _es_continuacion(sig):
                    break
                partes.append(sig)
            mapa[_norm(" ".join(partes))] = isin
        elif operacion:
            partes = [operacion.group("valor")]
            for sig in lineas[i + 1 : i + 4]:
                if RE_OPERACION.match(sig):  # ya es otra operación: esta no trae ISIN
                    break
                m = re.search(rf"\(({ISIN})\)", sig)
                if m:
                    partes.append(sig[: m.start()])
                    mapa.setdefault(_norm(" ".join(partes)), m.group(1))
                    break
                partes.append(sig)
    mapa.pop("", None)
    return mapa


def _buscar_isin(valor: str, *mapas: dict) -> str:
    # Derechos (IBE.D, ACS.D.07.25...) -> ISIN de la empresa matriz
    for prefijo, (_, isin) in MAP_DERECHOS_MATRIZ.items():
        if valor.upper().startswith(prefijo):
            return isin
    clave = _norm(valor)
    for mapa in mapas:
        if clave in mapa:
            return mapa[clave]
    # Coincidencia parcial, solo si apunta a un único ISIN
    for mapa in mapas:
        candidatos = {v for k, v in mapa.items() if len(clave) >= 4 and (k.startswith(clave) or clave.startswith(k))}
        if len(candidatos) == 1:
            return candidatos.pop()
    return ""


def _pais(isin: str, mercado: str) -> str:
    paises = {
        "ES": "España", "US": "EE. UU.", "GB": "Reino Unido", "FR": "Francia",
        "DE": "Alemania", "NL": "Países Bajos",
    }
    if mercado == "Nacional":
        return "España"
    return paises.get(isin[:2], "Extranjero")


def _parsear_informe(archivo, catalogo: dict, ejercicio_defecto: int):
    """Devuelve (filas, avisos) de un Informe Fiscal de ING."""
    with pdfplumber.open(archivo) as pdf:
        texto = "\n".join(p.extract_text() or "" for p in pdf.pages)
    lineas = [l.strip() for l in texto.splitlines() if l.strip()]

    m_anio = re.search(r"Informaci[oó]n\s+Fiscal\s+(\d{4})", texto, re.IGNORECASE)
    ejercicio = int(m_anio.group(1)) if m_anio else int(ejercicio_defecto)
    isins_pdf = _isins_del_pdf(lineas)

    filas, avisos = [], []

    def _fila(valor, mercado, concepto, fecha, isin, bruto, ret_ori, ret_des):
        pais = _pais(isin, mercado)
        recuperable = 0.0
        if pais not in ("España", "Reino Unido") and ret_ori > 0:
            recuperable = round(min(ret_ori, bruto * 0.15), 2)
        filas.append(
            {
                "Guardar": True, "Archivo": archivo.name, "ejercicio_fiscal": ejercicio,
                "fecha": fecha, "isin": isin, "empresa": valor.upper(), "pais": pais,
                "concepto": concepto, "importe_bruto": bruto, "retencion_origen": ret_ori,
                "retencion_destino": ret_des, "retencion_recuperable": recuperable,
            }
        )

    for i, linea in enumerate(lineas):
        sig = lineas[i + 1] if i + 1 < len(lineas) else ""
        div = RE_DIVIDENDO.match(linea)
        if div:
            valor, mercado = div.group("valor"), div.group("mercado")
            concepto = div.group("concepto").upper()
            if sig.lower() in ("asistencia", "emisión", "emision"):
                concepto = f"{concepto} {sig.upper()}"
            elif _es_continuacion(sig):
                valor = f"{valor} {sig}"
            nums = [round(euro_a_numero(x), 2) for x in re.findall(IMPORTE, div.group("importes"))]
            bruto, ret_des = nums[0], nums[-1]
            ret_ori = nums[1] if len(nums) == 3 else 0.0
            isin = _buscar_isin(valor, catalogo, isins_pdf)
            _fila(valor, mercado, concepto, None, isin, bruto, ret_ori, ret_des)
            continue

        op = RE_OPERACION.match(linea)
        if op and op.group("tipo") == "STOCK DIVIDEND":
            m_isin = re.search(rf"\(({ISIN})\)", " ".join(lineas[i + 1 : i + 4]))
            isin = m_isin.group(1) if m_isin else ""
            valor = op.group("valor")
            if not sig.startswith("(") and _es_continuacion(sig):
                valor = f"{valor} {sig}"
            fecha = datetime.strptime(op.group("fecha"), "%d/%m/%Y").strftime("%Y-%m-%d")
            bruto = round(euro_a_numero(re.findall(IMPORTE, linea)[-1]), 2)
            _fila(valor, "Internacional", "STOCK DIVIDEND", fecha, isin, bruto, 0.0, 0.0)

    # Cuadre contra las líneas "Totales:" del propio informe
    declarado = [0.0, 0.0, 0.0]
    for linea in lineas:
        if linea.startswith("Totales:"):
            nums = [euro_a_numero(x) for x in re.findall(IMPORTE, linea)]
            declarado[0] += nums[0]
            declarado[2] += nums[-1]
            if len(nums) == 3:
                declarado[1] += nums[1]
    cash = [f for f in filas if f["concepto"] != "STOCK DIVIDEND"]
    for nombre, campo, total in zip(
        ("Bruto", "Retención origen", "Retención destino"),
        ("importe_bruto", "retencion_origen", "retencion_destino"),
        declarado,
    ):
        leido = sum(f[campo] for f in cash)
        if abs(leido - total) > 0.01:
            avisos.append(f"{archivo.name}: {nombre} leído {formatear_moneda(leido)} ≠ informe {formatear_moneda(total)}")

    return filas, avisos


def _firma(r) -> tuple:
    """Se compara por importes: el nombre y el ISIN pueden variar entre cargas."""
    return (
        int(r["ejercicio_fiscal"]),
        str(r.get("concepto") or "").upper() == "STOCK DIVIDEND",
        *(round(float(r.get(c) or 0), 2) for c in ("importe_bruto", "retencion_origen", "retencion_destino")),
    )


def _guardar(supabase, df: pd.DataFrame):
    """Inserta solo lo que falta. Respeta cobros idénticos repetidos (mismo importe dos veces al año)."""
    existentes = Counter()
    for ej in sorted({int(x) for x in df["ejercicio_fiscal"]}):
        res = (
            supabase.table(Tablas.INFORME_ING)
            .select("ejercicio_fiscal, concepto, importe_bruto, retencion_origen, retencion_destino")
            .eq("ejercicio_fiscal", ej)
            .execute()
        )
        existentes.update(_firma(r) for r in res.data or [])

    payload, omitidos = [], 0
    for r in df.drop(columns=["Guardar", "Archivo"]).to_dict("records"):
        firma = _firma(r)
        if existentes[firma] > 0:
            existentes[firma] -= 1
            omitidos += 1
            continue
        f = r.pop("fecha", None)  # en la tabla la columna es fecha_abono
        r["fecha_abono"] = f.strip() if isinstance(f, str) and f.strip() else None
        r["isin"] = str(r["isin"] or "").strip().upper()
        payload.append(r)

    if payload:
        supabase.table(Tablas.INFORME_ING).insert(payload).execute()
    return len(payload), omitidos


def mostrar_extractor_ing():
    st.markdown("## Extractor Informe Fiscal ING")
    st.caption("Sube el PDF anual de ING para extraer dividendos, primas, retenciones y STOCK DIVIDEND.")

    try:
        supabase = get_supabase()
    except Exception as e:
        st.error(f"❌ Error de conexión con Supabase: {e}")
        return

    ejercicio = st.number_input(
        "📅 Ejercicio fiscal (si no se detecta en el PDF)",
        min_value=2018, max_value=2050, value=datetime.now().year - 1, key="ing_ext_ejercicio",
    )
    archivos = st.file_uploader(
        "📄 Informe Fiscal de ING (PDF)", type=["pdf"], accept_multiple_files=True, key="uploader_informe_ing",
    )
    if not archivos:
        return

    catalogo = {}
    try:
        res = supabase.table(Tablas.EMPRESAS).select("ISIN, NombreING").execute()
        for r in res.data or []:
            if r.get("ISIN") and r.get("NombreING"):
                catalogo[_norm(r["NombreING"])] = str(r["ISIN"]).strip().upper()
    except Exception as e:
        st.caption(f"Aviso: no se pudo cargar el catálogo de empresas ({e}).")

    filas, avisos = [], []
    for archivo in archivos:
        try:
            archivo.seek(0)
            f, a = _parsear_informe(archivo, catalogo, ejercicio)
            filas += f
            avisos += a
        except Exception as e:
            avisos.append(f"{archivo.name}: {e}")

    for aviso in avisos:
        st.warning(f"⚠️ {aviso}")
    if not filas:
        st.warning("No se han detectado dividendos en el PDF.")
        return
    if not avisos:
        st.success("✅ Los importes leídos cuadran con los totales del informe.")

    df = st.data_editor(
        pd.DataFrame(filas), use_container_width=True, hide_index=True,
        key="editor_informe_ing_" + "_".join(f"{a.name}{a.size}" for a in archivos),
    )
    sel = df[df["Guardar"] == True]

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Filas", len(sel))
    k2.metric("Bruto", formatear_moneda(sel["importe_bruto"].sum()))
    k3.metric("Ret. origen", formatear_moneda(sel["retencion_origen"].sum()))
    k4.metric("Ret. destino", formatear_moneda(sel["retencion_destino"].sum()))

    if st.button(f"☁️ Guardar {len(sel)} registro(s)", type="primary", use_container_width=True, disabled=sel.empty):
        try:
            nuevos, omitidos = _guardar(supabase, sel)
            st.success(f"✅ Guardados {nuevos} registros (omitidos {omitidos} duplicados).")
            time.sleep(1)
        except Exception as e:
            st.error(f"❌ Error al guardar en `{Tablas.INFORME_ING}`: {e}")
