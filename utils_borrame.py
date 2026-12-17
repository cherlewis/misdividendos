import re
import pandas as pd
import streamlit as st
from supabase import create_client, Client

# Diccionario de traducción de prefijos de derechos (.D) a su empresa e ISIN matriz real
MAP_DERECHOS_MATRIZ = {
    "IBE.D": ("IBERDROLA", "ES0144580Y14"),
    "VIS.D": ("VISCOFAN", "ES0184262212"),
    "VID.D": ("VIDRALA", "ES0183746314"),
    "ACS.D": ("ACS", "ES0167050915"),
    "REP.D": ("REPSOL", "ES0173516115"),
    "TEF.D": ("TELEFONICA", "ES0178430E18"),
    "FER.D": ("FERROVIAL", "NL0015001FS8"),
    "SAB.D": ("BANCO SABADELL", "ES0113860A34"),
    "ELE.D": ("ENDESA", "ES0130670112"),
}


def get_supabase() -> Client:
    """Devuelve un cliente conectado a Supabase usando st.secrets."""
    return create_client(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"])


def buscar_dato(patrones, texto, por_defecto="0,00"):
    for patron in patrones:
        match = re.search(patron, texto, re.IGNORECASE | re.MULTILINE)
        if match:
            for grupo in match.groups():
                if grupo is not None:
                    return grupo.strip()
    return por_defecto


def calcular_porcentaje(parte_str, total_str):
    try:
        p = float(parte_str.replace(".", "").replace(",", "."))
        t = float(total_str.replace(".", "").replace(",", "."))
        if t == 0 or p == 0:
            return "0%"
        ratio = p / t
        if 0.26 <= ratio <= 0.27:
            return "26,375%"
        elif 0.245 <= ratio <= 0.255:
            return "25%"
        elif 0.14 <= ratio <= 0.16:
            return "15%"
        elif 0.185 <= ratio <= 0.195:
            return "19%"
        return f"{round(ratio * 100, 2):g}%".replace(".", ",")
    except Exception:
        return "0%"


def euro_a_numero(val):
    try:
        if pd.isna(val):
            return 0.0
        if isinstance(val, (int, float)):
            return float(val)

        limpio = re.sub(r"[^\d,.-]", "", str(val))
        if not limpio:
            return 0.0

        if "," in limpio and "." in limpio:
            if limpio.rfind(",") > limpio.rfind("."):
                limpio = limpio.replace(".", "").replace(",", ".")
            else:
                limpio = limpio.replace(",", "")
        elif "," in limpio:
            limpio = limpio.replace(",", ".")

        return float(limpio)
    except Exception:
        return 0.0


def formatear_moneda(numero):
    return f"{numero:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def formato_numero_tabla(numero):
    return f"{numero:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def calcular_retencion_recuperable(pct_str, bruto_str, ret_o_str):
    bruto = euro_a_numero(bruto_str)
    ret_o = euro_a_numero(ret_o_str)
    if pct_str in ["15%", "25%", "26,375%"]:
        max_recuperable = bruto * 0.15
        recuperable = min(ret_o, max_recuperable)
        return formato_numero_tabla(recuperable)
    return "0,00"


def isin_coincide(i1, i2):
    """Compara dos ISINs permitiendo emparejar derechos españoles (ES06) con su matriz (ES01)."""
    if not i1 or not i2:
        return False
    if i1 == i2:
        return True
    if i1.startswith("ES") and i2.startswith("ES") and len(i1) >= 9 and len(i2) >= 9:
        return i1[4:9] == i2[4:9]
    return False


def resolver_matriz_operacion(isin_op, empresa_pdf, db_isin, db_nombre):
    """Devuelve (dict_empresa, isin_matriz) asegurando que los derechos ES06 resuelven al ISIN real ES01."""
    isin_clean = str(isin_op).strip().upper()
    emp_upper = str(empresa_pdf).strip().upper()

    if isin_clean in db_isin:
        return db_isin[isin_clean], isin_clean

    nombre_norm = emp_upper
    isin_fallback = isin_clean
    for prefijo, (nom_real, isin_real) in MAP_DERECHOS_MATRIZ.items():
        if emp_upper.startswith(prefijo):
            nombre_norm = nom_real
            isin_fallback = isin_real
            break

    if nombre_norm in db_nombre:
        m = db_nombre[nombre_norm]
        return m, str(m.get("ISIN") or isin_fallback).strip().upper()

    if isin_clean.startswith("ES06") and len(isin_clean) >= 9:
        adn = isin_clean[4:9]
        for isin_db, datos_db in db_isin.items():
            if isin_db.startswith("ES01") and len(isin_db) >= 9 and isin_db[4:9] == adn:
                return datos_db, isin_db

    for n_db, d_db in db_nombre.items():
        if len(nombre_norm) >= 3 and (nombre_norm in n_db or n_db in nombre_norm):
            return d_db, str(d_db.get("ISIN") or isin_fallback).strip().upper()

    if isin_fallback != isin_clean:
        return {
            "NombreING": nombre_norm,
            "ISIN": isin_fallback,
            "Pais": "España",
            "Sector": "Pendiente de Clasificar",
            "Subsector": "Pendiente de Clasificar",
            "NombreHacienda": "",
        }, isin_fallback

    return None, isin_clean
