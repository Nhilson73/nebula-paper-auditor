# Handoff Técnico para Auditoría Externa (Devin) — `nebula-paper-auditor`

> **Fecha:** 7 de diciembre de 2026  
> **Fecha límite oficial del hackathon:** Miércoles 9 de diciembre de 2026, 11:59 PM (hora República Dominicana, AST)  
> **Competencia:** AI Robotix Hackathon (Kaggle, participación individual)  
> **Repositorio bajo auditoría:** `Nhilson73/nebula-paper-auditor` (actualmente **`PRIVATE`**; se pasará a `PUBLIC` únicamente justo antes del envío final)  
> **Repositorio hermano (ecosistema privado comercial):** `Nhilson73/Nebula_Origin_Intelligence` (**`PRIVATE` permanente — NO tocar ni mezclar Capa 2 comercial**)

---

## 1. Contexto General y Misión del Proyecto

**Nebula** busca democratizar el acceso a la ciencia verificable y reducir la brecha tecnológica entre lo rural y lo urbano (*"Creemos que la IA debe servir para la buena vida"*).

Para competir en el **AI Robotix Hackathon** protegiendo la propiedad intelectual comercial de **Nebula Origin Intelligence™** (verticales privadas de café de especialidad, cacao fino de aroma y vino de origen), se separó limpiamente el motor universal de auditoría científica reproducible en este repositorio dedicado: **`Nhilson73/nebula-paper-auditor`**.

- **Propiedad intelectual (Regla 5 de Kaggle):** Los ganadores otorgan a AI Robotix una **Licencia No Exclusiva** sobre el código enlazado en el Writeup. Mantener `Nebula_Origin_Intelligence` privado y auditar/entregar únicamente `nebula-paper-auditor` protege 100% la IP comercial de Nebula mientras demuestra el rigor del motor universal.
- **Estilo documental obligatorio:** Todos los archivos `.md` de este repositorio están redactados en **Español Latinoamericano (`ES-419`)**, sin humo, con lenguaje claro estilo **manual para usuarios No-Code / Low-Code** (ver `README.md`, `docs/GUIA_RAPIDA_NO_CODE.md`, `RESOURCE_POLICY.md`, `docs/ARQUITECTURA.md`). Las reglas oficiales de Kaggle evalúan entregas en inglés y español por igual.

---

## 2. Reglas Críticas del Hackathon y Rúbrica de 100 Puntos

### Reglas NO negociables
1. **Regla 6(b) — Cero búsqueda web / recuperación externa:** Durante la evaluación de los jueces sobre colecciones privadas, el sistema **NUNCA** puede consultar internet, APIs bibliográficas externas ni bases externas (`allow_external_retrieval = False` permanente). Solo se permiten endpoints LLM divulgados (Anthropic / Google Gemini / OpenAI).
2. **Regla 4(c) — Cero datos de Kaggle en Git:** NUNCA commitear, subir ni redistribuir `competition_data/`, `AI_Robotix_Hackathon_Papers/`, `*.zip`, `outputs/` ni `.env`.
3. **Regla 6(d) — Divulgación completa:** Todos los modelos, versiones, proveedores, dependencias, tiempos y costos deben quedar explícitos en `README.md`, `RUN_TELEMETRY.json` y el Kaggle Writeup.
4. **Entregables obligatorios del Writeup:** Repositorio GitHub público (solo al final), instrucciones de ejecución en 1 comando/notebook, explicación técnica del sistema, **un fallo documentado (*One Documented Failure*)**, detalles de ejecución y video de 3 minutos.

### Rúbrica Oficial (100 puntos)
| Categoría | Puntos | Criterio / Penalización Fatal |
|---|---:|---|
| **Dossier Quality** | 0–30 | Detecta errores reales y sembrados en métodos, resultados, tablas y código; veredictos precisos. |
| **Traceability (1er desempate)** | 0–25 | `paper_id` + ubicación exacta (`sección`, `página`, `figura`, `tabla`, `archivo:línea`). **FATAL: una cita fabricada puntúa 0 en ese claim.** |
| **Judgment under Uncertainty** | 0–10 | Usa explícitamente `Cannot be assessed` cuando faltan datos/código en lugar de adivinar. |
| **Speed** | 0–10 | Tiempo total de ejecución por colección. |
| **Cost** | 0–10 | Costo total de cómputo + APIs por colección. |
| **Reproducibility** | 0–10 | Corre con 1 comando o notebook produciendo salida válida. **FATAL: si falta el dossier de cualquier paper, la colección puntúa 0.** |
| **Writeup Clarity** | 0–5 | Explicación clara, decisiones de diseño, fallo documentado, detalles de corrida y video. |

