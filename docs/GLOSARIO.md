# Glosario para Principiantes — Nebula Paper Auditor

> **¿Nuevo en herramientas de ciencia verificable o inteligencia artificial?**  
> Este glosario explica en español claro —sin tecnicismos innecesarios y con pronunciación aproximada entre `[corchetes]`— todos los términos que aparecen en la documentación, en los informes (*dossiers*) y en el código de **Nebula Paper Auditor**.
>
> *Si prefieres empezar por el manual paso a paso para ejecutar la herramienta sin programar, revisa primero la [Guía Rápida (No-Code / Low-Code)](./GUIA_RAPIDA_NO_CODE.md).*

---

## 1. Reglas de Red, Fuentes y Seguridad en Descargas

| Término (y pronunciación) | Qué significa en palabras sencillas |
|---|---|
| **Dataset** `[DÉI-ta-set]` | Un conjunto de datos (por ejemplo, una tabla de mediciones en finca, resultados clínicos o conteos genéticos) que los autores usaron para llegar a sus conclusiones. |
| **Repositorios científicos públicos** *(GitHub `[GUIT-jab]`, GitLab `[GUIT-lab]`, Zenodo `[se-NO-do]`, Figshare `[FIG-sher]`, OSF `[o-e-se-E-fe]`, Dryad `[DRÁI-ad]`, NCBI GEO `[e-ne-ce-be-I YÍ-o]`)* | Bibliotecas abiertas en internet donde los investigadores guardan el código y las tablas de sus artículos para que cualquiera pueda repetir los cálculos. Bajo la **Regla 5(a)(ii)**, si una carpeta solo trae el PDF del artículo, el auditor puede descargar automáticamente estos recursos cuando el propio artículo los cita. |
| **Portal de acceso controlado** *(Synapse, dbGaP, EGA)* | Bases de datos con información sensible (por ejemplo, datos genéticos de pacientes) que exigen permiso institucional o firma de acuerdo de uso. El auditor los detecta, no intenta descargarlos y los reporta con claridad como acceso restringido (`restricted`). |
| **Firewall** `[FÁI-er-uol]` *(Regla 5.b)* | Un "muro de control" programado en el código que revisa cada enlace antes de abrirlo. Bloquea buscadores (Google, Bing) y sitios donde terceros opinan o critican artículos (**PubPeer** `[PAB-pir]`, **RetractionWatch** `[ri-TRÁK-shon-uoch]`), garantizando que la evaluación salga solo de la evidencia propia del estudio y nunca de reseñas ajenas. |
| **Anti-SSRF** `[án-ti e-se-e-se-e-rre-E-fe]` *(y Anti-DNS-rebinding)* | Defensa de seguridad contra enlaces maliciosos disfrazados que intentan apuntar a la red interna del equipo donde corre el programa (por ejemplo `127.0.0.1` o metadatos de la nube). El sistema comprueba que la dirección de red sea pública antes de conectar, en cada redirección y al abrir la conexión real. |
| **Anti-Zip-Slip / Tar-Slip** | Protección al descomprimir archivos `.zip` o `.tar.gz`: impide que un archivo comprimido manipulado escriba fuera de su carpeta temporal o consuma memoria infinita (bombas de compresión). |

---

## 2. Lectura de Documentos y Datos (Ingesta)

| Término (y pronunciación) | Qué significa en palabras sencillas |
|---|---|
| **Ingesta paralela** | En lugar de leer una colección de artículos uno por uno en fila, el sistema lee varios al mismo tiempo para reducir el tiempo total de espera. |
| **OCR local offline** `[o-ce-E-rre of-LÁIN]` | *Reconocimiento Óptico de Caracteres* sin internet. Algunos PDF antiguos (por ejemplo, artículos escaneados de 1980) son imágenes en las que no se puede seleccionar texto. Si `tesseract` está instalado en el equipo, el OCR convierte esas páginas en texto real de forma local; si no está instalado, el sistema informa con honestidad que no puede evaluar el texto. |
| **Motor Rust `calamine`** `[RÁST KÁ-la-main]` | Librería de lectura de Excel escrita en el lenguaje de alto rendimiento **Rust**. Permite abrir hojas de cálculo científicas muy pesadas (de decenas de megabytes) en pocos segundos. |
| **Binarios `.rda` / `.RData` / `.rds`** `[punto e-rre-de-A]` | Formatos propios del lenguaje estadístico **R** para guardar tablas y objetos de análisis. Excel no puede abrirlos directamente, pero Nebula Paper Auditor los lee de forma nativa en Python. |
| **SHA-256** `[e-se-a-che-A dos-cincuenta y seis]` | Una "huella digital" única calculada sobre el contenido exacto de un archivo. Si dos artículos distintos tienen un archivo con el mismo `SHA-256`, el sistema confirma con certeza matemática que comparten exactamente el mismo conjunto de datos. |

---

## 3. El Laboratorio Seguro (*Sandbox*)

