# Arquitectura Técnica — Nebula Paper Auditor

> Diseñada bajo los principios de **trazabilidad determinista**, **reproducción computacional real** y **eficiencia de recursos (`EVR`)** del ecosistema Nebula.

---

## 1. Flujo Completo de Auditoría (Regla 5.a.ii + Firewall Regla 5.b)

```mermaid
flowchart TD
    A["Colección Local (PDFs, Excel .xlsx/.xls, CSV, R .rda, Código .py/.R)"] --> B["Ingesta Paralela (ThreadPoolExecutor + PyMuPDF + Calamine Rust + rdata)"]
    B --> B2["Recuperador de Recursos Citados (Regla 5.a.ii): GitHub/GitLab/Zenodo/Figshare/OSF/Dryad/GEO + Firewall Regla 5.b + Anti-SSRF"]
    B2 --> C["Chequeos Deterministas ($0.00): Aritmética, Cotas p-value, Erratas locales (5.a.i), Sandbox de código provisto/recuperado"]
    C --> D["Fase 1 — Claude Haiku 5.5 ($0.10/1M): Extracción de Claims + Síntesis de Script Python (_verify.py)"]
    D --> E["Sandbox Aislado AST + PEP 578: Ejecuta _verify.py sin red ni operaciones destructivas"]
    E --> F["Fase 2 — Claude Sonnet 5 ($2.00/1M): Auditoría científica profunda (Texto + Tablas + fetched/ + Erratas + STDOUT Sandbox)"]
    F --> G["Fase 3 — CitationGuard Determinista + Límite ≤150 palabras + Cálculo EVR/CIR"]
    G --> H["Dossier por Paper (.md + .json) — Cobertura 100% Garantizada"]
    H --> I["Análisis Cross-Paper: Datos compartidos (SHA-256/IDs/Cohortes) + Conflictos entre papers distintos"]
    I --> J["COLLECTION_SUMMARY.md + RUN_TELEMETRY.json"]
```

---

## 2. Los 6 Invariantes Anti-Alucinación y Cumplimiento (No Negociables)

Heredados de la Capa 1 universal de **Nebula Origin Intelligence™**:

1. **Sin cita literal verificada, no pasa el filtro (`CitationGuard`):**
   - Cada `Citation` (`paper_id`, `file`, `page`/`sheet`/`line`, `quote`) se valida de forma determinista contra el índice local (tanto archivos de la carpeta original como archivos recuperados bajo `fetched/`) en [`citation_guard.py`](../src/paper_auditor/verification/citation_guard.py).
   - La frase citada debe aparecer **literal y en el mismo orden** en el archivo. Solo se toleran mayúsculas, espacios, ligaduras (`ﬁ`), comillas/guiones tipográficos, variantes tipográficas equivalentes de desigualdad (`≤`/`⩽`/`<=`, `≥`/`⩾`/`>=`, `≠`/`!=` — bloqueando siempre inversiones de sentido como `≤` por `≥`), guiones al final de línea (se aceptan unida, `downregu-` + `lated` → `downregulated`, o compuesta, `rank-` + `sum` → `rank-sum`; entre dos números el guion es un rango, `12-` + `15` → `12-15`) y elipsis `...` entre fragmentos literales. Una cita con números cambiados, desigualdades invertidas o texto inventado al final se elimina. Tampoco puede **quitar una negación**: ni con una elipsis (`did ... reduce` en lugar de `did not reduce`) ni empezando justo después de ella (`reduce mortality` tomado de `did not reduce mortality`). El guion entre dos números se conserva (`0.79-0.98` no equivale a `0.79, 0.98`, y `10−5` de un superíndice no equivale a `10^5`).
   - En tablas, la frase se busca en encabezados, filas de muestra, resúmenes e IDs indexados (y en todas las filas crudas si el archivo es pequeño: CSV ≤ 256 KB o Excel ≤ 200 filas por hoja). En código, el rango `line_start`–`line_end` debe existir completo y la cita no puede cortar un número o un nombre a la mitad (`alpha = 0.0` no vale para `alpha = 0.05`).
   - La ubicación (`location`) de una cita verificada **siempre la escribe el sistema** (`Page 3, Results`, `Sheet 'main' (…), raw row 8`, `Lines 1-40`); el texto libre del LLM nunca viaja dentro de una cita marcada como verificada.
   - Si el número de página está corrido, se reubica automáticamente a la página real verificada. Si el archivo o la frase no existen, la cita se elimina y se registra en `stripped_unverified_citations`.
   - Si una afirmación marcada como `Verified` queda sin citas verificadas, el sistema la degrada obligatoriamente a **`Cannot be assessed`**.
   - Cada claim principal recibe un veredicto: si el LLM numeró sus claims de forma salteada o se saltó alguno, el sistema reasigna cada veredicto a su claim (por texto y luego por número) y completa los que falten con **`Cannot be assessed`**.
   - En el resumen de colección, un conflicto propuesto por el LLM solo se conserva si nombra **dos papers reales** de la colección y trae al menos una cita verificada de uno de esos dos papers.
