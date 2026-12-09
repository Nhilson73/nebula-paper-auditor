# Guía Rápida (Usuarios No-Code y Low-Code)

> **Bienvenido a Nebula Paper Auditor.**  
> *Democratizamos la ciencia verificable para reducir la brecha tecnológica entre lo rural y lo urbano.*  
> **Creemos que la IA debe servir para la buena vida.**  
> No necesitas saber programar para usar esta herramienta ni para entender cada resultado. Aquí está todo explicado en español claro, paso a paso.

---

## 1. ¿Para qué sirve esta herramienta en la práctica?

Piensa en un caso concreto: trabajas en una finca, una cooperativa, un hospital regional o una universidad, y lees un artículo científico que promete un resultado llamativo:
> *"Este método mejora en 40% el rendimiento (p < 0.01)."*

Antes de invertir tiempo o dinero en ese estudio, conviene responder **4 preguntas**:
1. **¿Los números son consistentes?** (Por ejemplo: si dice *"12 de 50 personas (35%)"*, en realidad `12 ÷ 50 = 24%`, ¡no 35%!).
2. **¿Los datos adjuntos respaldan lo que dice el texto?** (Al abrir el Excel o los datos de R, ¿dan los mismos resultados?).
3. **¿Hay correcciones, erratas o datos faltantes?** (¿El estudio publicó una fe de erratas después? ¿Falta el código para repetir el cálculo?).
4. **¿La IA no se inventó las citas?** (¿La frase que me muestra existe literalmente en esa página del PDF?).

**Nebula Paper Auditor responde automáticamente esas 4 preguntas**: usa todos los archivos que tú le entregas en la carpeta (Regla 5.a.i) y, si un artículo viene **solo en PDF** pero cita sus propios datos públicos o código (`GitHub`, `Zenodo`, `Figshare`, `OSF`, `Dryad`, `NCBI GEO`), puede descargarlos automáticamente en una carpeta aislada para comprobarlos (Regla 5.a.ii) — **sin buscar nunca reseñas, críticas ni evaluaciones de terceros en internet** (Regla 5.b). Al final te entrega un **Dossier de Revisión** fácil de leer por cada artículo.

---

## 2. Cómo usarlo en 3 pasos (Sin gastar un solo centavo — $0.00)

No necesitas tarjeta de crédito ni cuentas pagas para empezar.