### Estructura exacta exigida en cada Dossier (7 secciones)
1. **Summary:** ≤ 150 palabras (forzado determinísticamente en `enforce_word_limit`).
2. **Main claims:** numeradas con valores reportados y cita exacta.
3. **Evidence check:** veredicto exacto (`Supported` / `Partially supported` / `Not supported` / `Cannot be assessed`) + citas verificadas.
4. **Data and code check:** `Verified` / `Failed` / `Could not be run` + log de ejecución en sandbox.
5. **Reporting gaps:** **`Documented Problems` estrictamente separado de `Missing Information`**.
6. **Questions for the authors:** concretas y trazables.
7. **Recommendation:** `Accept` / `Minor revision` / `Major revision` / `Reject` + confianza (`High` / `Medium` / `Low`).

Y a nivel colección (`COLLECTION_SUMMARY.md`):
- **Conflicting findings across papers** (solo entre papers distintos: `paper_a != paper_b`).
- **Studies that share the same data** (`SHA-256`, solapamiento de columnas/IDs, cohortes compartidas).
- **Further evidence needed**.

---

## 3. Estado Actual del Repositorio (`main` @ commit `7c80898`)

### Arquitectura y archivos clave
- `src/paper_auditor/cli.py` + `__main__.py`: CLI de 1 comando (`python -m paper_auditor --collection <dir> --output <dir> [--mode hybrid|deterministic]`).
- `src/paper_auditor/config.py`: `AuditorSettings` (Regla 6b: `allow_external_retrieval = False`; routing actual: `anthropic/claude-haiku-5-5` para extracción/codegen + `anthropic/claude-sonnet-5` para verificación y colección + fallback `anthropic/claude-sonnet-4-6,gemini/gemini-3.5-flash-lite` → motor local `$0.00`).
- `src/paper_auditor/ingestion/collection_loader.py`: ingesta paralela (`ThreadPoolExecutor`) de PDF (`PyMuPDF`), Excel `.xlsx`/`.xls` (motor Rust `python-calamine` + `xlrd`), CSV/TSV, R `.rda`/`.RData`/`.rds` (`rdata`), DOCX, JSON, `.Rd` y código `.py`/`.R`/`.ipynb` con numeración `file:line`.
- `src/paper_auditor/verification/sandbox.py`:
  - Guardia AST (`check_python_code_safety`) que bloquea imports de red (`requests`, `urllib`, `socket`, `httpx`) y operaciones destructivas.
  - Ejecución en subproceso aislado con directorio temporal y timeout.
  - Escáner determinista `$0.00`: discrepancias aritméticas (`n/N ≠ %`), cotas de p-values ignorando notación científica partida (`P < 10\n-16`), detección y extracción de cuerpo de PDFs de correcciones/erratas (`correction*.pdf`, `author_correction.pdf`).
- `src/paper_auditor/verification/citation_guard.py`: verificación determinista literal contra el índice local; reubica páginas corridas; elimina citas no verificadas; degrada a `Cannot be assessed` si una afirmación queda sin soporte literal.
- `src/paper_auditor/verification/cross_paper.py`: detección determinista de datos compartidos (`SHA-256`, columnas+IDs, cohortes conocidas) y conflictos cross-paper.
- `src/paper_auditor/llm/gateway.py`: LiteLLM con `litellm.drop_params = True`, `reasoning_effort="low"`, streaming (`stream=True`), `json.JSONDecoder.raw_decode` para evitar errores por caracteres extra, y soporte de variables estándar (`ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`) + alias opcionales (`NEBULA_*`).
- `src/paper_auditor/pipeline/auditor.py` y `renderer.py`:
  - Orquestador de 3 fases con cobertura 100% garantizada.
  - Fórmula **`EVR` (*Evidence Value per Resource*)** y **`CIR` (*Citation Integrity Rate*)** heredadas de `Nebula_Origin_Intelligence` y adaptadas a auditoría computacional con tasa de sandbox y penalización por alucinaciones.