2. **Recuperación segura de recursos citados por el paper (Regla 5.a.ii) + Firewall duro (Regla 5.b):**
   - [`resource_fetcher.py`](../src/paper_auditor/ingestion/resource_fetcher.py) analiza únicamente el cuerpo del PDF (excluyendo la bibliografía `References` en documentos de cualquier longitud —incluidos reportes cortos de menos de 3 páginas— y reanudando en `Data Availability` / `Methods` / `Appendix`) para extraer enlaces y accesiones citados por los propios autores (`GitHub`, `GitLab`, `Zenodo`, `Figshare`, `OSF`, `Dryad`, `NCBI GEO`, URLs directas de datos) y clasificar portales controlados (`dbGaP phs*`, `Synapse syn*`, `EGA EGAS*/EGAD*`) como `restricted`.
   - **Firewall duro Regla 5(b):** rechaza buscadores (`Google`, `Bing`, `DuckDuckGo`), plataformas de revisión/crítica (`PubPeer`, `RetractionWatch`, `Wikipedia`, `Reddit`, `X/Twitter`, `Semantic Scholar`) y cualquier ruta con `retraction`, `erratum`, `corrigendum`, `commentary`, `peer-review`, `matters-arising`, `reanalysis`, `expression-of-concern`, `comment-on` o `reply-to`. La ruta se revisa **también decodificada** (`retr%61ction` o `%2565rratum` no pasan) y se bloquean agregadores que muestran comentarios o retractaciones (`PubMed`, `Europe PMC`, `ResearchGate`, `scite`, `Publons`, entre otros). Un enlace que el propio paper presenta como errata, comentario o reanálisis («An erratum… is available at …») tampoco se descarga, y los archivos con esos nombres dentro de un repositorio o dataset (`peer_review_report.pdf`, `erratum.md`) se descartan.
   - **Seguridad de descarga y extracción:** protección anti-SSRF: solo se aceptan IPs públicas, así que quedan bloqueadas las privadas, loopback, link-local, NAT de operador `100.64.0.0/10` (metadatos `100.100.100.200`), metadatos `169.254.169.254` y cualquier IPv4 dentro de IPv6 (mapeada, 6to4, Teredo, NAT64). La revisión se hace en la petición inicial, en **cada salto de redirección HTTP** y **en la IP a la que realmente se conecta** (anti DNS rebinding). Cada descarga tiene además un tope de tiempo de reloj, para que un servidor que envía un byte cada pocos segundos no congele la corrida. Hay defensa contra Zip-Slip, Tar-Slip, symlinks y bombas de descompresión (lectura en streaming con tope de bytes; un `.tar.gz` deja de leerse tras inflar 8 veces el tope). Un archivo nunca sobrescribe a otro: la carpeta raíz del tarball solo se quita si todo cuelga de ella, las entradas duplicadas se ignoran y los nombres repetidos de Zenodo/Figshare/OSF/Dryad reciben sufijo. Todo se guarda aislado bajo `outputs/_fetched_resources/<paper>/` (con resolución previa a ruta absoluta para soportar `--output ./outputs` relativo), que se vacía al empezar cada corrida, sin modificar nunca la carpeta `--collection`. Si la carpeta del paper ya trae una carpeta `fetched/`, no se descarga nada para no mezclar ambas. Una URL partida en dos líneas del PDF se reconstruye (tras `/`, `.` o `-`) y el guion se conserva (`Multicore-` + `TSNE` → `Multicore-TSNE`); la forma sin guion se intenta solo si la primera falla.
