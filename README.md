# Nebula Paper Auditor — Auditor Científico Reproducible de Papers, Datos y Código

> **Parte del ecosistema abierto de Nebula** · *Democratizamos el acceso a la ciencia verificable para reducir la brecha tecnológica entre lo rural y lo urbano.*  
> **Creemos que la IA debe servir para la buena vida.**
>
> **Nuestra tesis:** no basta con resumir un artículo con IA. Cada afirmación debe comprobarse contra los datos y el código reales, y el reporte debe mostrar la evidencia exacta, línea por línea.

---

## ¿Qué hace esta herramienta? (Explicado en 30 segundos, sin jerga)

Casi todas las herramientas de IA sobre artículos científicos hacen lo mismo: **resumen el PDF y te dan la razón**, aunque el artículo tenga errores de cálculo, tablas inconsistentes o datos faltantes.

**Nebula Paper Auditor hace lo contrario:** actúa como un **revisor científico riguroso y reproducible**. Le entregas una carpeta con artículos científicos (`.pdf`), sus tablas (`.xlsx`, `.xls`, `.csv`, `.tsv`, `.rda` de R), suplementos y código (`.py`, `.R`, `.ipynb`), y el sistema —**sin conectarse nunca a internet ni buscar en la web**— hace 5 cosas automáticamente:

1. **Lee todos los documentos y datos locales** (incluidos artículos extensos de hasta 85,000 caracteres sin cortar resultados al omitir la bibliografía, títulos recuperados por tamaño de fuente, PDFs escaneados antiguos mediante OCR local 100% offline con Tesseract cuando está disponible, Excel pesados de 23 MB, `.xls` heredados y binarios `.rda` de R) registrando páginas, secciones y huellas digitales `SHA-256`.
2. **Re-ejecuta el análisis en un laboratorio aislado (*sandbox*)**: corre el código incluido por los autores y además genera y ejecuta scripts Python reproducibles para recalcular conteos, porcentajes, pruebas estadísticas y revisar si existen erratas publicadas.
3. **Bloquea cualquier cita inventada (`CitationGuard`)**: antes de escribir el reporte final, cada cita (`paper_id | archivo | página/hoja/línea | frase literal`) se verifica de forma determinista contra los archivos originales (preservando signos, decimales y operadores matemáticos `≤`/`⩽`/`≥`/`⩾`/`≠`). Si una frase no existe textualmente, se elimina. **0% citas inventadas.**
4. **Distingue honestamente lo que NO se puede verificar**: si faltan los datos crudos o el código, nunca adivina ni "rellena" — marca explícitamente la afirmación como **`Cannot be assessed`** y separa los **problemas documentados** de la **información faltante**.
5. **Genera un Dossier completo por paper + un Resumen de toda la colección**, incluyendo estudios que comparten datos, hallazgos contradictorios y el puntaje de eficiencia **`EVR`** (*Evidence Value per Resource*).

> **¿No programas o prefieres un manual paso a paso sin tecnicismos?**  
> Empieza aquí: **[Guía Rápida (No-Code / Low-Code)](./docs/GUIA_RAPIDA_NO_CODE.md)**  
> O ejecútalo en 1 clic desde Kaggle / Colab: **[Notebook Reproducible (`notebooks/run_paper_auditor.ipynb`)](./notebooks/run_paper_auditor.ipynb)**

---

## Por qué existe Nebula

Un centro de investigación con presupuesto millonario tiene equipos enteros para auditar papers, validar tablas y re-ejecutar estadísticas. Un investigador universitario en Latinoamérica, una cooperativa agrícola rural, un hospital regional o un estudiante independiente **no tiene ese equipo**.

El objetivo de **Nebula** es llevar ese mismo nivel de rigor científico y trazabilidad verificable a cualquier persona, **incluso con $0 de presupuesto** (modo `deterministic` 100% local y gratuito) o por **~12 centavos de dólar por paper** (modo `hybrid` con reproducción computacional completa). Las decisiones quedan documentadas y cada cita se verifica de forma literal antes de mostrarla.

---

## Inicio Rápido en 1 Solo Comando (Reproducibilidad Total)

Funciona en Linux, macOS, Windows o Kaggle Notebooks (Python 3.11+):

