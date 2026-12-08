# RESOURCE_POLICY.md — Política de Recursos y Eficiencia (`EVR`)

> **Principio estratégico de Nebula:** *Gana quien produce mayor evidencia científica verificable y reproducible usando la menor cantidad de recursos, tiempo y dinero.*  
> **Compromiso rural-urbano:** La tecnología científica debe poder correr desde `$0.00` en una laptop modesta hasta auditorías profundas de ~\$0.12 por artículo, sin barreras económicas artificiales.

---

## 1. Jerarquía Obligatoria de Recursos (5 Niveles — Reglas 5.a.ii y 5.b)

El sistema implementa una separación estricta entre lo permitido y lo prohibido por las reglas oficiales:
- **Regla específica 5(b) (`allow_external_retrieval = False`, firewall duro):** la búsqueda web abierta y cualquier plataforma o agregador de revisiones, comentarios, erratas externas o reanálisis de terceros (`Google`, `PubPeer`, `RetractionWatch`, `Semantic Scholar`, `PubMed`, `ResearchGate`, `scite`, rutas con `retraction`/`erratum`/`commentary`/`peer-review`/`expression-of-concern` incluso con codificación URL, enlaces presentados como errata/reanálisis en el contexto de la oración y archivos homónimos dentro de repositorios) están **bloqueados por código**.
- **Regla específica 5(a)(ii) (`allow_cited_resource_fetch = True` en `hybrid`, opcional con `--fetch-resources` en `deterministic`):** si una carpeta de evaluación llega incompleta (por ejemplo, solo con `paper.pdf`), el módulo [`resource_fetcher.py`](./src/paper_auditor/ingestion/resource_fetcher.py) identifica determinísticamente los **datasets públicos (accesiones/DOIs), repositorios de código y suplementos citados literalmente por el propio artículo** (`GitHub`, `GitLab`, `Zenodo`, `Figshare`, `OSF`, `Dryad`, `NCBI GEO`, URLs directas de datos) excluyendo la bibliografía en documentos de cualquier longitud, y los descarga en un directorio temporal aislado (`fetched/`, compatible con rutas `--output` relativas) con protección anti-SSRF (`is_global` en solicitud inicial, cada redirección y la IP real conectada contra *DNS rebinding*), anti-Zip-Slip/Tar-Slip, tope de reloj real y límites de tamaño/tiempo, detectando además portales restringidos (`dbGaP`, `Synapse`, `EGA`).

Las llamadas a APIs de modelos usan las variables de entorno suministradas por el evaluador (`ANTHROPIC_API_KEY` o `GEMINI_API_KEY`). Toda operación sigue esta cascada de menor a mayor costo:

| Prioridad | Nivel de Recurso | Costo | Qué resuelve en Nebula Paper Auditor |
|---:|---|---:|---|
| **1** | **Ingesta local + Recuperación de recursos citados (Regla 5.a.ii)** | **$0.00** | Extracción PDF página/sección (`PyMuPDF`, cuerpo íntegro hasta `85k` chars omitiendo bibliografía, títulos por tamaño de fuente y OCR local 100% offline con Tesseract opcional solo en páginas raster `<80` chars con `0 ms` de sobrecosto en PDFs digitales), descarga segura de datos/código citados por el paper en `fetched/` (con firewall duro Regla 5.b, anti-SSRF y anti-DNS-rebinding), lectura rápida de `.xlsx`/`.xls` con motor Rust (`python-calamine` + `xlrd`), binarios R (`.rda`/`.RData`/`.rds`), código línea a línea (`file:line`) y huellas `SHA-256`. |
| **2** | **Verificación determinista y Sandbox local** | **$0.00** | Escáner de discrepancias aritméticas (`conteo/N ≠ %`), cotas estadísticas imposibles (`p` fuera de `[0, 1]` respetando notación científica partida), detección automática de PDFs de correcciones/erratas dentro de la carpeta oficial (Regla 5.a.i, excluyendo PDFs de terceros en `fetched/`), fast-path `$0.00` para PDFs sin capa de texto ni OCR, ejecución aislada de scripts provistos o recuperados y detección cross-paper de datos compartidos (`SHA-256` + columnas/IDs + cohortes). |
| **3** | **LLM económico y veloz (Fase 1)** | **~$0.01/paper** | `anthropic/claude-haiku-5-5` (`$0.10 / 1M` tokens de entrada, `reasoning_effort="low"`, streaming): extrae las afirmaciones principales con citas textuales y sintetiza un script Python reproducible (`_verify.py`) para ejecutar en el sandbox local. |
| **4** | **LLM de razonamiento científico profundo (Fase 2 y Colección)** | **~$0.11/paper** | `anthropic/claude-sonnet-5` (`$2.00 / 1M` tokens de entrada, `reasoning_effort="low"`, streaming): contrasta texto completo + tablas + erratas + salida real del sandbox, asigna veredictos estrictos (`Verified` / `Contradicted` / `Cannot be assessed`) y sintetiza conflictos entre papers en `COLLECTION_SUMMARY.md`. |
| **5** | **Guardia Determinista y Respaldo Cero-Caídas** | **$0.00** | `CitationGuard` verifica literalmente el 100% de las citas tanto en archivos provistos como en `fetched/` (0% citas inventadas, preservando decimales, signos, negaciones y desigualdades `≤`/`⩽`/`≥`/`⩾`/`≠`) + parsing JSON tolerante a caracteres de control. Si algún modelo falla o falta una API key, la cadena `claude-sonnet-4-6 → gemini-3.5-flash-lite → motor local $0.00` garantiza **100% de cobertura de dossiers sin caídas**. |

---

## 2. Fórmula Oficial `EVR` (*Evidence Value per Resource*)

Heredada directamente del motor universal de **Nebula Origin Intelligence™** y adaptada para auditoría computacional de artículos científicos:

```text
CIR  =  Citas verificadas / max(1, Citas verificadas + Citas eliminadas)

Calidad de evidencia  =  clamp[0, 1]( CIR × (0.7 + 0.3 × Tasa_Sandbox) − 0.25 × (1 − CIR) )

                 Claims evaluados × Calidad de evidencia
EVR  =  ─────────────────────────────────────────────────────────────────────
         1  +  (Tokens / 1,000)  +  Llamadas LLM  +  (Costo USD × 100)
```

### Cómo se comporta esta fórmula
- **Premia la trazabilidad real (`CIR = 1.0`)**: cualquier cita inventada que `CitationGuard` tenga que eliminar penaliza dos veces (baja `CIR` y resta `-0.25 × (1 − CIR)`).
- **Premia la reproducción en código (`Tasa_Sandbox`)**: ejecutar scripts verificados en el sandbox eleva la calidad de `0.70` hasta `1.00`.
- **Penaliza el exceso de recursos**: consumir 90,000 tokens en un bucle de 25 llamadas LLM reduce el `EVR`; la arquitectura en 2 pasadas (`Haiku 5.5` + `Sonnet 5`) con streaming y omisión de bibliografía mantiene el costo en **~\$0.12/paper**.

---

## 3. Modos de Ejecución y Presupuesto Medido

| Modo (`--mode`) | Costo medido (5 papers / 45.32 MB) | Tiempo medido | Cuándo usarlo |
|---|---:|---:|---|
| **`deterministic`** | **$0.000 USD** (`$0.00/paper`) | **46.75 s** (`~9.4 s/paper`) | Entornos sin API keys, escuelas/centros rurales, pruebas continuas de CI o pre-auditoría instantánea. |
| **`hybrid`** *(recomendado)* | **$0.620 USD** (`~$0.12/paper`) | **171.64 s** (`~34.3 s/paper`) | Evaluación oficial, auditoría científica completa de cuerpo íntegro con scripts Python sintetizados y revisión profunda por paper. |