| Término (y pronunciación) | Qué significa en palabras sencillas |
|---|---|
| **Sandbox** `[SÁND-boks]` | Literalmente "caja de arena": una copia temporal y aislada donde el sistema ejecuta los programas de análisis de cada artículo. Si un programa falla o intenta modificar archivos, nunca toca la carpeta original ni el resto del computador. |
| **Script** `[eskript]` | Un programa pequeño (en Python `[PÁI-ton]` o en R) que ejecuta cálculos concretos: promedios, porcentajes, conteos de pacientes o pruebas estadísticas. |
| **Filtro AST** `[a-e-se-TÉ]` | Revisión previa del "plano interno" de un script de Python antes de ejecutarlo. Si detecta instrucciones de red o comandos del sistema, bloquea el script antes de que arranque. |
| **Audit hook PEP 578** `[Ó-dit juk pep quinientos setenta y ocho]` | Vigilante integrado en el propio intérprete de Python. Incluso si un script intenta disfrazar una instrucción prohibida para sortear el filtro previo, este vigilante la frena en vivo. |
| **Closure inmutable** `[KLÓU-sher]` | Forma de guardar las reglas del vigilante PEP 578 dentro de un contenedor cerrado al que el código del artículo no puede acceder ni alterar mientras se ejecuta. |
| **`HOME` aislado y limpieza de entorno** | En Linux y macOS, la carpeta `HOME` `[JÓUM]` guarda credenciales personales. Al ejecutar scripts en el sandbox, se asigna una carpeta `HOME` temporal vacía y se eliminan las llaves API del entorno para evitar cualquier fuga accidental. |

---

## 4. Modelos de IA, Citas y Veredictos

| Término (y pronunciación) | Qué significa en palabras sencillas |
|---|---|
| **Claim** `[KLÉIM]` | Una afirmación científica concreta del artículo que puede ponerse a prueba con datos o cálculos (por ejemplo: *"5 de 22 tumores presentaron la mutación IDH1"*). |
| **Veredictos oficiales** | Las tres etiquetas confirmadas para evaluar cada afirmación:<br>• **`Verified`** `[VÉ-ri-faid]`: confirmada con evidencia verificable o recálculo.<br>• **`Contradicted`** `[kon-tra-DÍK-ted]`: contradicha por un error aritmético, estadístico o discrepancia comprobada contra los datos.<br>• **`Cannot be assessed`** `[ka-NÓT bi a-SÉST]`: no evaluable por falta de datos crudos, código ejecutable o acceso restringido. |
| **CitationGuard determinista** `[sai-TÉI-shon gard]` | El "guardia de citas". *Determinista* significa que **no usa IA**, sino reglas exactas de texto: comprueba que cada cita exista literalmente en el archivo indicado, sin alterar números, signos de desigualdad (`≤`, `≥`, `≠`) ni recortar negaciones (`no`, `not`, `never`). Si una cita no coincide, se elimina antes de generar el informe. |
| **Token** `[TÓU-ken]` | Unidad básica de texto (aproximadamente una palabra o fracción de palabra) que los modelos de IA usan para medir cuánto texto procesan y cuánto cuesta una consulta. |
| **Modo `deterministic` vs. `hybrid`** | • **`deterministic`** (`$0.00`): corre 100% en tu equipo sin llaves API ni costo.<br>• **`hybrid`** (`~$0.12/paper`): combina verificación local + dos modelos de IA en equipo (`Claude Haiku 5.5` para extracción/código rápido y `Claude Sonnet 5` para revisión profunda), con respaldo automático en `Gemini`. |

---

## 5. Informes, Métricas y Validación

| Término (y pronunciación) | Qué significa en palabras sencillas |
|---|---|
| **Review Dossier** `[do-SIÉR]` | El informe completo de auditoría (en Markdown `.md` y en JSON `.json`) que se genera para cada artículo, siempre con las 7 secciones obligatorias. |
| **Errata / Correction** | Aviso oficial que publica una revista científica cuando se descubre un error después de publicar el artículo. Si viene dentro de la carpeta oficial del artículo (Regla 5.a.i), el auditor la detecta y la compara contra las tablas entregadas. |
| **CIR (*Citation Integrity Rate*)** `[ce-i-E-rre]` | Porcentaje de citas propuestas que pasaron la prueba literal de `CitationGuard`. El objetivo es **100%** (y **0 citas fabricadas** en los reportes finales). |
| **EVR (*Evidence Value per Resource*)** `[e-ve-E-rre]` | Métrica propia de eficiencia del ecosistema Nebula: mide cuánta evidencia científica verificada se produce en relación con los tokens, llamadas de IA y dólares consumidos. Premia rigor alto con bajo consumo de recursos. |
| **Auditoría adversarial** | Revisión en la que otros agentes o revisores actúan como "atacantes amistosos" para intentar romper las defensas del sistema y descubrir errores reales antes de publicar. |
| **Pruebas automáticas (`tests`)** | Chequeos programados (`pytest`) que verifican en segundos que todas las funciones, reglas de seguridad y correcciones anteriores siguen funcionando sin romperse. |

---

## 6. Uso Práctico y Licencia

| Término (y pronunciación) | Qué significa en palabras sencillas |
|---|---|
| **Llave API** *(por ejemplo `ANTHROPIC_API_KEY` o `GEMINI_API_KEY`)* | Contraseña privada de un proveedor de IA. Nunca se guarda en el código: el usuario o el juez la exporta como variable de entorno en su equipo (y si no se coloca ninguna, el sistema corre gratis en modo local). |
| **Notebook de Kaggle / Colab** `[NÓUT-buk de KÁ-gol]` | Cuaderno interactivo en el navegador donde basta presionar **"Run All"** para instalar dependencias y ejecutar una auditoría completa sin configurar nada en tu computador. |
| **No-Code / Low-Code** `[nóu-kóud]` | Enfoque pensado para personas que no programan (productores agrícolas, investigadores de campo, docentes o estudiantes), con guías claras y ejecución en un solo comando o un clic. |
| **Licencia MIT** `[e-me-i-TÉ]` | Licencia de software abierto reconocida internacionalmente que permite usar, estudiar, compartir y mejorar este código de forma libre y transparente. |
