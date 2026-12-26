import base64
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from config_ui import PALETA_TWEENVEST

ANCHO, ALTO = 1000, 900  # proporción de referencia del mapa
CARPETA_LOGOS = Path(__file__).resolve().parent.parent / "logos"
FORMATOS = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp", ".svg": "svg+xml"}


def _squarify(valores: list, x: float, y: float, w: float, h: float) -> list:
    """Treemap "squarified": valores de mayor a menor -> rectángulos (x, y, w, h)."""
    total = sum(valores)
    areas = [v * w * h / total for v in valores]
    rects, i = [], 0

    def peor(fila, lado):
        s = sum(fila)
        return max(lado**2 * max(fila) / s**2, s**2 / (lado**2 * min(fila)))

    while i < len(areas):
        lado = min(w, h)
        fila = [areas[i]]
        i += 1
        while i < len(areas) and peor(fila + [areas[i]], lado) <= peor(fila, lado):
            fila.append(areas[i])
            i += 1
        grosor = sum(fila) / lado
        pos = 0.0
        for a in fila:
            largo = a / grosor
            rects.append((x, y + pos, grosor, largo) if w >= h else (x + pos, y, largo, grosor))
            pos += largo
        if w >= h:
            x, w = x + grosor, w - grosor
        else:
            y, h = y + grosor, h - grosor
    return rects


def _logos_locales() -> dict:
    """Archivos de la carpeta logos/ indexados por nombre (ISIN o ticker), en mayúsculas."""
    if not CARPETA_LOGOS.is_dir():
        return {}
    return {f.stem.upper(): f for f in CARPETA_LOGOS.iterdir() if f.suffix.lower() in FORMATOS}


def _logo(isins: list, ticker: str, token: str, locales: dict) -> str:
    # 1) Archivo propio: tiene prioridad sobre Logo.dev
    for clave in [*isins, ticker]:
        archivo = locales.get(clave.upper())
        if archivo:
            datos = base64.b64encode(archivo.read_bytes()).decode()
            return f'<img src="data:image/{FORMATOS[archivo.suffix.lower()]};base64,{datos}">'
    if not token:
        return ""
    # 2) Logo.dev: por ISIN y, si no, por ticker; si tampoco, queda solo el texto
    params = f"?token={token}&size=160&format=png&fallback=404"
    principal = f"https://img.logo.dev/isin/{isins[-1]}{params}"
    alternativa = f"https://img.logo.dev/ticker/{ticker}{params}"
    return (
        f'<img src="{escape(principal)}" data-alt="{escape(alternativa)}" '
        "onerror=\"if(this.dataset.alt){this.src=this.dataset.alt;this.dataset.alt=''}else{this.remove()}\">"
    )


def mostrar_mapa_cartera(df_pos: pd.DataFrame, columna: str = "Valor Actual (€)"):
    df = df_pos[df_pos[columna] > 0].sort_values(columna, ascending=False)
    if df.empty:
        return

    try:
        token = st.secrets["LOGO_DEV_TOKEN"]
    except Exception:
        token = ""
    locales = _logos_locales()

    total = float(df[columna].sum())
    sectores = sorted(df["Sector"].fillna("Sin clasificar").unique())
    color = {s: PALETA_TWEENVEST[i % len(PALETA_TWEENVEST)] for i, s in enumerate(sectores)}

    celdas = []
    rects = _squarify([float(v) for v in df[columna]], 0, 0, ANCHO, ALTO)
    for (_, r), (x, y, w, h) in zip(df.iterrows(), rects):
        sector = r["Sector"] if pd.notna(r["Sector"]) else "Sin clasificar"
        ticker = str(r["Ticker"])
        etiqueta = ticker.split(".")[0] if ticker not in ("", "—") else str(r["Empresa"])
        peso = f"{r[columna] / total * 100:.1f} %".replace(".", ",")
        isins = [i.strip() for i in str(r["ISIN"]).split("/")]
        celdas.append(
            f'<div class="celda" title="{escape(str(r["Empresa"]))} · {peso}" '
            f'style="left:{x / ANCHO * 100}%;top:{y / ALTO * 100}%;width:{w / ANCHO * 100}%;height:{h / ALTO * 100}%">'
            f'<div class="caja" style="background:{color[sector]}">{_logo(isins, ticker, token, locales)}'
            f"<b>{escape(etiqueta)}</b><span>{peso}</span></div></div>"
        )

    leyenda = "".join(f'<span><i style="background:{color[s]}"></i>{escape(str(s))}</span>' for s in sectores)
    html = f"""
    <style>
      body {{margin:0; font-family:Inter,sans-serif; color:#fff}}
      .mapa {{position:relative; width:100%; height:680px}}
      .celda {{position:absolute; padding:2px; box-sizing:border-box; container-type:size}}
      .caja {{width:100%; height:100%; border-radius:8px; overflow:hidden; display:flex;
              flex-direction:column; align-items:center; justify-content:center; gap:3cqh;
              text-shadow:0 1px 3px #0009}}
      img {{max-width:60cqw; max-height:42cqh; background:#fff; border-radius:8px; padding:2px}}
      b {{font-size:clamp(8px,14cqmin,22px)}}
      span {{font-size:clamp(8px,11cqmin,17px)}}
      @container (max-height:55px) {{ img {{display:none}} }}
      .leyenda {{display:flex; flex-wrap:wrap; gap:6px 14px; padding-top:10px}}
      .leyenda span {{font-size:12px; color:#94A8C7}}
      i {{display:inline-block; width:10px; height:10px; border-radius:3px; margin-right:5px}}
    </style>
    <div class="mapa">{''.join(celdas)}</div>
    <div class="leyenda">{leyenda}</div>
    """
    st.subheader("🗺️ Mapa de la cartera")
    st.caption(f"{len(df)} empresas · peso de cada posición sobre el total")
    components.html(html, height=780, scrolling=True)
    if token:
        st.markdown("[Logos proporcionados por Logo.dev](https://logo.dev)")
