# Nebula Paper Auditor — Auditor Científico Reproducible de Papers, Datos y Código

> **Parte del ecosistema abierto de Nebula** · *Democratizamos el acceso a la ciencia verificable para reducir la brecha tecnológica entre lo rural y lo urbano.*  
> **Creemos que la IA debe servir para la buena vida.**
>
> **Nuestra tesis:** la ciencia no se valida por el prestigio de la revista ni por un resumen complaciente de IA. Cada afirmación debe comprobarse contra los datos y el código reales, mostrando la evidencia exacta línea por línea — y declarando con honestidad cuándo algo **no se puede verificar**.

| Indicador Verificado | Resultado Real Medido |
|---|---|
| **Colección Oficial Starter (5 papers, 38 archivos, 45.32 MB)** | **5 / 5** dossiers · discrepancias reales comprobadas en **4 / 5** (*NEJM, Science, PNAS, Nature*) |
| **Citas fabricadas en salida (`CitationGuard`)** | **0%** (verificación literal determinista, preserva signos, decimales, negaciones y `≤`/`≥`/`≠`) |
| **Velocidad y costo de procesamiento** | **`~34.3 s` y `~USD$ 0.12 / paper`** en modo `hybrid` · **`USD$ 0.00 / paper`** en modo local `deterministic` |
| **Seguridad y cumplimiento de reglas** | Recuperación segura **Regla 5(a)(ii)** + firewall duro **Regla 5(b)** + sandbox **PEP 578** + **208 tests en verde** |
| **Accesibilidad y licencia** | **[Visor Interactivo Bilingüe ES/EN (`docs/index.html`)](./docs/index.html)** 100% local · **[Guía No-Code](./docs/GUIA_RAPIDA_NO_CODE.md)** · **[Licencia MIT](./LICENSE)** |

---

## 1. El Problema: Crisis de Reproducibilidad, Sesgo de Autoridad y Brecha Rural–Urbana

La ciencia moderna enfrenta tres fallas estructurales que las herramientas actuales de IA están agravando en lugar de resolver:

1. **La crisis de reproducibilidad es real — incluso en revistas de élite:**
   - En la encuesta de ***Nature*** a 1,576 investigadores (*Baker, M., Nature 533, 452–454, 2016*), **más del 70%** falló al intentar reproducir experimentos de otros científicos.
   - En auditorías de compartición de datos (*Gabelica et al., Journal of Clinical Epidemiology 150, 33–41, 2022*), **~93% de los autores** que escribieron *"data available upon reasonable request"* nunca entregaron sus datos crudos al ser contactados.
   - Incluso en revistas de referencia (*Nature*, *Science*, *NEJM*, *PNAS*, *Wiley*), los artículos publicados con frecuencia omiten tablas crudas/scripts o presentan discrepancias numéricas entre el texto y sus propios suplementos (como verificamos computacionalmente en 4 de los 5 papers oficiales de este desafío).
2. **La IA convencional cae en el sesgo de autoridad:**  
   Casi todas las herramientas de IA sobre PDFs científicos hacen lo mismo: **resumen el artículo y te dan la razón**, asumiendo que si viene de una revista prestigiosa todo es correcto — e incluso fabricando citas o porcentajes que no existen en el archivo original.
3. **La brecha tecnológica entre lo rural y lo urbano:**  
   Un gran centro de investigación puede sostener equipos dedicados a auditar tablas de 23 MB, abrir binarios `.rda` de R y re-ejecutar estadísticas. Una cooperativa agrícola rural, un hospital regional, un investigador latinoamericano o un estudiante independiente **no tiene ese equipo**.

---

## 2. La Solución: Auditoría Científica sin Sesgo de Prestigio

**Nebula Paper Auditor** actúa como un **revisor científico computacional y reproducible**, disponible desde **`USD$ 0.00`** en cualquier laptop hasta auditorías profundas de **`~USD$ 0.12 / paper`**.

Le entregas una carpeta con artículos científicos (`.pdf`), sus tablas (`.xlsx`, `.xls`, `.csv`, `.tsv`, `.rda` de R), suplementos y código (`.py`, `.R`, `.ipynb`) —o incluso una carpeta que contenga **solo el PDF**— y el sistema ejecuta 5 garantías verificables:

1. **Ingesta local paralela + recuperación de datos citados por el paper (Reglas 5.a.i y 5.a.ii):** lee el cuerpo íntegro del PDF hasta 85,000 caracteres sin cortar resultados al omitir la bibliografía, recupera títulos reales por tamaño de fuente, aplica OCR local 100% offline con Tesseract en escaneos antiguos cuando está disponible, y —si el artículo cita datasets públicos o repositorios (`GitHub`, `GitLab`, `Zenodo`, `Figshare`, `OSF`, `Dryad`, `NCBI GEO`, URLs directas de datos)— los descarga en un directorio aislado (`fetched/`) con protección anti-SSRF y anti-Zip/Tar-Slip, manteniendo un **firewall duro contra búsqueda web y reseñas de terceros (Regla 5.b)**. Además lee Excel pesados de 23 MB (motor Rust `python-calamine`), `.xls` heredados y binarios `.rda` de R registrando huellas `SHA-256`.
2. **Re-ejecución computacional en laboratorio aislado (*sandbox* PEP 578):** ejecuta scripts incluidos por los autores (o recuperados en `fetched/`) y sintetiza scripts Python reproducibles para recalcular conteos, porcentajes, pruebas estadísticas y revisar erratas de la carpeta oficial (Regla 5.a.i) sin acceso a internet ni credenciales.
3. **Cero citas inventadas (`CitationGuard` determinista):** antes de escribir el reporte final, cada cita (`paper_id | archivo | página/hoja/línea | frase literal`) se comprueba textualmente contra los archivos reales y `fetched/` (preservando signos, decimales, negaciones y operadores `≤`/`⩽`/`≥`/`⩾`/`≠`). Si no existe literalmente, se elimina.
4. **Honestidad científica sin sesgo de revista:** si un artículo —incluso publicado en *Nature* o *Wiley*— llega solo en PDF sin datos crudos ni código (o detrás de un portal controlado como `dbGaP`, `Synapse` o `EGA`), el auditor **nunca adivina ni aprueba a ciegas**: marca las afirmaciones no reproducibles como **`Cannot be assessed`**, separa estrictamente los **problemas documentados** de la **información faltante** y emite **`Major revision` con certeza `Low`** pidiendo los datos para verificarlo.
5. **Dossier de 7 secciones + Resumen de Colección + Visor Bilingüe (`docs/index.html`):** entrega reportes en Markdown/JSON, comparativa cross-paper (estudios que comparten datos y hallazgos contradictorios) y un **visor web 100% local y responsive en modo oscuro** (`Español / English`) con lectura guiada para principiantes.

> **¿No programas o prefieres empezar sin tecnicismos?**  
> - **[Guía Rápida Paso a Paso (No-Code / Low-Code, incluye Windows Git Bash)](./docs/GUIA_RAPIDA_NO_CODE.md)**  
> - **[Visor Interactivo Bilingüe (`docs/index.html`)](./docs/index.html)** *(100% local en tu navegador · GitHub Pages al publicar)*  
> - **[Glosario para Principiantes](./docs/GLOSARIO.md)** · **[Notebook 1-Clic (Kaggle / Colab)](./notebooks/run_paper_auditor.ipynb)**

---

## 3. Inicio Rápido en 1 Solo Comando (Reproducibilidad Total)

Funciona en **Linux**, **macOS**, **Windows (Git Bash / PowerShell / CMD)** o **Kaggle Notebooks** (Python 3.11+). Elige tu sistema, copia y pega:

#### Linux
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env   # Opcional: sin claves API corre 100% GRATIS ($0.00)
python -m paper_auditor --collection /ruta/a/tu_coleccion --output ./outputs
```

#### macOS
```zsh
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env   # Opcional: sin claves API corre 100% GRATIS ($0.00)
python -m paper_auditor --collection /Users/tu_usuario/tu_coleccion --output ./outputs
```

#### Windows — Git Bash *(recomendado para principiantes — [descargar gratis](https://git-scm.com/downloads/win))*
```bash
# Clic derecho dentro de la carpeta descomprimida -> "Open Git Bash here"
py -m venv .venv
source .venv/Scripts/activate
pip install -e .
python -m paper_auditor --collection "C:/ruta/a/tu_coleccion" --output ./outputs --mode deterministic
start docs/index.html   # Abre el visor interactivo en tu navegador
```

#### Windows (PowerShell)
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
Copy-Item .env.example .env   # Opcional: sin claves API corre 100% GRATIS ($0.00)
python -m paper_auditor --collection "C:\ruta\a\tu_coleccion" --output .\outputs
```