3. **Aislamiento total de red y seguridad del Sandbox (2 capas):**
   - **Capa 1 — filtro rápido (`ast.parse`):** antes de ejecutar cualquier script (provisto, recuperado o sintetizado), [`sandbox.py`](../src/paper_auditor/verification/sandbox.py) rechaza importaciones de red/procesos (`requests`, `urllib`, `socket`, `subprocess`, `importlib`, `builtins`, `ctypes`) y llamadas como `eval`, `exec`, `__import__`, `os.system` u `os.exec*`.
   - **Capa 2 — guardia en tiempo de ejecución (*audit hook* de Python, PEP 578):** aunque el código esté ofuscado (por ejemplo `getattr(os, "sys" + "tem")`), el intérprete bloquea en vivo cualquier conexión de red, la creación de procesos (incluido `_posixsubprocess.fork_exec` y `system` vía `ctypes`), la lectura de archivos fuera de la carpeta del paper (por ejemplo tu carpeta personal o `.env`) y cualquier escritura, borrado o movimiento fuera del sandbox. La guardia no guarda estado que el script pueda alcanzar ni usa funciones que el script pueda reemplazar (`os.path`, `builtins`), y rechaza subclases de `str` que mientan sobre la ruta.
   - Los scripts del autor corren **desde su propia carpeta** (igual que R y Jupyter), con su `__file__` real; si un script de una subcarpeta falla por un archivo relativo, se reintenta una vez desde la raíz del paper. En repositorios recuperados bajo `fetched/`, el código de empaquetado/pruebas (`setup.py`, `tests/`, `__init__.py`) se indexa para lectura pero no se auto-ejecuta como análisis principal, y los PDFs de terceros en `fetched/` se excluyen del escáner aritmético regex para evitar falsos positivos sobre el artículo auditado. Los `.sh` y los scripts por encima del límite de 6 por paper quedan registrados como `skipped`, no se omiten en silencio.
   - El script corre sobre una **copia temporal** de la carpeta del paper (más `fetched/` si aplica), con `timeout` estricto y **sin llaves API**: se eliminan del entorno todas las variables con `KEY`, `TOKEN`, `SECRET`, `PASS`, `CREDENTIAL`, `AUTH`, `PRIVATE`, `SESSION`, `COOKIE`, `DSN`, las que empiezan por `KAGGLE_`, las que terminan en `_PAT` o `_PROXY` y cualquier URL con usuario y contraseña (también para los scripts R). `HOME` apunta a una carpeta temporal, así que `~/.kaggle/kaggle.json` o `~/.ssh` no son alcanzables ni siquiera desde R.
   - *Límite conocido:* la guardia vive dentro de Python y PEP 578 no es un sandbox completo: la corrupción de memoria vía `ctypes` o las carreras entre hilos aún pueden saltarla. El código nativo (extensiones C o el motor R) no pasa por ella: R solo recibe el entorno limpio, el `HOME` temporal y el `timeout`. Tampoco hay límite de memoria ni de disco por script. Para colecciones de terceros no confiables, corre el auditor dentro de un contenedor sin red (por ejemplo, el notebook de Kaggle con Internet desactivado y `--no-fetch-resources`).
