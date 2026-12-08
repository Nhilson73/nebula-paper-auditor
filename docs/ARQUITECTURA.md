# Arquitectura Técnica — Nebula Paper Auditor

> Diseñada bajo los principios de **trazabilidad determinista**, **reproducción computacional real** y **eficiencia de recursos (`EVR`)** del ecosistema Nebula.

---

## 1. Flujo Completo de Auditoría (0% Búsqueda Web — Regla 6b)

```mermaid
flowchart TD
    A["Colección Local (PDFs, Excel .xlsx/.xls, CSV, R .rda, Código .py/.R)"] --> B["Ingesta Paralela (ThreadPoolExecutor + PyMuPDF + Calamine Rust + rdata)"]
    B --> C["Chequeos Deterministas ($0.00): Aritmética, Cotas p-value, Erratas, Sandbox de código provisto"]
    C --> D["Fase 1 — Claude Haiku 5.5 ($0.10/1M): Extracción de Claims + Síntesis de Script Python (_verify.py)"]
    D --> E["Sandbox Aislado AST-Guard: Ejecuta _verify.py sin red ni operaciones destructivas"]
    E --> F["Fase 2 — Claude Sonnet 5 ($2.00/1M): Auditoría científica profunda (Texto + Tablas + Erratas + STDOUT Sandbox)"]
    F --> G["Fase 3 — CitationGuard Determinista + Límite ≤150 palabras + Cálculo EVR/CIR"]
    G --> H["Dossier por Paper (.md + .json) — Cobertura 100% Garantizada"]
    H --> I["Análisis Cross-Paper: Datos compartidos (SHA-256/IDs/Cohortes) + Conflictos entre papers distintos"]
    I --> J["COLLECTION_SUMMARY.md + RUN_TELEMETRY.json"]
```

---

## 2. Los 5 Invariantes Anti-Alucinación (No Negociables)

Heredados de la Capa 1 universal de **Nebula Origin Intelligence™**:

1. **Sin cita literal verificada, no pasa el filtro (`CitationGuard`):**
   - Cada `Citation` (`paper_id`, `file`, `page`/`sheet`/`line`, `quote`) se valida de forma determinista contra el índice local en [`citation_guard.py`](../src/paper_auditor/verification/citation_guard.py).
   - La frase citada debe aparecer **literal y en el mismo orden** en el archivo. Solo se toleran mayúsculas, espacios, ligaduras (`ﬁ`), comillas/guiones tipográficos, variantes tipográficas equivalentes de desigualdad (`≤`/`⩽`/`<=`, `≥`/`⩾`/`>=`, `≠`/`!=` — bloqueando siempre inversiones de sentido como `≤` por `≥`), guiones al final de línea (se aceptan unida, `downregu-` + `lated` → `downregulated`, o compuesta, `rank-` + `sum` → `rank-sum`; entre dos números el guion es un rango, `12-` + `15` → `12-15`) y elipsis `...` entre fragmentos literales. Una cita con números cambiados, desigualdades invertidas o texto inventado al final se elimina.
   - En tablas, la frase se busca en encabezados, filas de muestra, resúmenes e IDs indexados (y en todas las filas crudas si el archivo es pequeño: CSV ≤ 256 KB o Excel ≤ 200 filas por hoja). En código, el rango `line_start`–`line_end` debe existir completo.
   - Si el número de página está corrido, se reubica automáticamente a la página real verificada. Si el archivo o la frase no existen, la cita se elimina y se registra en `stripped_unverified_citations`.
   - Si una afirmación marcada como `Supported` o `Partially supported` queda sin citas verificadas, el sistema la degrada obligatoriamente a **`Cannot be assessed`**.
