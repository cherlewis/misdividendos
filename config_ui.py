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
    """Inyecta el tema oscuro azul marino estilo Tweenvest y estiliza st.navigation (Opción A)."""
    st.markdown(
        """
        <style>
            @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@500;600;700&display=swap');

            :root {
                --tw-bg-shell: #040B1A;
                --tw-bg-main: #061024;
                --tw-bg-card: #0A162E;
                --tw-border: #16294D;
                --tw-primary: #0088E8;
                --tw-primary-glow: rgba(0, 170, 255, 0.45);
                --tw-text: #F1F5F9;
                --tw-muted: #8FA3C2;
            }

            /* --- BASE Y TIPOGRAFÍA --- */
            html, body, [class*="css"] {
                font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
                color: var(--tw-text);
            }

            .stApp {
                background-color: var(--tw-bg-main);
                color: var(--tw-text);
            }

            header[data-testid="stHeader"] {
                background-color: var(--tw-bg-shell);
                border-bottom: 1px solid var(--tw-border);
            }

            h1, h2, h3, h4, h5 {
                color: #FFFFFF !important;
                font-weight: 600 !important;
                letter-spacing: -0.02em;
            }

            p, span, label, .stMarkdown {
                color: var(--tw-text);
            }

            /* --- BARRA LATERAL Y CABECERA DE MARCA --- */
            [data-testid="stSidebar"] {
                background-color: var(--tw-bg-shell);
                border-right: 1px solid var(--tw-border);
            }

            [data-testid="stSidebarNav"]::before {
                content: "ING · Centro Financiero";
                display: block;
                font-size: 17px;
                font-weight: 700;
                color: #FFFFFF;
                letter-spacing: -0.02em;
                padding: 10px 16px 14px 16px;
                margin: 0 8px 10px 8px;
                border-bottom: 1px solid var(--tw-border);
                background: linear-gradient(90deg, #FF6200 0%, #FFFFFF 35%);
                -webkit-background-clip: text;
                -webkit-text-fill-color: transparent;
            }

            /* Encabezados de sección (CUADRO DE MANDO, EXTRACTORES, AUDITORÍA) */
            [data-testid="stNavSectionHeader"] {
                font-size: 11px !important;
                font-weight: 600 !important;
                text-transform: uppercase !important;
                letter-spacing: 0.08em !important;
                color: #566E94 !important;
                padding-top: 12px !important;
                padding-bottom: 4px !important;
            }

            /* Enlaces de navegación nativos (st.navigation) */
            [data-testid="stSidebarNavLink"] {
                border-radius: 10px !important;
                margin: 2px 8px !important;
                padding: 8px 12px !important;
                border: 1px solid transparent !important;
                transition: all 0.18s ease !important;
            }

            [data-testid="stSidebarNavLink"] span {
                color: #94A8C7 !important;
                font-size: 13.5px !important;
                font-weight: 500 !important;
            }

            [data-testid="stSidebarNavLink"]:hover {
                background-color: rgba(255, 255, 255, 0.05) !important;
                border-color: rgba(255, 255, 255, 0.07) !important;
            }

            [data-testid="stSidebarNavLink"]:hover span {
                color: #FFFFFF !important;
            }

            /* Elemento activo con resplandor azul eléctrico (Opción A) */
            [data-testid="stSidebarNavLink"][aria-current="page"] {
                background: linear-gradient(90deg, rgba(0, 136, 232, 0.25) 0%, rgba(0, 112, 168, 0.12) 100%) !important;
                border: 1px solid rgba(0, 170, 255, 0.65) !important;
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

            [data-testid="stMetricValue"] {
                font-family: 'JetBrains Mono', monospace !important;
                color: #FFFFFF !important;
                font-size: 25px !important;
                font-weight: 700 !important;
            }

            /* --- CONTENEDORES CON BORDE --- */
            [data-testid="stVerticalBlockBorderWrapper"] {
                background-color: var(--tw-bg-card) !important;
                border: 1px solid var(--tw-border) !important;
                border-radius: 12px !important;
                padding: 14px !important;
                box-shadow: 0 4px 16px rgba(0, 0, 0, 0.22);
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
            .stButton > button[kind="primary"] {
                background: linear-gradient(180deg, #0095FF 0%, #0077CC 100%) !important;
                color: #FFFFFF !important;
                border: 1px solid rgba(255, 255, 255, 0.14) !important;
                border-radius: 8px !important;
                font-weight: 600 !important;
                padding: 0.5rem 1rem !important;
                transition: all 0.2s ease !important;
            }

            .stButton > button[kind="primary"]:hover {
                filter: brightness(1.1);
                box-shadow: 0 0 16px rgba(0, 136, 232, 0.38);
            }

            .stButton > button:not([kind="primary"]),
            .stDownloadButton > button {
                background-color: #0D1C38 !important;
                color: #E2E8F0 !important;
                border: 1px solid var(--tw-border) !important;
                border-radius: 8px !important;
                font-weight: 500 !important;
            }

            .stButton > button:not([kind="primary"]):hover,
            .stDownloadButton > button:hover {
                background-color: #13284F !important;
                border-color: var(--tw-primary) !important;
                color: #FFFFFF !important;
            }

            /* --- INPUTS, UPLOADERS Y EXPANDERS --- */
            [data-testid="stFileUploader"] section {
                background-color: #071226 !important;
                border: 1px dashed #244070 !important;
                border-radius: 12px !important;
            }

            .stTextInput input,
            .stNumberInput input,
            .stDateInput input,
            .stSelectbox div[data-baseweb="select"] > div,
            .stMultiSelect div[data-baseweb="select"] > div {
                background-color: #071226 !important;
                color: #FFFFFF !important;
                border: 1px solid var(--tw-border) !important;
                border-radius: 8px !important;
            }

            [data-testid="stExpander"] {
                background-color: var(--tw-bg-card);
                border: 1px solid var(--tw-border);
                border-radius: 10px;
            }

            hr {
                border-color: var(--tw-border) !important;
            }
        </style>
        """,
        unsafe_allow_html=True,
    )
