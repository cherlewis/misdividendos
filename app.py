import streamlit as st
from config_ui import aplicar_tema_tweenvest
from modulos.cartera import mostrar_cartera
from modulos.gestores import (
    mostrar_gestor_empresas,
    mostrar_gestor_derechos,
    mostrar_gestor_manual,
)

from modulos.extractores import (
    mostrar_dividendos_excel,
    mostrar_compras_ventas,
    mostrar_renombrador_pdfs,
)

from modulos.extractor_informe_ing import mostrar_extractor_ing

from modulos.extractor_aeat import mostrar_extractor_aeat

from modulos.auditorias import (
    mostrar_auditoria_pro,
    mostrar_auditoria_movs_aeat,
    mostrar_auditoria_interna,
    mostrar_auditoria_hacienda_ing,
    mostrar_calculadora_plusvalias,
    mostrar_asistente_renta,
)

from modulos.predictor_fiscal import mostrar_predictor_fiscal

from modulos.patrimonio import mostrar_patrimonio_total

# ==========================================
# 🎨 CONFIGURACIÓN GLOBAL (DEBE IR PRIMERO)
# ==========================================
st.set_page_config(
    page_title="Centro Financiero ING",
    page_icon="💠",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Aplicamos la estética Dark Navy estilo Tweenvest + Menú Opción A
aplicar_tema_tweenvest()

# ==========================================
# 🧭 NAVEGACIÓN NATIVA MODERNA (OPCIÓN A)
# ==========================================
paginas = {
    "Cuadro de Mando y Datos": [
        st.Page(
            mostrar_cartera,
            title="Mi Cartera",
            icon=":material/account_balance_wallet:",
            url_path="cartera",
            default=True,
        ),
        st.Page(
            mostrar_gestor_empresas,
            title="Gestor de Empresas",
            icon=":material/apartment:",
            url_path="empresas",
        ),
        st.Page(
            mostrar_gestor_derechos,
            title="Gestor de Derechos (Scrip)",
            icon=":material/confirmation_number:",
            url_path="derechos",
        ),
        st.Page(
            mostrar_gestor_manual,
            title="Movimientos Dividendos",
            icon=":material/edit_note:",
            url_path="movimientos-manuales",
        ),
       st.Page(
           mostrar_patrimonio_total,
           title="Patrimonio Total",
           icon=":material/savings:",
           url_path="patrimonio",
       ),    
    ],
    "Extractores PDF": [
        st.Page(
            mostrar_dividendos_excel,
            title="Dividendos",
            icon=":material/payments:",
            url_path="dividendos",
        ),
        st.Page(
            mostrar_compras_ventas,
            title="Compras y Ventas",
            icon=":material/shopping_cart:",
            url_path="compras-ventas",
        ),
        st.Page(
            mostrar_renombrador_pdfs,
            title="Renombrador de PDFs",
            icon=":material/folder_zip:",
            url_path="renombrador",
        ),
        st.Page(
            mostrar_extractor_ing,
            title="Informe Fiscal ING",
            icon=":material/description:",
            url_path="informe-ing",
        ),
        st.Page(
            mostrar_extractor_aeat,
            title="Informe Fiscal AEAT",
            icon=":material/account_balance:",
            url_path="informe-aeat",
        ),
    ],
    "Auditoría y Fiscalidad": [
        st.Page(
            mostrar_auditoria_pro,
            title="Auditoría Pro (DB)",
            icon=":material/balance:",
            url_path="auditoria-pro",
        ),
        st.Page(
            mostrar_auditoria_movs_aeat,
            title="Movs vs AEAT",
            icon=":material/fact_check:",
            url_path="auditoria-movs-aeat",
        ),
        st.Page(
            mostrar_auditoria_interna,
            title="Auditoría Interna ING",
            icon=":material/manage_search:",
            url_path="auditoria-interna",
        ),
        st.Page(
            mostrar_auditoria_hacienda_ing,
            title="Hacienda vs ING (CSV)",
            icon=":material/compare_arrows:",
            url_path="auditoria-csv",
        ),
        st.Page(
            mostrar_calculadora_plusvalias,
            title="Calculadora Plusvalías",
            icon=":material/calculate:",
            url_path="plusvalias",
        ),
        st.Page(
            mostrar_asistente_renta,
            title="Asistente Renta Web",
            icon=":material/receipt_long:",
            url_path="renta-web",
        ),
        st.Page(
            mostrar_predictor_fiscal,
            title="Predictor Fiscal",
            icon=":material/calculate:",
            url_path="predictor-fiscal",
        ),        
    ],
}

# Pie informativo discreto en la barra lateral
st.sidebar.markdown("---")
st.sidebar.markdown(
    "<div style='font-size:12px; color:#6B82A6; padding: 0 6px; line-height: 1.5;'>"
    "🔒 <b>Sesión privada</b><br>"
    "Sincronizado con Supabase<br>"
    "<span style='color:#4C6285;'>Tip: arrastra varios PDFs a la vez.</span>"
    "</div>",
    unsafe_allow_html=True,
)

# Lanzamos la página activa
navegacion = st.navigation(paginas)
navegacion.run()
