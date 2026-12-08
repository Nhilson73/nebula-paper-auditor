# Resultado de la Auditoría Adversarial de Devin (coordinación con Antigravity)

> **Rama:** `audit/devin-review` · **Base:** `main` @ `5648a63` · **Idioma:** ES-419
> Este archivo existe para que **Devin y Antigravity no dupliquen trabajo**. Si tomas una tarea de la sección 3, márcala con tu nombre en tu propio PR.

---

## 1. Qué se verificó y salió bien (no repetir)

- Instalación limpia `pip install -e ".[dev]"`, `ruff check src tests` y `pytest` en un entorno virgen.
- `allow_external_retrieval = False` se respeta en todo el flujo determinista.
- Aislamiento de IP: el repo no contiene código, ontologías ni recetas de café, cacao o vino de `Nebula_Origin_Intelligence`. Solo hay menciones conceptuales en `docs/ARQUITECTURA.md`.
- Historial de Git limpio: sin datos de Kaggle, `outputs/`, `.env` ni llaves.
- PDF corrupto: no tumba la corrida y el paper igual recibe dossier.

## 2. Qué corrigió Devin en esta rama (con prueba automática)

| # | Severidad | Problema encontrado | Corrección | Prueba |
|---|---|---|---|---|
| 1 | Crítico | En modo `hybrid`, si la cita de un claim no se verificaba, se inventaba una cita "Page 1, Abstract" marcada como verificada. | El claim queda con fuente **"no localizada literalmente"** (`verified=False`) y no cuenta como cita verificada. | `test_hybrid_never_fabricates_fallback_citation_and_reports_script_failures` |
| 2 | Crítico | El filtro AST se evadía con `__import__`, `getattr(os, "sys"+"tem")`, `os.execv`, `open("/etc/passwd")`, `pd.read_csv("http://...")`. | Segunda capa: guardia en tiempo de ejecución (*audit hook*, PEP 578). Bloquea red, procesos y lectura/escritura fuera del sandbox. | `test_runtime_guard_*`, `test_ast_guard_*` |
| 3 | Crítico | Los scripts R recibían todas las variables de entorno (incluidas las llaves API). | Python y R reciben un entorno sin variables con `KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `CREDENTIAL` o `AUTH`. | `test_python_and_r_sandboxes_do_not_see_api_keys` |
| 4 | Alto | CitationGuard aceptaba citas con números alterados al final, frases invertidas, citas de 3 letras y frases inventadas sobre un CSV. | Coincidencia **literal y en orden**, con palabras y números completos (`RX81,4` no vale por `RX81,40`; `1, 25` no vale por `1.25`). Tolera ligaduras, guiones de corte de línea, comillas tipográficas y `...`. En tablas se busca la frase en el índice y, si el archivo es pequeño (≤ 256 KB; en Excel, ≤ 200 filas por hoja), en todas sus filas. El rango de líneas de código debe existir completo. | `test_citation_guard_*` |
| 5 | Alto | PDF escaneado o corrupto daba un "Evidence Check" vacío. | Entrada explícita **`Cannot be assessed`** con el motivo, y aviso en "Could not be run". | `test_scanned_and_corrupt_pdfs_get_explicit_cannot_be_assessed` |
| 6 | Alto | En modo determinista, números de página o metadatos de una anomalía marcaban como `Not supported` claims que no tenían relación. | Una anomalía solo afecta al claim que contiene literalmente el fragmento señalado. | `test_page_number_does_not_create_false_not_supported` |
| 7 | Alto | En `hybrid`, los scripts del autor que fallaban no aparecían en "Failed". El modo determinista no bajaba la recomendación. | "Failed"/"Could not be run" combinan los resultados del sandbox. Un script del autor que falla lleva a `Major revision`. | test híbrido (#1) |
| 8 | Medio | Excel con títulos encima de la tabla daba columnas `Unnamed`. | Detección automática de la fila de encabezado (primeras 15 filas). | `test_excel_with_title_rows_above_header_is_profiled_with_real_columns` |
| 9 | Medio | Los notebooks `.ipynb` del autor nunca se ejecutaban. | Se ejecutan en el sandbox. Las líneas mágicas (`%`, `!`) se comentan. | `test_supplied_notebook_is_executed_in_sandbox` |
| 10 | Medio | Una colección con carpetas y PDFs sueltos ignoraba los PDFs sueltos (si falta un dossier, la colección puntúa 0). | Cada PDF suelto en la raíz es un paper. | `test_mixed_collection_with_folders_and_loose_pdfs_reviews_every_paper` |
| 11 | Medio | Tablas con más de 50 000 filas se recortaban sin avisar. | Aviso explícito en el dossier. | `test_large_csv_truncation_is_reported` |
| 12 | Medio | Cross-paper marcaba como "dato compartido" un `LICENSE` idéntico o "TCGA" citado solo en Referencias, y duplicaba clusters. | Excluye archivos boilerplate y la sección de Referencias. Un solo cluster por par de papers. | `test_cross_paper_*` |
| 13 | Bajo | `cli.py`, `llm/__init__.py`, `.env.example` y un comentario decían "Gemini Flash" para la fase 1. | Ahora dicen Claude Haiku (Gemini queda solo como respaldo). | — |

## 3. Pendiente (sugerido para Antigravity, sin duplicar)

1. **✅ Completado por Antigravity (`f6aa0a5` → `main`):** Tras PR #1–#12 (cuerpo íntegro `85k`, títulos por fuente, desigualdades Unicode, OCR local offline y `93` pruebas), la corrida final de los 5 papers starter alcanzó: `deterministic` (`33.65 s`, `$0.00`, `60/60`, `CIR 100%`, `EVR avg 12.0`); `hybrid` (`168.24 s`, `$0.622`, `10/10` scripts en sandbox bajo PEP 578, `5/5` títulos reales, `96` citas verificadas y `4` no literales bloqueadas por `CitationGuard`, `0` fabricadas en salida, `CIR 96.0%`, `EVR avg 0.0982`). Se actualizaron `README.md`, `RESOURCE_POLICY.md` y `docs/ARQUITECTURA.md`.
2. **Probar el notebook `notebooks/run_paper_auditor.ipynb` de punta a punta en Kaggle.** La celda de instalación por `git+https://...` solo funciona cuando el repo sea público. Mientras siga privado, usar la instalación local.
3. **Sandbox de R y código nativo (decidido):** se mantiene la ejecución automática de scripts y notebooks (`.py`, `.R`, `.ipynb`) para no perder la verificación del código de los autores. La guardia solo cubre Python: R y las extensiones nativas (C) pueden saltársela, y R solo recibe un entorno limpio y `timeout`. El aislamiento se hace a nivel de entorno: correr el auditor en Kaggle con Internet desactivado o dentro de un contenedor sin red.
4. **✅ Completado en PR #11 y PR #12 (OCR local 100% offline):** se agregó OCR opcional vía PyMuPDF + Tesseract (`_OCR_LOCK` thread-safe, disparado solo en páginas raster `<80` chars, `150 DPI`, tope de 15 páginas) con cero dependencias Python adicionales y cero sobrecosto en PDFs digitales. Cuando `tesseract` no está instalado, mantiene el fallback limpio `Cannot be assessed` a `$0.00`.
5. **✅ Completado en PR #6 (conflictos cross-paper):** se agregó `merge_cross_paper_conflicts` para deduplicar conflictos heurísticos frente a la síntesis verificada por LLM (máximo un conflicto por par de papers).