2. **Aislamiento total de red y seguridad del Sandbox (2 capas):**
   - **Capa 1 — filtro rápido (`ast.parse`):** antes de ejecutar cualquier script (provisto o sintetizado), [`sandbox.py`](../src/paper_auditor/verification/sandbox.py) rechaza importaciones de red/procesos (`requests`, `urllib`, `socket`, `subprocess`, `importlib`, `builtins`, `ctypes`) y llamadas como `eval`, `exec`, `__import__`, `os.system` u `os.exec*`.
   - **Capa 2 — guardia en tiempo de ejecución (*audit hook* de Python, PEP 578):** aunque el código esté ofuscado (por ejemplo `getattr(os, "sys" + "tem")`), el intérprete bloquea en vivo cualquier conexión de red, la creación de procesos, la lectura de archivos fuera de la carpeta del paper (por ejemplo tu carpeta personal o `.env`) y cualquier escritura, borrado o movimiento fuera del sandbox.
   - El script corre sobre una **copia temporal** de la carpeta del paper, con `timeout` estricto y **sin llaves API**: se eliminan del entorno todas las variables con `KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `CREDENTIAL` o `AUTH` (también para los scripts R).
   - *Límite conocido:* la guardia vive dentro de Python. El código nativo (extensiones C o el motor R) no pasa por ella: R solo recibe el entorno limpio y el `timeout`. Para colecciones de terceros no confiables, corre el auditor dentro de un contenedor sin red (por ejemplo, el notebook de Kaggle con Internet desactivado).
3. **Separación estricta de problemas vs. faltantes:**
   - El esquema Pydantic [`ReportingGaps`](../src/paper_auditor/schemas.py) obliga a separar `documented_problems` (errores verificados, erratas oficiales, discrepancias numéricas) de `missing_information` (código o datos crudos no provistos).
4. **Cobertura 100% garantizada sin caídas:**
   - Ningún fallo de red, cuota, control bytes o formato puede dejar un paper sin dossier: cada paper corre protegido por parsing JSON tolerante (`strict=False` como respaldo) y una cascada de fallback (`claude-sonnet-5 → claude-sonnet-4-6 → gemini-3.5-flash-lite → motor determinista local $0.00`), más un fast-path `$0.00` si un PDF escaneado queda sin capa de texto cuando no hay OCR local.
5. **Auditoría cuantitativa completa (`RUN_TELEMETRY.json`):**
   - Cada ejecución registra modelos configurados vs. realmente usados, latencia, tokens, costo USD estimado, `CIR` (*Citation Integrity Rate*) y `EVR` (*Evidence Value per Resource*).

---

## 3. Mapa de Módulos del Código

```text
src/paper_auditor/
├── cli.py                       # Comando único CLI: python -m paper_auditor
├── config.py                    # Configuración Pydantic Settings (Regla 6b: allow_external_retrieval=False)
├── schemas.py                   # Contratos Pydantic v2 exactos para la rúbrica de 7 secciones + EVR/CIR
├── ingestion/
│   ├── collection_loader.py     # Carga paralela: PDF (cuerpo 85k sin References, títulos por fuente, OCR offline thread-safe con _OCR_LOCK), Excel (calamine Rust), CSV/TSV, R (.rda), DOCX, código
│   └── tables.py                # Promoción automática de filas de encabezado (header_row_index) en hojas Excel/CSV con títulos arriba
├── llm/
│   └── gateway.py               # Gateway model-agnostic con LiteLLM, streaming, raw_decode, fallback JSON tolerante y cero-caídas
├── verification/
│   ├── sandbox.py               # Guardia AST + PEP 578, sandbox subprocess (.py/.R/.ipynb), escáner aritmético/p-values y detector de erratas
│   ├── citation_guard.py        # Verificador determinista literal 0% alucinaciones (guiones _HYPHEN_BREAK, desigualdades Unicode y tablas)
│   └── cross_paper.py           # Detección de datos compartidos (SHA-256, columnas/IDs, cohortes) y conflictos deduplicados
└── pipeline/
    ├── auditor.py               # Orquestador híbrido de 3 fases, fast-path 0-text y cálculo oficial EVR/CIR
    └── renderer.py              # Generador limpio de Markdown (Dossiers + Collection Summary)
```

---

## 4. Relación con el Ecosistema Nebula

- **`nebula-paper-auditor` (este repositorio):** Motor científico abierto y universal de verificación reproducible de artículos, datos y código (Capa 1), diseñado para democratizar el rigor científico y competir en el **AI Robotix Hackathon**.
- **Verticales privadas de Nebula (Capa 2):** Las ontologías comerciales específicas de origen (café de especialidad, cacao fino de aroma, vino de origen y trazabilidad de finca) permanecen separadas y privadas, demostrando una arquitectura limpia y modular sin mezclar propiedad intelectual comercial con el motor científico universal.


## 5. Configuración segura para evaluación offline

La configuración predeterminada del CLI es `deterministic`: procesa los archivos locales sin llamadas a modelos alojados ni recuperación externa. El modo `hybrid` requiere acceso a APIs de modelos y debe activarse de forma explícita; no debe usarse en una evaluación que exija ejecución Kaggle sin red. El notebook de Kaggle debe fijar `MODE = "deterministic"` para mantener esta garantía, incluso si el entorno contiene secretos de API.
