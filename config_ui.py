import streamlit as st

PALETA_TWEENVEST = [
    "#0070a8",
    "#00aaff",
    "#57c7ff",
    "#8f57ff",
    "#5500ff",
    "#22c55e",
    "#f59e0b",
    "#ec4899",
]


def aplicar_tema_tweenvest():
    """Inyecta el tema oscuro azul marino estilo Tweenvest optimizado para Dark Mode y st.navigation (Opción A)."""
    st.markdown(
        """
        <style>
            @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@500;600;700&display=swap');

            :root {
                --tw-bg-shell: #040B1A;
                --tw-bg-main: #061024;
                --tw-bg-card: #0B1830;
                --tw-bg-input: #071226;
                --tw-border: #1A315B;
                --tw-primary: #0088E8;
                --tw-primary-glow: rgba(0, 170, 255, 0.50);
                --tw-text: #F1F5F9;
                --tw-muted: #94A8C7;
            }

            /* --- BASE (sin romper fuentes de iconos Material) --- */
            .stApp {
                background-color: var(--tw-bg-main);
                color: var(--tw-text);
                font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
            }

            header[data-testid="stHeader"] {
                background-color: rgba(4, 11, 26, 0.92);
                border-bottom: 1px solid var(--tw-border);
                backdrop-filter: blur(8px);
            }

            .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp h5 {
                color: #FFFFFF;
                font-weight: 600;
                letter-spacing: -0.02em;
            }

            /* --- BARRA LATERAL Y MARCA --- */
            section[data-testid="stSidebar"] {
                background-color: var(--tw-bg-shell);
                border-right: 1px solid var(--tw-border);
            }

            [data-testid="stSidebarNav"]::before {
                content: "●  Centro Financiero ING";
                display: block;
                font-family: 'Inter', sans-serif;
                font-size: 16px;
                font-weight: 700;
                color: #FFFFFF;
                letter-spacing: -0.02em;
                padding: 12px 14px 14px 14px;
                margin: 0 8px 10px 8px;
                border-bottom: 1px solid var(--tw-border);
            }

            /* Encabezados de sección */
            [data-testid="stNavSectionHeader"] {
                font-size: 11px !important;
                font-weight: 600 !important;
                text-transform: uppercase !important;
                letter-spacing: 0.08em !important;
                color: #6B82A6 !important;
                padding-top: 12px !important;
                padding-bottom: 4px !important;
            }

            /* Enlaces de navegación nativos (st.navigation) */
            [data-testid="stSidebarNavLink"] {
                border-radius: 10px !important;
                margin: 2px 8px !important;
                padding: 8px 12px !important;
                border: 1px solid transparent !important;
                transition: background-color 0.18s ease, border-color 0.18s ease, box-shadow 0.18s ease !important;
            }

            [data-testid="stSidebarNavLink"] span {
                color: #9FB2CE !important;
                font-size: 13.5px !important;
                font-weight: 500 !important;
            }

            [data-testid="stSidebarNavLink"]:hover {
                background-color: rgba(255, 255, 255, 0.06) !important;
                border-color: rgba(255, 255, 255, 0.08) !important;
            }

            [data-testid="stSidebarNavLink"]:hover span {
                color: #FFFFFF !important;
            }

            /* Elemento activo con resplandor azul eléctrico (Opción A) */
            [data-testid="stSidebarNavLink"][aria-current="page"] {
                background: linear-gradient(90deg, rgba(0, 136, 232, 0.28) 0%, rgba(0, 112, 168, 0.14) 100%) !important;
                border: 1px solid rgba(0, 170, 255, 0.70) !important;
                box-shadow: 0 0 14px rgba(0, 136, 232, 0.28), inset 0 0 10px rgba(0, 170, 255, 0.10) !important;
            }

            [data-testid="stSidebarNavLink"][aria-current="page"] span {
                color: #FFFFFF !important;
                font-weight: 600 !important;
            }

            /* --- TARJETAS DE MÉTRICAS (KPI CARDS) --- */
            [data-testid="stMetric"] {
                background-color: var(--tw-bg-card);
                border: 1px solid var(--tw-border);
                border-radius: 12px;
                padding: 16px 20px;
                box-shadow: 0 4px 14px rgba(0, 0, 0, 0.25);
                transition: border-color 0.2s ease;
            }

            [data-testid="stMetric"]:hover {
                border-color: var(--tw-primary-glow);
            }

            [data-testid="stMetricLabel"] p {
                color: var(--tw-muted) !important;
                font-size: 12.5px !important;
                font-weight: 500 !important;
            }

            [data-testid="stMetricValue"] > div {
                font-family: 'JetBrains Mono', monospace !important;
                color: #FFFFFF !important;
                font-size: 24px !important;
                font-weight: 700 !important;
            }

            /* --- FORMULARIOS Y EXPANDERS (sin tocar layouts genéricos) --- */
            [data-testid="stForm"] {
                background-color: var(--tw-bg-card);
                border: 1px solid var(--tw-border);
                border-radius: 12px;
                padding: 18px;
            }

            [data-testid="stExpander"] {
                background-color: var(--tw-bg-card);
                border: 1px solid var(--tw-border);
                border-radius: 10px;
            }

            [data-testid="stExpander"] summary:hover {
                color: #FFFFFF;
            }

            /* --- PESTAÑAS SUPERIORES --- */
            .stTabs [data-baseweb="tab-list"] {
                gap: 24px;
                background-color: transparent;
                border-bottom: 1px solid var(--tw-border);
                padding-bottom: 0px;
            }

            .stTabs [data-baseweb="tab"] {
                background-color: transparent !important;
                border: none !important;
                color: var(--tw-muted) !important;
                font-size: 14px !important;
                font-weight: 500 !important;
                padding: 10px 4px 12px 4px !important;
            }

            .stTabs [data-baseweb="tab"]:hover,
            .stTabs [aria-selected="true"] {
                color: #FFFFFF !important;
            }

            .stTabs [aria-selected="true"] {
                font-weight: 600 !important;
            }

            .stTabs [data-baseweb="tab-highlight"] {
                background-color: var(--tw-primary) !important;
                height: 2px !important;
            }

            /* --- BOTONES --- */
            .stButton > button[kind="primary"],
            [data-testid="stFormSubmitButton"] > button[kind="primary"] {
                background: linear-gradient(180deg, #0095FF 0%, #0077CC 100%) !important;
                color: #FFFFFF !important;
                border: 1px solid rgba(255, 255, 255, 0.16) !important;
                border-radius: 8px !important;
                font-weight: 600 !important;
                padding: 0.5rem 1rem !important;
                transition: all 0.2s ease !important;
            }

            .stButton > button[kind="primary"]:hover,
            [data-testid="stFormSubmitButton"] > button[kind="primary"]:hover {
                filter: brightness(1.1);
                box-shadow: 0 0 16px rgba(0, 136, 232, 0.38);
            }

            .stButton > button:not([kind="primary"]),
            .stDownloadButton > button,
            [data-testid="stFileUploader"] button {
                background-color: #0E1F3E !important;
                color: #E2E8F0 !important;
                border: 1px solid var(--tw-border) !important;
                border-radius: 8px !important;
                font-weight: 500 !important;
            }

            .stButton > button:not([kind="primary"]):hover,
            .stDownloadButton > button:hover,
            [data-testid="stFileUploader"] button:hover {
                background-color: #16305E !important;
                border-color: var(--tw-primary) !important;
                color: #FFFFFF !important;
            }

            /* --- INPUTS, SELECTS, STEPPERS Y DESPLEGABLES (DARK MODE) --- */
            [data-testid="stFileUploaderDropzone"] {
                background-color: var(--tw-bg-input) !important;
                border: 1px dashed #2A4B82 !important;
                border-radius: 12px !important;
                color: var(--tw-text) !important;
            }

            .stTextInput input,
            .stNumberInput input,
            .stDateInput input,
            .stSelectbox div[data-baseweb="select"] > div,
            .stMultiSelect div[data-baseweb="select"] > div {
                background-color: var(--tw-bg-input) !important;
                color: #FFFFFF !important;
                border: 1px solid var(--tw-border) !important;
                border-radius: 8px !important;
            }

            /* Botones + y - de st.number_input */
            .stNumberInput button {
                background-color: #0E1F3E !important;
                color: #E2E8F0 !important;
                border-color: var(--tw-border) !important;
            }

            .stNumberInput button:hover {
                background-color: #16305E !important;
                color: #FFFFFF !important;
            }

            /* Menú desplegable abierto (Selectbox / Multiselect / Datepicker) */
            div[data-baseweb="popover"] > div,
            ul[role="listbox"] {
                background-color: #0B1830 !important;
                border: 1px solid var(--tw-border) !important;
                color: #F1F5F9 !important;
            }

            li[role="option"] {
                color: #E2E8F0 !important;
            }

            li[role="option"]:hover,
            li[role="option"][aria-selected="true"] {
                background-color: rgba(0, 136, 232, 0.25) !important;
                color: #FFFFFF !important;
            }

            /* Etiquetas de st.multiselect */
            span[data-baseweb="tag"] {
                background-color: rgba(0, 136, 232, 0.24) !important;
                border: 1px solid rgba(0, 170, 255, 0.45) !important;
                color: #FFFFFF !important;
            }

            /* --- TABLAS Y SEPARADORES --- */
            [data-testid="stDataFrame"] {
                border: 1px solid var(--tw-border);
                border-radius: 10px;
                overflow: hidden;
            }

            hr {
                border-color: var(--tw-border) !important;
            }
        </style>
        """,
        unsafe_allow_html=True,
    )