```bash
# 1. Instalar en un entorno virtual limpio
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

# 2. (Opcional) Configurar llaves API — si omites este paso, corre 100% GRATIS ($0.00)
cp .env.example .env

# 3. Auditar cualquier colección científica con UN solo comando (0 búsqueda web — Regla 6b)
python -m paper_auditor --collection /ruta/a/tu_coleccion --output ./outputs
```

*(Para forzar el modo 100% offline y gratuito `$0.00`, añade `--mode deterministic`.)*

### Qué archivos genera automáticamente

```text
outputs/
├── dossiers/
│   ├── <paper_id>_dossier.md       # Dossier oficial de 7 secciones (1 por paper, 100% garantizado)
│   └── <paper_id>_dossier.json     # Versión estructurada auditable por máquina
├── reproduction_scripts/
│   ├── <paper_id>_data_profile.py  # Script determinista de perfilado y verificación de tablas
│   └── <paper_id>_verify.py        # Script Python reproducible generado y ejecutado en sandbox
├── COLLECTION_SUMMARY.md           # Conflictos entre papers, datos compartidos, evidencia faltante y EVR
├── COLLECTION_SUMMARY.json
└── RUN_TELEMETRY.json              # Modelos reales, tiempo exacto, tokens, costo USD, CIR y EVR
```

---

## Métrica de Eficiencia `EVR` (*Evidence Value per Resource*) — Heredada de Nebula

En Nebula creemos que **no gana quien quema más tokens ni paga la factura más alta de IA: gana quien produce mejor evidencia verificable usando menos recursos** (ver [RESOURCE_POLICY.md](./RESOURCE_POLICY.md)).

Cada dossier y cada colección calcula automáticamente dos métricas auditables:

1. **Tasa de Integridad de Citas (`CIR`):**
   ```text
   CIR = Citas literales verificadas / (Citas verificadas + Citas eliminadas por no existir)
   ```
2. **Valor de Evidencia por Recurso (`EVR`):**
   ```text
                        Claims evaluados × Calidad de evidencia
   EVR = ───────────────────────────────────────────────────────────────────────────
          1  +  (Tokens / 1,000)  +  Llamadas LLM  +  (Costo USD × 100)
   ```
   *Donde `Calidad de evidencia = CIR × (0.7 + 0.3 × Tasa de scripts exitosos en sandbox) − 0.25 × (1 − CIR)`.*

### Comparativa real (paper de 8 claims verificables, 2 scripts en sandbox)

| Enfoque | Llamadas LLM | Tokens | Citas inventadas | Costo USD | `CIR` | **`EVR`** | Resultado |
|---|---:|---:|---:|---:|---:|---:|---|
| **RAG típico (LLM para todo, sin sandbox)** | 25 | 90,000 | 4 | $0.45 | 75.0% | **0.028** | Más costo, más tokens y citas sin verificar |
| **Nebula `hybrid` (Haiku 5.5 + Sonnet 5 + Sandbox)** | **2** | 44,205 | **0** | **$0.08** | **100.0%** | **0.145** | **5.2× más evidencia por recurso + reproducción verificada** |
| **Nebula `deterministic` (100% local, gratis)** | **0** | **0** | **0** | **$0.00** | **100.0%** | **8.000** | **Costo $0.00, auditable y en segundos** |

---

## Resultados Reales Medidos sobre la Colección Oficial de 5 Papers (38 archivos, 45.32 MB)