- `notebooks/run_paper_auditor.ipynb`: Notebook de 1 clic para Kaggle/Colab.
- `tests/test_auditor.py`: **7/7 tests pasando**, `ruff check src tests` 100% limpio.

### Resultados reales ya verificados sobre la colección starter de 5 papers (38 archivos, 45.32 MB)
- **Modo `deterministic` (`$0.00`):** 5/5 dossiers, 5/5 scripts pasados, 60/60 citas verificadas (0 eliminadas), **27.03 s** (bajado desde 142.65 s = 5.3× más rápido).
- **Modo `hybrid` (`claude-haiku-5-5` + `claude-sonnet-5`):** 5/5 dossiers, **10/10 scripts pasados en sandbox**, **83/83 citas verificadas (0 eliminadas, CIR 100%)**, **174.27 s**, 303,628 tokens, **\$0.516 USD** (~10 centavos/paper).
- **Hallazgos reales reproducidos automáticamente:**
  - `01_Meigs_2008`: `correction.pdf` (Tabla 2 `rs864745` + Fig. 1A), Tabla 3 y Fig. 1B.
  - `02_Cohen_2018`: 11 hojas de `supplementary_tables_S1_to_S11.xlsx`, inconsistencias de encabezados entre hojas.
  - `03_Strittmatter_1993`: recalculó Z de dos proporciones (`Z ≈ 4.85–5.32` vs `Z = 2.44, P = 0.014` reportado → `Not supported`).
  - `04_Parsons_2008`: leyó binario R `ParsonsGBM08.rda`, detectó discrepancia `IDH1` en Discovery screen (4 en `GeneAlterGBM` vs 5 reportados).
  - `05_Mathys_2019`: leyó 32 hojas en 8 Excel (incluido `.xlsx` de 23 MB y `.xls`), reprodujo exactamente los 6 conteos DEG up/down de Fig. 1b y confirmó el orden invertido de columnas Y–Z reportado en `author_correction.pdf`.

---

## 4. Bugs YA Resueltos (No perder tiempo repitiéndolos)

1. `openpyxl` tardando >110 s y fallando en `.xls` → resuelto con `python-calamine` + `xlrd` + ingesta paralela (`ThreadPoolExecutor`).
2. `page.find_tables()` lento e innecesario en PyMuPDF → eliminado (ahorro ~18 s).
3. Falso positivo `P < 10\n-16` en `02_Cohen_2018` → resuelto con `_is_scientific_notation_pvalue` + test de regresión.
4. Bug de desempaquetado en colecciones de 1 solo paper (`_discover_paper_folders`) → resuelto con `_is_wrapper_dir` + test de regresión.
5. Títulos genéricos de PDF (`original article`, `Science Journals — AAAS`) → resuelto priorizando `# H1` de `README.md` y filtrando encabezados genéricos.
6. Truncado de JSON y rechazo de `temperature=0.0` en modelos diciembre 2026 (`claude-sonnet-5`, `claude-haiku-5-5`, `gemini-3.5-flash-lite`) → resuelto con `litellm.drop_params = True`, `reasoning_effort="low"`, `stream=True`, `raw_decode` y `max_tokens` ampliados (`12000`/`16000`/`8192`).
7. Auto-conflictos (`paper_a == paper_b`) en `COLLECTION_SUMMARY.md` → filtrado en `auditor.py`.

---

## 5. Alcance Exacto de la Auditoría Solicitada a Devin

### Candados obligatorios
- **NO hacer push directo a `main`.** Trabajar en una rama `audit/devin-review` y abrir un Pull Request (o entregar primero el reporte de hallazgos).
- **NO cambiar la visibilidad** de ningún repositorio (`nebula-paper-auditor` y `Nebula_Origin_Intelligence` deben seguir **`PRIVATE`**).
- **NO commitear** datos de Kaggle, `outputs/`, `.env` ni llaves API.
- **NO activar** búsqueda web ni recuperación externa (`allow_external_retrieval` debe permanecer `False`).
- **NO hacer refactors masivos** ni cambiar modelos/arquitectura sin evidencia concreta de un bug o mejora medible en la rúbrica.
- Mantener los `.md` en español **`ES-419`** accesible (No-Code / Low-Code).