4. **Separación estricta de problemas vs. faltantes:**
   - El esquema Pydantic [`ReportingGaps`](../src/paper_auditor/schemas.py) obliga a separar `documented_problems` (errores verificados, erratas oficiales locales, discrepancias numéricas) de `missing_information` (código, datos crudos o portales de acceso controlado como Synapse/dbGaP).
5. **Cobertura 100% garantizada sin caídas:**
   - Ningún fallo de red, cuota, control bytes o formato puede dejar un paper sin dossier: cada paper corre protegido por parsing JSON tolerante (`strict=False` como respaldo) y una cascada de fallback (`claude-sonnet-5 → claude-sonnet-4-6 → gemini-3.5-flash-lite → motor determinista local $0.00`), más un fast-path `$0.00` si un PDF escaneado queda sin capa de texto cuando no hay OCR local.
6. **Auditoría cuantitativa completa (`RUN_TELEMETRY.json`):**
   - Cada ejecución registra modelos configurados vs. realmente usados, estado de Regla 5(b) (`external_retrieval_enabled=False`) y Regla 5(a)(ii) (`cited_resource_fetch_enabled`, `cited_resources_fetched`), latencia, tokens, costo USD estimado, `CIR` (*Citation Integrity Rate*) y `EVR` (*Evidence Value per Resource*).

---

## 3. Mapa de Módulos del Código

```text
src/paper_auditor/
├── cli.py                       # Comando único CLI: python -m paper_auditor (--mode, --fetch-resources / --no-fetch-resources)
├── config.py                    # Configuración Pydantic Settings (Regla 5.b fija en False + límites de Regla 5.a.ii)
├── schemas.py                   # Contratos Pydantic v2 exactos para la rúbrica de 7 secciones + EVR/CIR
├── ingestion/
│   ├── collection_loader.py     # Carga paralela: PDF (cuerpo 85k sin References, títulos por fuente, OCR offline thread-safe), Excel (calamine Rust), CSV/TSV, R (.rda), DOCX, código e ingesta de fetched/
│   ├── resource_fetcher.py      # Extractor y descargador seguro Regla 5(a)(ii) (GitHub/GitLab/Zenodo/Figshare/OSF/Dryad/GEO) + Firewall Regla 5(b) + Anti-SSRF + Anti-Zip/Tar-Slip
│   └── tables.py                # Promoción automática de filas de encabezado (header_row_index) en hojas Excel/CSV con títulos arriba
├── llm/
│   └── gateway.py               # Gateway model-agnostic con LiteLLM, streaming, raw_decode, fallback JSON tolerante y cero-caídas
├── verification/
│   ├── sandbox.py               # Guardia AST + PEP 578, sandbox subprocess (.py/.R/.ipynb), escáner aritmético/p-values y detector de erratas locales
│   ├── citation_guard.py        # Verificador determinista literal 0% alucinaciones (guiones _HYPHEN_BREAK, desigualdades Unicode, tablas locales y fetched/)
│   └── cross_paper.py           # Detección de datos compartidos (SHA-256, columnas/IDs, cohortes) y conflictos deduplicados
└── pipeline/
    ├── auditor.py               # Orquestador híbrido de 3 fases, staging Regla 5(a)(ii), fast-path 0-text y cálculo oficial EVR/CIR
    └── renderer.py              # Generador limpio de Markdown (Dossiers + Collection Summary)
```

---

## 4. Relación con el Ecosistema Nebula

- **`nebula-paper-auditor` (este repositorio):** Motor científico abierto y universal de verificación reproducible de artículos, datos y código (Capa 1), diseñado para democratizar el rigor científico y competir en el **AI Robotix Hackathon**.
- **Verticales privadas de Nebula (Capa 2):** Las ontologías comerciales específicas de origen (café de especialidad, cacao fino de aroma, vino de origen y trazabilidad de finca) permanecen separadas y privadas, demostrando una arquitectura limpia y modular sin mezclar propiedad intelectual comercial con el motor científico universal.
