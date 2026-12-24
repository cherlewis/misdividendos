from datetime import date

import pandas as pd
import streamlit as st

from modulos.motor_cartera import calcular_cartera_completa
from schema_db import Tablas
from utils import formatear_moneda, get_supabase

# Escala de la base del ahorro (territorio común): (límite superior, tipo). Revisar cada año.
TRAMOS = [(6000, 0.19), (50000, 0.21), (200000, 0.23), (300000, 0.27), (float("inf"), 0.30)]


def _cuota(base: float) -> float:
    total, anterior = 0.0, 0.0
    for limite, tipo in TRAMOS:
        if base > anterior:
            total += (min(base, limite) - anterior) * tipo
        anterior = limite
    return total


def _impuesto_ahorro(ganancias: float, dividendos: float) -> float:
    """Las pérdidas netas solo restan hasta el 25% de los dividendos e intereses."""
    if ganancias >= 0:
        return _cuota(ganancias + dividendos)
    return _cuota(dividendos - min(-ganancias, 0.25 * dividendos))


def _consumir_fifo(lotes: pd.DataFrame, titulos: float) -> pd.DataFrame:
    filas, pendiente = [], titulos
    for _, lote in lotes.sort_values("Fecha Lote", kind="stable").iterrows():
        if pendiente <= 1e-6:
            break
        usados = min(pendiente, lote["Títulos"])
        filas.append(
            {
                "Fecha Lote": lote["Fecha Lote"],
                "Origen": lote["Origen"],
                "Títulos": usados,
                "Coste (€)": lote["Coste Lote (€)"] * usados / lote["Títulos"],
            }
        )
        pendiente -= usados
    return pd.DataFrame(filas)


def mostrar_predictor_fiscal():
    st.markdown("## Predictor de Fiscalidad")
    st.caption("Simula una venta antes de hacerla. No guarda nada en la base de datos.")

    try:
        df_pos, df_lotes, df_ventas, _ = calcular_cartera_completa()
    except Exception as e:
        st.error(f"❌ Error al calcular la cartera: {e}")
        return
    if df_lotes.empty:
        st.info("No hay lotes abiertos.")
        return

    c1, c2 = st.columns(2)
    empresa = c1.selectbox("🏢 Acción a vender", sorted(df_lotes["Empresa"].unique()))
    lotes = df_lotes[df_lotes["Empresa"] == empresa]
    disponibles = round(float(lotes["Títulos"].sum()), 2)
    anio = c2.selectbox("📅 Año de la venta", [date.today().year, date.today().year + 1])

    pos = df_pos[df_pos["Empresa"] == empresa]
    precio_actual = float(pos["Precio Actual (€)"].iloc[0]) if not pos.empty else 0.0

    c3, c4, c5 = st.columns(3)
    titulos = c3.number_input(
        f"Nº de acciones (tienes {disponibles:g})", min_value=0.0, max_value=disponibles,
        value=min(1.0, disponibles), step=1.0, key=f"pred_tit_{empresa}",
    )
    precio = c4.number_input(
        "Precio de venta (€)", min_value=0.0, value=precio_actual, step=0.01,
        format="%.4f", key=f"pred_precio_{empresa}",
    )
    comision = c5.number_input("Comisiones y gastos (€)", min_value=0.0, value=0.0, step=0.5)

    # Lo ya obtenido ese año, para saber en qué tramo cae la venta
    ganancias_prev, dividendos_prev = 0.0, 0.0
    if not df_ventas.empty:
        del_anio = df_ventas["Fecha Venta"].astype(str).str.startswith(str(anio))
        ganancias_prev = float(df_ventas.loc[del_anio, "Plusvalía Realizada (€)"].sum())
    try:
        res = (
            get_supabase().table(Tablas.DIVIDENDOS).select("bruto_ing").eq("ejercicio_fiscal", anio).execute()
        )
        dividendos_prev = float(sum(float(r.get("bruto_ing") or 0) for r in res.data or []))
    except Exception as e:
        st.warning(f"No se pudieron leer los dividendos: {e}")

    with st.expander("Otras rentas del ahorro del año (ajústalas si faltan)"):
        a, b = st.columns(2)
        ganancias_prev = a.number_input(
            "Ganancia o pérdida ya realizada (€)", value=round(ganancias_prev, 2), key=f"pred_g_{anio}"
        )
        dividendos_prev = b.number_input(
            "Dividendos e intereses brutos (€)", min_value=0.0, value=round(dividendos_prev, 2), key=f"pred_d_{anio}"
        )

    if titulos <= 0 or precio <= 0:
        return

    detalle = _consumir_fifo(lotes, titulos)
    adquisicion = float(detalle["Coste (€)"].sum())
    transmision = titulos * precio - comision
    resultado = transmision - adquisicion
    impuesto = _impuesto_ahorro(ganancias_prev + resultado, dividendos_prev) - _impuesto_ahorro(
        ganancias_prev, dividendos_prev
    )

    st.markdown("---")
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Valor de adquisición", formatear_moneda(adquisicion))
    k2.metric("Valor de transmisión", formatear_moneda(transmision))
    k3.metric("Ganancia / Pérdida", formatear_moneda(resultado))
    k4.metric("A pagar de más" if impuesto >= 0 else "Ahorro fiscal", formatear_moneda(abs(impuesto)))
    st.metric("Neto que te queda tras impuestos", formatear_moneda(transmision - impuesto))

    if resultado < 0:
        limite = str((pd.Timestamp.today() - pd.DateOffset(months=2)).date())
        if (lotes["Fecha Lote"].astype(str) >= limite).any():
            st.warning(
                "⚠️ Has adquirido acciones de esta empresa en los últimos 2 meses: parte de la pérdida "
                "puede quedar aplazada y el ahorro calculado sería menor."
            )

    st.markdown("##### Lotes que se venderían (FIFO)")
    st.dataframe(
        detalle.style.format({"Títulos": "{:,.4f}", "Coste (€)": "{:,.2f} €"}),
        use_container_width=True, hide_index=True,
    )
    st.caption(
        "Estimación orientativa: no incluye pérdidas pendientes de años anteriores ni la regla de los "
        "2 meses en el cálculo. La retención de tus dividendos no se descuenta aquí."
    )