### Checklist de auditoría adversarial (prioridad alta → media)
1. **Instalación limpia y reproducibilidad (10 pts):**
   - En un entorno virtual virgen, instalar `pip install -e ".[dev]"` y ejecutar:
     ```bash
     ruff check src tests
     pytest tests -v
     ```
   - Verificar que `notebooks/run_paper_auditor.ipynb` es válido y ejecutable sin errores de sintaxis/rutas.
2. **Pruebas adversariales para colecciones privadas de jueces (30 + 25 + 10 pts):**
   - **PDFs difíciles:** PDF escaneado sin capa de texto (0 chars) o PDF corrupto → ¿genera dossier con `Cannot be assessed` sin crashear?
   - **Excel complejos:** `.xlsx` con encabezados reales en fila 3–5 o celdas combinadas (como `supplementary_tables_S1_to_S11.xlsx` o `supplementary_table_02.xlsx`) → ¿podemos mejorar el perfilado/detección de fila de encabezado en `collection_loader.py` o en el prompt de codegen sin perder velocidad?
   - **Scripts de autores provistos (`.py`, `.R`, `.ipynb`):** probar un paper sintético con código `.py` correcto, uno con bug sembrado (p. ej. `ZeroDivisionError` o resultado que contradice el texto), y uno `.R` si `Rscript` no está instalado → ¿queda todo registrado claramente en `Data and Code Check` y con citas `file:line` verificadas por `CitationGuard`?
   - **CitationGuard bajo ataque:** intentar pasar citas con páginas inventadas, líneas fuera de rango, nombres de hoja inexistentes o comillas alteradas → confirmar **0 falsos negativos (0 citas fabricadas pasan)** y **mínimos falsos positivos** (citas reales con guiones de salto de línea en PDF como `dia- betes` o ligaduras `ﬁ` no deben eliminarse por error).
   - **Cross-paper (`cross_paper.py`):** probar colecciones con (a) dos papers compartiendo exactamente un CSV/Excel con distinto nombre de archivo, (b) dos papers compartiendo IDs de pacientes o cohorte, y (c) dos papers con hallazgos opuestos sobre la misma variable → confirmar detección precisa y **0 falsos positivos**.
3. **Seguridad del Sandbox (`sandbox.py`):**
   - Probar intentos de bypass del AST guard (`__import__("urllib.request")`, `importlib.import_module("socket")`, `os.system(...)`, `eval(...)`, `exec(...)`, `open("/etc/passwd")`, `Path("../../secret").read_text()`, bucles infinitos). Si alguno pasa el AST guard actual, endurecerlo y agregar test unitario.
4. **Coherencia de EVR / CIR y documentación ES-419:**
   - Revisar `compute_evidence_value_per_resource` en `auditor.py`, validar que no haya división por cero ni bordes raros (`0` claims, `0` scripts, `0` citas).
   - Revisar enlaces internos de `README.md`, `RESOURCE_POLICY.md`, `docs/GUIA_RAPIDA_NO_CODE.md` y `docs/ARQUITECTURA.md` (cero links rotos).
5. **Auditoría de aislamiento de IP (ecosistema Nebula):**
   - Confirmar mediante búsqueda en todo `nebula-paper-auditor` que **no existe ninguna referencia filtrada** a ontologías privadas, recetas, clientes o código propietario de Capa 2 de `Nebula_Origin_Intelligence` (café, cacao, vino, OriginBlok interno).

---

## 6. Formato de Entregable Esperado de Devin

1. **Resumen Ejecutivo:** evaluación honesta contra la rúbrica de 100 puntos (puntaje estimado por rubro y brechas concretas).
2. **Lista Priorizada de Hallazgos** (`Crítico` / `Alto` / `Medio` / `Bajo`) con `archivo:línea` exacto.
3. **Pull Request limpio en `audit/devin-review`** con únicamente los fixes de alto impacto + pruebas unitarias nuevas, pasando:
   ```bash
   ruff check src tests
   pytest tests -v
   ```

*(Nota operativa: eliminar o archivar este archivo `docs/HANDOFF_DEVIN_AUDIT.md` antes de cambiar la visibilidad del repositorio a `PUBLIC` justo antes de la entrega final en Kaggle.)*
