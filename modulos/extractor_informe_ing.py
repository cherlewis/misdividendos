# ... existing code ...
def _parsear_pdfs_informe_ing(archivos_pdf, mapa_isin_empresa: dict, ejercicio_defecto: int):
    """
    Extrae filas de dividendos / rendimientos del Informe Fiscal de ING.
    Prioriza tablas (pdfplumber) y usa respaldo regex sobre texto normalizado.
    """
    registros = []
    errores = []

    patron_linea = re.compile(
        r"(?P<empresa>[A-Z0-9][A-Z0-9\s\.\-&/]+?)\s+"
        r"(?P<fecha>\d{2}/\d{2}/\d{4})\s+"
        r"(?P<concepto>DIVIDENDO(?:\s+STOCK)?|STOCK\s+DIVIDEND|RENDIMIENTO|CUP[ÓO]N)\s+"
        r"(?P<bruto>\d{1,3}(?:\.\d{3})*,\d{2})\s+"
        r"(?P<ret_ori>\d{1,3}(?:\.\d{3})*,\d{2})\s+"
        r"(?P<ret_des>\d{1,3}(?:\.\d{3})*,\d{2})"
        r"(?:\s+\((?P<isin>[A-Z]{2}[A-Z0-9]{10})\))?",
        re.IGNORECASE,
    )

    for archivo in archivos_pdf:
        try:
            encontrados = 0
            with pdfplumber.open(archivo) as pdf:
                for idx_p, pagina in enumerate(pdf.pages, start=1):
                    texto_plano = pagina.extract_text() or ""
                    tablas = pagina.extract_tables() or []

                    # 1) Intento estructurado por tablas
                    for tabla in tablas:
                        for fila in tabla:
                            if not fila:
                                continue
                            celdas = [re.sub(r"\s+", " ", str(c or "")).strip() for c in fila]
                            texto_fila = " ".join(celdas).upper()
                            if not any(k in texto_fila for k in ("DIVIDENDO", "STOCK DIVIDEND", "CUPÓN", "CUPON")):
                                continue

                            m_isin = re.search(r"\b([A-Z]{2}[A-Z0-9]{10})\b", texto_fila)
                            isin = m_isin.group(1) if m_isin else ""

                            m_fecha = re.search(r"\b(\d{2}/\d{2}/\d{4})\b", texto_fila)
                            fecha_sql = ""
                            ejercicio = ejercicio_defecto
                            if m_fecha:
                                try:
                                    dt = datetime.strptime(m_fecha.group(1), "%d/%m/%Y")
                                    fecha_sql = dt.strftime("%Y-%m-%d")
                                    ejercicio = dt.year
                                except Exception:
                                    fecha_sql = m_fecha.group(1)

                            importes = [
                                round(float(euro_a_numero(x)), 2)
                                for x in re.findall(r"\b\d{1,3}(?:\.\d{3})*,\d{2}\b", texto_fila)
                            ]
                            if len(importes) < 2:
                                continue

                            bruto = abs(importes[0])
                            ret_ori = abs(importes[1]) if len(importes) >= 3 else 0.0
                            ret_des = abs(importes[2]) if len(importes) >= 3 else abs(importes[1])

                            empresa_db = mapa_isin_empresa.get(isin, "")
                            empresa_raw = empresa_db or next(
                                (c for c in celdas if len(c) > 3 and not re.match(r"^[\d\.,\s€]+$", c)),
                                isin or "DESCONOCIDA",
                            )
                            empresa = re.sub(r"\s*\([A-Z]{2}[A-Z0-9]{10}\)", "", empresa_raw).strip().upper()
                            concepto = "STOCK DIVIDEND" if "STOCK DIVIDEND" in texto_fila else "DIVIDENDO"
                            pais = _inferir_pais_por_isin(isin, empresa)
                            ret_recup = _calcular_retencion_recuperable(pais, bruto, ret_ori)

                            registros.append(
                                {
                                    "Guardar": True,
                                    "Archivo": archivo.name,
                                    "Página": idx_p,
                                    "ejercicio_fiscal": int(ejercicio),
                                    "fecha": fecha_sql,
                                    "isin": isin,
                                    "empresa": empresa[:250],
                                    "pais": pais,
                                    "concepto": concepto,
                                    "importe_bruto": bruto,
                                    "retencion_origen": ret_ori,
                                    "retencion_destino": ret_des,
                                    "retencion_recuperable": ret_recup,
                                }
                            )
                            encontrados += 1

                    # 2) Respaldo por texto plano si no hubo filas en tablas
                    if encontrados == 0 and texto_plano.strip():
                        texto_limpio = re.sub(r"\s+", " ", texto_plano)
                        for m in patron_linea.finditer(texto_limpio):
                            isin = (m.group("isin") or "").strip().upper()
                            fecha_raw = m.group("fecha")
                            try:
                                dt = datetime.strptime(fecha_raw, "%d/%m/%Y")
                                fecha_sql = dt.strftime("%Y-%m-%d")
                                ejercicio = dt.year
                            except Exception:
                                fecha_sql = fecha_raw
                                ejercicio = ejercicio_defecto

                            bruto = round(abs(float(euro_a_numero(m.group("bruto")))), 2)
                            ret_ori = round(abs(float(euro_a_numero(m.group("ret_ori")))), 2)
                            ret_des = round(abs(float(euro_a_numero(m.group("ret_des")))), 2)
                            empresa = (mapa_isin_empresa.get(isin) or m.group("empresa")).strip().upper()
                            pais = _inferir_pais_por_isin(isin, empresa)
                            ret_recup = _calcular_retencion_recuperable(pais, bruto, ret_ori)

                            registros.append(
                                {
                                    "Guardar": True,
                                    "Archivo": archivo.name,
                                    "Página": idx_p,
                                    "ejercicio_fiscal": int(ejercicio),
                                    "fecha": fecha_sql,
                                    "isin": isin,
                                    "empresa": empresa[:250],
                                    "pais": pais,
                                    "concepto": m.group("concepto").strip().upper(),
                                    "importe_bruto": bruto,
                                    "retencion_origen": ret_ori,
                                    "retencion_destino": ret_des,
                                    "retencion_recuperable": ret_recup,
                                }
                            )
        except Exception as e:
            errores.append(f"{archivo.name}: {e}")
        finally:
            gc.collect()

    return registros, errores


def mostrar_extractor_ing():
# ... existing code ...
                if payload:
                    supabase.table(Tablas.INFORME_ING).insert(payload).execute()
                    st.success(f"✅ Guardados {len(payload)} registros (omitidos {omitidos} duplicados).")
                    st.session_state.pop("ing_ext_firma", None)
                    st.session_state.pop("ing_ext_filas", None)
                    st.session_state.pop("ing_ext_errores", None)
                    time.sleep(1.2)
                    st.rerun()
                else:
                    st.info(f"ℹ️ Todos los registros ({omitidos}) ya existían en `{Tablas.INFORME_ING}`.")
            except Exception as e:
                st.error(f"❌ Error al guardar en `{Tablas.INFORME_ING}`: {e}")