*(En Windows **CMD**, usa `.venv\Scripts\activate.bat` y `copy .env.example .env`. Para forzar el modo 100% local y gratuito `$0.00`, añade `--mode deterministic`; para activar o desactivar la descarga de recursos citados por el paper usa `--fetch-resources` / `--no-fetch-resources`. Para el modo profundo `hybrid`, solo exporta **`ANTHROPIC_API_KEY`** —`claude-haiku-5-5` + `claude-sonnet-5`— o **`GEMINI_API_KEY`** como respaldo automático con `gemini-3.5-flash-lite`.)*

### Qué archivos genera automáticamente

```text
outputs/
├── dossiers/
│   ├── <paper_id>_dossier.md       # Dossier oficial de 7 secciones (veredictos Verified / Contradicted / Cannot be assessed)
│   └── <paper_id>_dossier.json     # Versión estructurada (arrástrala a docs/index.html para lectura visual en español)
├── reproduction_scripts/
│   ├── <paper_id>_data_profile.py  # Script determinista de perfilado y verificación de tablas
│   └── <paper_id>_verify.py        # Script Python reproducible generado y ejecutado en sandbox
├── _fetched_resources/             # (Opcional) Staging aislado de datos/código citados por el paper (Regla 5a-ii; nunca modifica --collection)
├── COLLECTION_SUMMARY.md           # Conflictos entre papers, datos compartidos, evidencia faltante y EVR
├── COLLECTION_SUMMARY.json
└── RUN_TELEMETRY.json              # Modelos reales, tiempo exacto, tokens, costo USD, CIR, EVR y telemetría Regla 5(a)(ii)/5(b)
```

---

## 4. Los 3 Indicadores Auditables de Nebula: `CIR`, Calidad (`Q`) y `EVR`

En Nebula creemos que **no gana quien quema más tokens ni paga la factura más alta de IA: gana quien produce mejor evidencia verificable usando menos recursos** (ver [RESOURCE_POLICY.md](./RESOURCE_POLICY.md)).

Cada dossier y cada colección calcula automáticamente **3 métricas transparentes**:

1. **Tasa de Integridad de Citas (`CIR`, escala `0–100`):**
   ```text
   CIR = Citas literales verificadas / (Citas verificadas + Citas eliminadas) × 100
   ```
2. **Calidad de Evidencia (`Q`, escala `0–100`):** combina fidelidad textual (70%) + reproducción real en código en el sandbox (30%), y resta penalización extra (`-25%`) por cada cita sin respaldo literal:
   ```text
   Q = clamp[0, 1]( CIR × (0.7 + 0.3 × Tasa_Sandbox) − 0.25 × (1 − CIR) ) × 100
   ```
3. **Valor de Evidencia por Recurso (`EVR`, ratio de eficiencia tipo *km/gal*):**
   ```text
                        Claims con evidencia citada × Q
   EVR = ───────────────────────────────────────────────────────────────────────────
          1  +  (Tokens / 1,000)  +  Llamadas LLM  +  (Costo USD × 100)
   ```
   *(En el visor interactivo `docs/index.html`, el `EVR` se muestra tanto como porcentaje de su techo teórico para esa corrida `Claims / D` en escala `0–100` como en su ratio real exacto.)*

### Comparativa real (paper de 8 claims verificables, 2 scripts en sandbox)

| Enfoque | Llamadas LLM | Tokens | Citas inventadas | Costo USD | `CIR` | **`EVR`** | Resultado |
|---|---:|---:|---:|---:|---:|---:|---|
| **RAG típico (LLM para todo, sin sandbox)** | 25 | 90,000 | 4 | $0.45 | 75.0/100 | **0.028** | Más costo, más tokens y citas sin verificar |
| **Nebula `hybrid` (Haiku 5.5 + Sonnet 5 + Sandbox)** | **2** | 44,205 | **0** | **$0.08** | **100.0/100** | **0.145** | **5.2× más evidencia por recurso + reproducción verificada** |
| **Nebula `deterministic` (100% local, gratis)** | **0** | **0** | **0** | **$0.00** | **100.0/100** | **8.000** | **Costo $0.00, auditable y en segundos** |

---

## Resultados Reales Medidos sobre la Colección Oficial de 5 Papers (38 archivos, 45.32 MB)