*(Medición final verificada tras PR #1–#12: cuerpo PDF completo hasta `85k` chars omitiendo `References` + títulos recuperados por tamaño de fuente + `CitationGuard` estricto por tokens completos con guiones compuestos `_HYPHEN_BREAK` y desigualdades Unicode `≤`/`⩽`/`≥`/`⩾`/`≠` + OCR local 100% offline con Tesseract para escaneos + guardia PEP 578 `_RUNTIME_GUARD` + **93 pruebas automáticas**).*

| Modo | Dossiers generados | Scripts en sandbox aprobados | Citas verificadas (interceptadas por `CitationGuard`) | Integridad pre-filtro (`CIR`) | Citas fabricadas en salida | `EVR` prom. | Tiempo total | Tokens | Costo real (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`hybrid`** (`claude-haiku-5-5` + `claude-sonnet-5`) | **5 / 5** | **10 / 10** | **96 (4 bloqueadas)** | **96.0%** | **0** | **0.0982** | **168.24 s** | 393,123 | **$0.622** (~$0.12/paper) |
| **`deterministic`** (100% offline, sin API keys) | **5 / 5** | **5 / 5** | **60 (0 bloqueadas)** | **100.0%** | **0** | **12.0000** | **33.65 s** | 0 | **$0.000** |

*Nota metodológica:* bajo el `CitationGuard` estricto por tokens completos y lectura de cuerpo íntegro (`85k` chars), **5/5 títulos reales fueron recuperados automáticamente**, **3 de los 5 papers alcanzaron `CIR = 100.0%`** (Meigs, Strittmatter y Parsons) y el guardia interceptó únicamente **4 citas no literales** en toda la colección antes de escribir los dossiers (degradando automáticamente cualquier afirmación sin soporte literal a `Cannot be assessed`), garantizando **0 citas fabricadas en salida**. Adicionalmente, el sistema fue sometido a stress-testing sobre **10 PDFs reales adicionales** de 6 disciplinas (fermentación agrícola, física matemática de 55 páginas, teoría de tipos homotópica y fotocopias escaneadas de 1980/1982/1995).

### Hallazgos reales que el sistema verificó computacionalmente por sí solo
- **`01_Meigs_2008_Type_2_Diabetes` (NEJM):** Detectó la errata oficial en `supplements/correction.pdf` (Tabla 2 `rs864745` `P = 4.6×10⁻⁵` y error en curvas de Figura 1A), verificó Tabla 3 y Figura 1B (**`CIR 100.0%`**, `EVR 0.1178`), y marcó los datos individuales restringidos de Framingham como no reproducibles sin datos crudos.
- **`02_Cohen_2018_CancerSEEK` (Science):** Con detección automática de encabezados Excel (`header_row_index`) y guiones compuestos (`61-\namplicon`), procesó las 11 hojas de `supplementary_tables_S1_to_S11.xlsx` (`CIR 95.5%`, `EVR 0.0893`) y detectó la brecha crítica donde Tabla S4 omite la cohorte completa de 812 controles sanos necesaria para verificar la especificidad (`7/812`).
- **`03_Strittmatter_1993_APOE_Alzheimers` (PNAS):** Recalculó la prueba Z de dos proporciones desde los datos del propio artículo (`0.50 ± 0.06` vs `0.16 ± 0.03`), obteniendo **`Z = 5.07`** frente al **`Z = 2.44, P = 0.014`** reportado (`Not supported`), verificó la Tabla 1 exacta (**`CIR 100.0%`**, `EVR 0.1408`) y marcó la microscopía cualitativa como `Cannot be assessed`.
- **`04_Parsons_2008_Glioblastoma` (Science):** Cargó el objeto binario de R `data/ParsonsGBM08.rda` mediante `rdata`, verificó supervivencia `IDH1` y Tabla 2 (**`CIR 100.0%`**, `EVR 0.1097`), y detectó la discrepancia entre el texto (`22` tumores, `5` mutados en `IDH1`) y los objetos de datos suministrados (`23` muestras, `4` mutados en `IDH1`).
- **`05_Mathys_2019_Alzheimers_Single_Cell` (Nature):** Procesó las 32 hojas de los 8 archivos Excel (incluidos `supplementary_table_02.xlsx` de 23 MB y el `.xls` heredado, `CIR 86.4%`, `EVR 0.0334`), detectó el erratum de columnas intercambiadas en Supplementary Table 2 y señaló la discrepancia no resuelta de conteos DEG (`1,031` reportados frente a `3,772` en tablas crudas).

---

## Modelos, Dependencias y Política de Red Divulgados (Reglas 6b y 6d)

- **Búsqueda web / recuperación externa:** **DESACTIVADA permanentemente** (`allow_external_retrieval = False`). Toda evidencia proviene exclusivamente de la carpeta suministrada en `--collection`.

| Componente | Modelo / Librería | Propósito |
|---|---|---|
| Extracción rápida y síntesis de código Python | `anthropic/claude-haiku-5-5` (Anthropic API vía LiteLLM) | Extracción de afirmaciones principales y generación de scripts reproducibles (`$0.10 / 1M` tokens de entrada) |
| Auditoría científica profunda y síntesis de colección | `anthropic/claude-sonnet-5` (Anthropic API vía LiteLLM) | Crítica metodológica, detección de errores sembrados, veredictos y recomendaciones (`$2.00 / 1M` tokens de entrada) |
| Cadena de respaldo automática | `anthropic/claude-sonnet-4-6` → `gemini/gemini-3.5-flash-lite` → Motor determinista local (`$0.00`) | Garantiza 0 caídas y 100% de cobertura de dossiers |
| Parseo local, OCR offline y sandbox estadístico | `PyMuPDF` (+ `Tesseract OCR` local opcional sin red), `pandas`, `python-calamine` (motor Rust), `xlrd`, `openpyxl`, `rdata`, `scipy`, `scikit-learn`, `python-docx`, `rank-bm25` | Lectura offline de PDF (incluidos escaneos), Excel/CSV/R/DOCX/código y ejecución aislada |

---

## Un Fallo Documentado (*One Documented Failure* — Entregable Obligatorio)

### Caso observado: Quiebre de línea en notación científica (`02_Cohen_2018_CancerSEEK`) y encabezados heterogéneos en Excel
1. **Qué falló en la primera corrida (v1):**
   - En `02_Cohen_2018_CancerSEEK/paper.pdf` (página 3), el formato en dos columnas de *Science* dividió el valor p en notación científica `P < 10^-16` en dos líneas (`P < 10\n-16`). Nuestro escáner determinista (`_PVAL_RE`) leyó solo `10` y disparó un **falso positivo de "p-value inválido fuera de [0, 1]"**.
   - Además, en `02_Cohen_2018_CancerSEEK/data/supplementary_tables_S1_to_S11.xlsx`, las hojas usan encabezados con mayúsculas distintas (`'Tumor type'` vs `'Tumor Type'`) y filas combinadas de títulos, lo que produjo errores parciales `CHECK_ERR` en el script sintetizado al cruzar hojas automáticamente.
   - En paralelo, al leer `05_Mathys_2019/data/supplementary_table_02.xlsx` (23 MB) y `supplementary_table_08.xls` con `openpyxl`, la corrida tardó **142.65 s** y falló al abrir el formato heredado `.xls`.
2. **Causa raíz:**
   - La expresión regular de p-values ignoraba exponentes superíndices partidos por salto de línea; el parseo de Excel dependía de Python puro (`openpyxl`) en lugar de un motor nativo; y los scripts generados asumían encabezados normalizados en la fila 0.
3. **Corrección aplicada y limitación honesta actual:**
   - Implementamos `_is_scientific_notation_pvalue` en [`sandbox.py`](./src/paper_auditor/verification/sandbox.py) con prueba de regresión en [`tests/test_auditor.py`](./tests/test_auditor.py) → **0 falsos positivos** desde v2 en adelante.
   - Migramos el lector tabular al motor Rust **`python-calamine` + `xlrd`** con carga paralela por paper → el tiempo determinista cayó de **142.65 s a 27.03 s (5.3× más rápido)** y `.xls` ahora parsea con **0 errores**.
   - Encapsulamos cada bloque del script sintetizado en `try/except` independientes para que una anomalía de encabezados en una hoja no detenga el resto de verificaciones, marcando honestamente lo no verificable como `Partially supported` / `Cannot be assessed`. *(Limitación abierta: libros de Excel científicos con encabezados multi-fila combinados pueden requerir normalización manual de encabezados para cobertura del 100% por subgrupo.)*

---

## Documentación del Proyecto (ES-419, No-Code y Técnica)

- **[Guía Rápida (No-Code / Low-Code)](./docs/GUIA_RAPIDA_NO_CODE.md)** — Empieza aquí si no programas.
- **[Política de Recursos y Fórmula EVR](./RESOURCE_POLICY.md)** — Cómo maximizamos rigor con el menor costo posible.
- **[Arquitectura Técnica](./docs/ARQUITECTURA.md)** — Diagrama completo, sandbox seguro e invariantes anti-alucinación.
- **[Reglas de colaboración entre agentes (AGENTS.md)](./AGENTS.md)** — Quién hace qué (Antigravity integra y valida con Kaggle; Devin desarrolla con datos sintéticos), ramas, credenciales y traspasos.
- **[Resultado de la Auditoría Adversarial (Devin)](./docs/AUDITORIA_DEVIN.md)** — Qué se corrigió, con qué prueba, y qué queda pendiente (coordinación Devin/Antigravity).
- **[Notebook Reproducible en 1 Clic](./notebooks/run_paper_auditor.ipynb)** — Listo para ejecutar en Kaggle o Google Colab.

## Desarrollo y Pruebas Automáticas

```bash
pip install -e ".[dev]"
ruff check src tests
pytest tests -v
```