### Opción A: En tu computador (copiar y pegar según tu sistema)
Solo necesitas tener instalado **Python 3.11 o superior** (gratis en [python.org](https://www.python.org/downloads/); en Windows marca la casilla **"Add Python to PATH"** al instalar).

1. **Descarga el proyecto** (botón verde `Code → Download ZIP` en GitHub) y descomprímelo.
2. **Abre una terminal dentro de la carpeta del proyecto**, elige tu sistema operativo y copia/pega el bloque correspondiente:

#### Linux
```bash
# 1) Instalar (solo la primera vez)
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

# 2) Auditar cualquier carpeta de papers ($0.00 en modo determinista)
python -m paper_auditor --collection /ruta/a/carpeta_de_papers --output ./outputs --mode deterministic
```

#### macOS
```zsh
# 1) Instalar (solo la primera vez)
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

# 2) Auditar cualquier carpeta de papers ($0.00 en modo determinista)
python -m paper_auditor --collection /Users/tu_usuario/carpeta_de_papers --output ./outputs --mode deterministic
```

#### Windows — Paso a paso recomendado con Git Bash (evita bloqueos de PowerShell)
Si nunca has usado una terminal en Windows, **Git Bash** es la forma más limpia y sin errores:
1. Instala **Python 3.11+** gratis desde [python.org/downloads](https://www.python.org/downloads/) *(marca la casilla **"Add Python to PATH"** al instalar)*.
2. Instala **Git Bash (Git for Windows)** gratis desde [git-scm.com/downloads/win](https://git-scm.com/downloads/win) *(solo dale **Next** a todo hasta finalizar)*.
3. Descomprime el `.zip` del proyecto (**clic derecho → Extraer todo...**) y entra a la carpeta descomprimida hasta ver `README.md`, `pyproject.toml`, `docs/` y `src/`.
4. Haz **clic derecho en un espacio vacío** dentro de esa carpeta → **"Open Git Bash here"** *(en Windows 11: clic en "Mostrar más opciones" → "Open Git Bash here")*.
5. Copia y pega este bloque en la ventana de Git Bash:
```bash
# 1) Instalar (solo la primera vez — tarda 1-2 minutos)
py -m venv .venv
source .venv/Scripts/activate
pip install -e .

# 2) Auditar cualquier carpeta de papers ($0.00 en modo determinista)
python -m paper_auditor --collection "C:/Users/tu_usuario/Downloads/mis_papers" --output ./outputs --mode deterministic

# 3) Abrir el visor visual en tu navegador (opcional)
start docs/index.html
```
*(Truco en Git Bash: también puedes escribir `python -m paper_auditor --collection `, arrastrar tu carpeta de PDFs con el ratón directo a la ventana negra para que escriba la ruta sola, y cerrar con ` --output ./outputs --mode deterministic`.)*

#### Windows (alternativa sin Git Bash: PowerShell o CMD)
Estando dentro de la carpeta descomprimida, haz clic arriba en la **barra de dirección** del Explorador de Windows, escribe `powershell` y presiona **Enter**:
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
python -m paper_auditor --collection "C:\ruta\a\carpeta_de_papers" --output .\outputs --mode deterministic
```
*(Si PowerShell bloquea la activación de scripts con texto rojo, escribe `cmd` + Enter en esa misma ventana y pega:)*
```bat
.venv\Scripts\activate.bat
pip install -e .
python -m paper_auditor --collection "C:\ruta\a\carpeta_de_papers" --output .\outputs --mode deterministic
```

*(Nota para principiantes: si `pip` muestra un aviso diciendo `"A new release of pip is available"`, puedes ignorarlo sin problema. Al terminar, todos los reportes quedan en la carpeta `outputs/` — o en cualquier nombre que elijas después de `--output`.)*

### Opción B: Sin instalar nada (1 clic en Kaggle o Google Colab)
Abre el archivo **[`notebooks/run_paper_auditor.ipynb`](../notebooks/run_paper_auditor.ipynb)** en Kaggle Notebooks o Google Colab y presiona **"Run All"**. Instala todo solo, audita los papers y te muestra los dossiers en pantalla.

---

## 3. ¿Cómo debe verse tu carpeta de entrada?

Solo pon cada artículo en su propia subcarpeta (también funciona si solo pones varios PDFs sueltos):

```text
mi_coleccion/
├── 01_Estudio_A/
│   ├── paper.pdf               # El artículo principal
│   ├── data/                   # Opcional: tablas .xlsx, .xls, .csv, .tsv o .rda (R)
│   └── supplements/            # Opcional: anexos, erratas o código .py / .R
└── 02_Estudio_B/
    └── paper.pdf
```

> **¿Tienes PDFs antiguos escaneados (imagen)?** Si tu equipo o entorno tiene `tesseract` instalado localmente, el sistema aplica **OCR sin internet** de forma automática y te avisa en el reporte; si no está instalado, declara honestamente `Cannot be assessed` sin inventar texto ni gastar créditos.

---

## 4. Cómo leer un Dossier de Revisión (Semáforo Fácil)

Al terminar, abre `outputs/dossiers/<nombre_del_paper>_dossier.md`.
*(Los encabezados y textos internos del Dossier se generan en inglés para compatibilidad con la revisión científica internacional y la rúbrica oficial `Verified` / `Contradicted` / `Cannot be assessed`; aquí tienes el significado exacto en español de cada una de las **7 secciones**)*:

1. **Summary (Resumen):** Qué afirma el artículo en **150 palabras o menos**.
2. **Main Claims (Afirmaciones principales):** Lista numerada con los números clave y su fuente exacta (`archivo | página | frase textual`).
3. **Evidence Check (Verificación de evidencia):** Cada afirmación recibe una de las 3 etiquetas oficiales de la rúbrica:
   - 🟢 **`Verified` (Verificada):** Los datos, el cálculo en el sandbox o la evidencia directa del artículo confirman la afirmación.
   - 🔴 **`Contradicted` (Contradicha):** Se encontró un error aritmético, un p-value imposible o una discrepancia clara entre lo recalculado y lo reportado.
   - ⚪ **`Cannot be assessed` (No evaluable):** Faltan los datos o archivos necesarios para comprobar la afirmación por completo (si solo una parte pudo verificarse, se explica en la justificación qué se comprobó y qué faltó).
4. **Data and Code Check:** Qué tablas y scripts se verificaron, qué falló y qué no se pudo ejecutar.
5. **Reporting Gaps (Brechas de reporte):** Mantiene **estrictamente separados** los **Problemas Documentados** (errores reales o erratas detectadas) de la **Información Faltante** (archivos o métodos que no se entregaron).
6. **Questions for the Authors:** Preguntas concretas y accionables que un revisor humano debería hacerle a los autores.
7. **Recommendation (Decisión editorial):** El auditor elige una de las **4 decisiones oficiales** junto con la **Certeza del auditor** (`Alta`, `Media` o `Baja`):
   - 🟢 **`Accept` (Aceptar):** Datos y código verificados y reproducidos sin errores.
   - 🟡 **`Minor revision` (Revisión menor):** Las tablas se cargaron y verificaron sin discrepancias; solo falta código o aclaraciones menores.
   - 🟡 **`Major revision` (Revisión mayor):** Faltan tanto los datos crudos como el código ejecutable (*certeza Baja*), o se detectaron inconsistencias que exigen corrección (*certeza Media*).
   - 🔴 **`Reject` (Rechazar):** Se comprobaron errores cuantitativos graves directamente contra los propios datos del artículo (*certeza Alta*).

> **¿Por qué un artículo ya publicado sale como `Major revision` (`Certeza: Baja`) y `No evaluable` si solo puse el PDF?**  
> **No significa que el artículo esté mal ni que la herramienta falló.** Significa que Nebula Paper Auditor es científicamente honesto: si en la carpeta solo entregaste el PDF (sin tablas `.csv`/`.xlsx` ni código `.py`/`.R`), nadie puede recalcular los números de forma independiente, así que el auditor se niega a inventar o aprobar "a ciegas". Para hacer una verificación más profunda:
> 1. Agrega en la misma subcarpeta las tablas o suplementos del estudio (`data/`, `supplements/`),
> 2. Añade `--fetch-resources` al comando si el PDF cita datasets o repositorios públicos, o
> 3. Usa `--mode hybrid` para auditar también la consistencia interna del texto y sus tablas con IA.

Al final de la carpeta `outputs/` encontrarás además:
- **`COLLECTION_SUMMARY.md`**: compara **todos los papers juntos** (estudios que comparten datos, hallazgos contradictorios entre papers y qué evidencia falta).
- **`reproduction_scripts/`**: los scripts Python reales que el sistema ejecutó para comprobar los números (puedes volver a correrlos tú mismo para verificar).
- **`_fetched_resources/`** *(opcional)*: cuando un artículo viene solo en PDF y cita datasets o repositorios públicos, aquí se guardan de forma aislada los archivos descargados (tu carpeta original nunca se modifica).
- **`RUN_TELEMETRY.json`**: cuánto tardó, cuánto costó (`$0.00` en modo gratuito) y el puntaje de eficiencia **`EVR`**.

> **¿Prefieres ver el Dossier en español, con semáforos y tarjetas visuales en lugar de texto plano?** Abre [`docs/index.html`](./index.html) directamente en tu navegador (o la página de GitHub Pages cuando el repo esté público) y arrastra cualquier archivo `outputs/dossiers/*_dossier.json` o `outputs/RUN_TELEMETRY.json`. Incluye botón **🌐 Español / English**, demo traducida y resumen guiado en español para principiantes, corriendo **100% local en tu navegador** sin subir nada a internet.

---

## 5. ¿Y si quiero activar el modo profundo con IA (`--mode hybrid`)?

Este modo es **opcional**. En modo `hybrid`, el sistema además **descarga de forma segura datos/código públicos citados por el paper** (si faltan en la carpeta, desactivable con `--no-fetch-resources`), **escribe y ejecuta scripts Python a medida** para recalcular tablas complejas de cada paper y hace una revisión científica profunda (~12 centavos de dólar por paper).

Solo copia `.env.example` a `.env` y pega tu llave de Anthropic (o Gemini):
```env
AUDITOR_MODE=hybrid
ANTHROPIC_API_KEY=sk-ant-...
# Opcional respaldo:
GEMINI_API_KEY=...
```
Luego corre el mismo comando sin `--mode deterministic`:
```bash
python -m paper_auditor --collection /ruta/a/carpeta_de_papers --output ./outputs
```
*(Si prefieres activar la recuperación de datos citados también en modo gratuito `$0.00`, añade `--fetch-resources` junto con `--mode deterministic`.)*
Si alguna llave falla o se queda sin saldo, el sistema continúa: pasa automáticamente al modelo de respaldo o al modo determinista sin costo.

---

## 6. Glosario en 10 Segundos (Sin Tecnicismos)

| Término | Qué significa en palabras sencillas |
|---|---|
| **Claim** | Una afirmación concreta del estudio que se puede comprobar con números o evidencia. |
| **Sandbox** | Un "laboratorio aislado" y seguro donde el sistema corre cálculos en Python/R sin poder acceder a internet ni dañar tus archivos. |
| **CitationGuard** | El "guardia anti-alucinaciones": revisa que cada cita exista palabra por palabra en el archivo original antes de mostrarla. |
| **SHA-256** | Una "huella digital" única de cada archivo. Sirve para detectar si dos estudios usaron exactamente la misma tabla de datos. |
| **CIR (Citation Integrity Rate)** | Porcentaje de citas que pasaron la prueba literal. Nuestro objetivo es siempre **100%**. |
| **EVR (Evidence Value per Resource)** | Puntaje de **eficiencia** heredado de Nebula: mide cuánta evidencia verificable producimos por cada unidad de tokens, llamadas y costo en dólares. Mientras más alto, mejor. |
| **Errata / Correction** | Aviso oficial que publica una revista científica cuando descubre un error en un artículo ya publicado. |

> ¿Quieres ver la explicación sencilla (y cómo se pronuncian) todos los demás términos técnicos del repositorio —como *sandbox*, *firewall*, *OCR offline*, *anti-SSRF* o *licencia MIT*? Consulta el **[Glosario Completo para Principiantes](./GLOSARIO.md)**.