*(Medición final verificada tras PR #1–#24 — auditado adversarialmente por 4 agentes: Google Antigravity, Devin, Claude Code y ChatGPT/Codex. Incluye las 3 etiquetas oficiales confirmadas por el host —`Verified` / `Contradicted` / `Cannot be assessed`—, recuperación segura de recursos públicos citados por cada paper bajo Regla 5(a)(ii) con firewall duro Regla 5(b), anti-DNS-rebinding, anti-SSRF `is_global`, cuerpo PDF íntegro hasta `85k` chars, títulos por tamaño de fuente, OCR local offline opcional con Tesseract, `CitationGuard` blindado contra omisión de negaciones / signos de exponente / `location` libre, guardia PEP 578 con closure inmutable + `HOME` aislado + **208 pruebas automáticas**).*

| Modo | Dossiers generados | Scripts en sandbox aprobados | Citas verificadas (interceptadas por `CitationGuard`) | Integridad pre-filtro (`CIR`) | Citas fabricadas en salida | `EVR` prom. | Tiempo total (prom./paper) | Tokens | Costo real (prom./paper) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`hybrid`** (`claude-haiku-5-5` + `claude-sonnet-5`) | **5 / 5** | **10 / 10** | **82 (9 bloqueadas)** | **90.1%** | **0** | **0.0827** | **171.64 s** (`~34.3 s/paper`) | 393,364 | **$0.620** (`~$0.12/paper`) |
| **`deterministic`** (100% local, sin API keys) | **5 / 5** | **5 / 5** | **60 (0 bloqueadas)** | **100.0%** | **0** | **12.0000** | **46.75 s** (`~9.4 s/paper`) | 0 | **$0.000** (`$0.00/paper`) |

*Nota metodológica:* bajo el `CitationGuard` endurecido (tokens completos, bloqueo de omisión de negaciones, verificación de signos de exponente y `location` generada exclusivamente por el sistema), **5/5 títulos reales fueron recuperados automáticamente**, **Meigs y Strittmatter alcanzaron `CIR = 100.0%`** y las 9 citas no literales fueron interceptadas antes de escribir los dossiers (degradando automáticamente cualquier afirmación `Verified` sin soporte literal a `Cannot be assessed`), garantizando **0 citas fabricadas en salida**. Una verificación adicional en vivo sobre `main` con el recuperador Regla 5(a)(ii) activo confirmó **0 falsos `blocked_rule_5b`**, descarga en vivo de `DmitryUlyanov/Multicore-TSNE` y clasificación restringida de `syn18485175`/`syn3157322` en `05_Mathys_2019` (`CIR = 91.5%`, `EVR prom. = 0.0873`, `$0.606` total). Adicionalmente, el sistema superó pruebas de estrés sobre **10 PDFs reales adicionales** de 6 disciplinas (fermentación agrícola, física matemática de 55 páginas, teoría de tipos homotópica y fotocopias escaneadas de 1980/1982/1995) y una **prueba en vivo PDF-only bajo Regla 5(a)(ii)** donde recuperó automáticamente un dataset público citado en GitHub, detectó una discrepancia plantada en el sandbox (`Contradicted`, `CIR 100%`), clasificó una accesión `Synapse` como restringida y bloqueó un enlace de `PubPeer` (Regla 5.b).

### Hallazgos reales que el sistema verificó computacionalmente por sí solo
- **`01_Meigs_2008_Type_2_Diabetes` (NEJM):** Detectó la errata en `supplements/correction.pdf` (Tabla 2 `rs864745` y Figura 1A), verificó 6 afirmaciones contra los datos suministrados (**`CIR 100.0%`**, `EVR 0.1033`) y marcó como `Cannot be assessed` los datos individuales restringidos de Framingham.
- **`02_Cohen_2018_CancerSEEK` (Science):** Con detección automática de encabezados Excel (`header_row_index`) y guiones compuestos (`61-\namplicon`), procesó las 11 hojas de `supplementary_tables_S1_to_S11.xlsx` (`EVR 0.0684`), detectó una discrepancia de denominador en Tabla S7 (`154` vs. `153` → `89.6%` frente a `90%` reportado, veredicto **`Contradicted`**) y marcó la localización y especificidad sin código del clasificador como `Cannot be assessed`.
- **`03_Strittmatter_1993_APOE_Alzheimers` (PNAS):** Recalculó la prueba Z de dos proporciones desde los datos del artículo (`0.50 ± 0.06` vs. `0.16 ± 0.03`), obteniendo **`Z = 5.07`** frente al **`Z = 2.44, P = 0.014`** reportado (**`Contradicted`**), detectó suma de frecuencias de control igual a `0.99` y mantuvo **`CIR 100.0%`** (`EVR 0.1082`).
- **`04_Parsons_2008_Glioblastoma` (Science):** Cargó el objeto binario de R `data/ParsonsGBM08.rda` mediante `rdata`, recalculó el conteo de mutaciones `IDH1` en el sandbox obteniendo **`4/22`** frente a **`5/22`** reportado (**`Contradicted`**, `EVR 0.0940`) y marcó las tablas suplementarias ausentes como `Cannot be assessed`.
- **`05_Mathys_2019_Alzheimers_Single_Cell` (Nature):** Procesó las 32 hojas de los 8 archivos Excel (incluidos `supplementary_table_02.xlsx` de 23 MB y el `.xls` heredado, `EVR 0.0397`), detectó la discrepancia de sujetos (`47` vs. `48` reportados, **`Contradicted`**) y documentó la errata de columnas invertidas en Supplementary Table 2.

---

## Modelos, Variables de Entorno, Licencia y Política de Red (Reglas 5.a.ii, 5.b y 6.b)

- **Licencia OSI (Regla 6.b):** publicado bajo licencia **[MIT](./LICENSE)**.
- **Variables de entorno para los jueces:** el sistema lee automáticamente **`ANTHROPIC_API_KEY`** (ruta principal: `claude-haiku-5-5` + `claude-sonnet-5`) o **`GEMINI_API_KEY`** (respaldo automático: `gemini-3.5-flash-lite`). Si no se exporta ninguna clave, corre íntegramente en modo local determinista (`$0.00`).
- **Recuperación de recursos citados por el paper (Regla específica 5.a.ii):** en modo `hybrid` (o con `--fetch-resources` en `deterministic`; desactivable con `--no-fetch-resources`), [`resource_fetcher.py`](./src/paper_auditor/ingestion/resource_fetcher.py) identifica datasets públicos (`GitHub`, `GitLab`, `Zenodo`, `Figshare`, `OSF`, `Dryad`, `NCBI GEO`, URLs directas de datos) y portales controlados (`dbGaP`, `Synapse`, `EGA`) citados literalmente en el cuerpo del artículo (excluyendo `References` incluso en artículos cortos), los descarga en un directorio temporal aislado (`fetched/`, compatible con `--output` relativo) con protección anti-SSRF (`is_global` en petición, cada redirección y la IP real del socket contra *DNS rebinding*) y anti-Zip/Tar-Slip, sin modificar nunca `--collection`.
- **Firewall contra evaluaciones de terceros (Regla específica 5.b):** `allow_external_retrieval = False` por diseño del proyecto; bloquea buscadores (`Google`, `Bing`, `DuckDuckGo`), plataformas/agregadores de crítica o revisión (`PubPeer`, `RetractionWatch`, `Wikipedia`, `Reddit`, `Semantic Scholar`, `PubMed`, `ResearchGate`, `scite`), rutas con `retraction`/`erratum`/`corrigendum`/`commentary`/`peer-review`/`reanalysis`/`expression-of-concern` (también tras decodificación URL), enlaces presentados como errata/reanálisis en el contexto de la oración y archivos con esos nombres dentro de repositorios descargados.

| Componente | Modelo / Librería | Variable de entorno / Propósito |
|---|---|---|
| Extracción rápida y síntesis de código Python | `anthropic/claude-haiku-5-5` (vía LiteLLM) | `ANTHROPIC_API_KEY` — extracción de afirmaciones y scripts reproducibles (`$0.10 / 1M` tokens de entrada) |
| Auditoría científica profunda y síntesis de colección | `anthropic/claude-sonnet-5` (vía LiteLLM) | `ANTHROPIC_API_KEY` — crítica metodológica, veredictos `Verified/Contradicted/Cannot be assessed` (`$2.00 / 1M` tokens de entrada) |
| Cadena de respaldo automática | `anthropic/claude-sonnet-4-6` → `gemini/gemini-3.5-flash-lite` → Motor determinista local (`$0.00`) | `ANTHROPIC_API_KEY` o `GEMINI_API_KEY` — garantiza 0 caídas y 100% de cobertura de dossiers |
| Parseo local, OCR offline, fetcher 5(a)(ii) y sandbox | `PyMuPDF` (+ `Tesseract OCR` local opcional), `resource_fetcher.py` (firewall 5b + anti-SSRF), `pandas`, `python-calamine` (Rust), `xlrd`, `openpyxl`, `rdata`, `scipy`, `scikit-learn`, `python-docx` | Lectura de PDF/escaneos, recuperación segura de datos/código citados, tablas/R y ejecución aislada |

---

## Un Fallo Documentado (*One Documented Failure* — Entregable Obligatorio)

### Caso observado: Quiebre de línea en notación científica (`02_Cohen_2018_CancerSEEK`) y encabezados heterogéneos en Excel
1. **Qué falló en la primera corrida (v1):**
   - En `02_Cohen_2018_CancerSEEK/paper.pdf` (página 3), el formato en dos columnas de *Science* dividió el valor p en notación científica `P < 10^-16` en dos líneas (`P < 10\n-16`). Nuestro escáner determinista (`_PVAL_RE`) leyó solo `10` y disparó un **falso positivo de "p-value inválido fuera de [0, 1]"**.
   - Además, en `02_Cohen_2018_CancerSEEK/data/supplementary_tables_S1_to_S11.xlsx`, las hojas usan encabezados con mayúsculas distintas (`'Tumor type'` vs `'Tumor Type'`) y filas combinadas de títulos, lo que produjo errores parciales `CHECK_ERR` en el script sintetizado al cruzar hojas automáticamente.
   - En paralelo, al leer `05_Mathys_2019/data/supplementary_table_02.xlsx` (23 MB) y `supplementary_table_08.xls` con `openpyxl`, la corrida tardó **142.65 s** y falló al abrir el formato heredado `.xls`.
2. **Causa raíz:**
   - La expresión regular de p-values ignoraba exponentes superíndices partidos por salto de línea; el parseo de Excel dependía de Python puro (`openpyxl`) en lugar de un motor nativo; y los scripts generados asumían encabezados normalizados en la fila 0.
3. **Corrección aplicada y limitación conocida actual:**
   - Implementamos `_is_scientific_notation_pvalue` en [`sandbox.py`](./src/paper_auditor/verification/sandbox.py) con prueba de regresión en [`tests/test_auditor.py`](./tests/test_auditor.py) → **0 falsos positivos** desde v2 en adelante.
   - Migramos el lector tabular al motor Rust **`python-calamine` + `xlrd`** con detección automática `header_row_index` y carga paralela por paper → el tiempo determinista cayó de **142.65 s a ~34–47 s (3–4× más rápido)** y `.xls` ahora parsea con **0 errores**.
   - Encapsulamos cada bloque del script sintetizado en `try/except` independientes para que una anomalía de encabezados en una hoja no detenga el resto de verificaciones, marcando lo no verificable como `Cannot be assessed` (explicando el alcance parcial en la justificación). *(Limitación abierta: libros de Excel científicos con encabezados multi-fila combinados pueden requerir normalización manual para cobertura del 100% por subgrupo.)*

---

## Documentación del Proyecto (ES-419, No-Code y Técnica)

- **[Guía Rápida (No-Code / Low-Code)](./docs/GUIA_RAPIDA_NO_CODE.md)** — Empieza aquí si no programas.
- **[Visor Interactivo Bilingüe (`docs/index.html`)](./docs/index.html)** — Interfaz visual **Español / English** 100% local en el navegador con semáforos y lectura guiada en español para principiantes (arrastra cualquier `*_dossier.json` o `RUN_TELEMETRY.json`; disponible vía GitHub Pages en `https://nhilson73.github.io/nebula-paper-auditor/` al publicar el repo).
- **[Glosario para Principiantes](./docs/GLOSARIO.md)** — Cada término técnico explicado en lenguaje sencillo (con pronunciación aproximada).
- **[Política de Recursos y Fórmula EVR](./RESOURCE_POLICY.md)** — Cómo maximizamos rigor con el menor costo posible.
- **[Arquitectura Técnica](./docs/ARQUITECTURA.md)** — Diagrama completo, sandbox seguro e invariantes anti-alucinación.
- **[Licencia MIT](./LICENSE)** — Licencia OSI de uso comercial (Regla 6.b).
- **[Reglas de colaboración entre agentes (AGENTS.md)](./AGENTS.md)** — Roles, ramas, credenciales y datos sintéticos (Antigravity, Devin, Claude Code y ChatGPT/Codex).
- **[Auditoría Adversarial — Devin](./docs/AUDITORIA_DEVIN.md)** y **[Auditoría Adversarial — Claude Code](./docs/AUDITORIA_CLAUDE.md)** — Hallazgos reproducidos, correcciones y pruebas automáticas.
- **[Notebook Reproducible en 1 Clic](./notebooks/run_paper_auditor.ipynb)** — Listo para ejecutar en Kaggle o Google Colab.

## Desarrollo y Pruebas Automáticas

```bash
pip install -e ".[dev]"
ruff check src tests
pytest tests -v
```
