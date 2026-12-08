# AGENTS.md — Reglas de colaboración entre agentes (Antigravity, Devin, Claude Code y Codex/ChatGPT)

Este archivo lo leen **todos los agentes** (Google Antigravity, Devin, Claude Code, ChatGPT/Codex y cualquier otro) antes de empezar una tarea en `nebula-paper-auditor`. Su objetivo: **sinergia sin trabajo duplicado, sin conflictos de Git y sin fuga de credenciales o datos.**

## 1. Roles

| Agente | Rol | Qué hace | Qué NO hace |
|---|---|---|---|
| **Google Antigravity** | Guardián e integrador | Define interfaces y esquemas, corre la colección real de Kaggle en el entorno local, revisa los PRs, actualiza cifras reales y hace el *merge* a `main`. | Subir datos de Kaggle al repo; empujar commits a ramas de otros agentes. |
| **Devin / Claude Code / Codex** | Soporte y auditoría adversarial | Escriben código, pruebas, revisiones adversariales y correcciones en `src/paper_auditor/` y `tests/`, siempre con **datos sintéticos**. Abren PRs en su propia rama y corrigen hallazgos de revisión. | Hacer *merge*; usar credenciales de Kaggle; empujar a `main` o a ramas de otro agente. |

## 2. Ramas y Pull Requests

1. **Nadie empuja directo a `main`.** Todo entra por PR.
2. **Solo Antigravity hace el *merge*** a `main` (con la cuenta del dueño del repo), después de validar con la colección real.
3. Ramas por agente: `antigravity/<tema>`, `devin/<tema>`, `claude/<tema>` o `codex/<tema>`.
4. **Un solo escritor por rama.** Si necesitas un cambio en la rama del otro agente, pídelo con un comentario en su PR; no empujes commits ahí.
5. Antes de empezar, revisa las ramas y PRs abiertos (`git fetch && git branch -r`, pestaña *Pull requests*) para no repetir algo que ya está en curso.

## 3. Credenciales y datos

1. **La API de Kaggle (`~/.kaggle/kaggle.json`, `KAGGLE_KEY`, `KAGGLE_API_TOKEN`) es exclusiva del entorno local de Antigravity.** Devin nunca configura esas credenciales ni llama a Kaggle.
2. **Cero datos de Kaggle en Git (Regla 4(c)).** Nunca se suben `competition_data/`, `AI_Robotix_Hackathon_Papers/`, `*.zip`, `outputs/` ni `.env`; tampoco muestras o recortes de esos archivos, ni dentro de `tests/`.
3. **Las pruebas usan datos sintéticos.** Se crean dentro del test (carpeta temporal `tmp_path`) imitando la *forma* de los datos reales: columnas, tipos y rarezas como encabezados desplazados, PDFs sin texto o CSVs grandes. Antigravity describe esa forma en el issue o en el handoff, **sin copiar valores reales**.
4. Ninguna llave API se escribe en archivos, logs ni comentarios de PR.

## 4. Propiedad de archivos

| Responsable | Archivos |
|---|---|
| **Antigravity** | `notebooks/run_paper_auditor.ipynb`, cifras reales de `README.md`, `RESOURCE_POLICY.md`, `pyproject.toml`, handoffs (`docs/HANDOFF_*.md`) y el Kaggle Writeup. También puede abrir PRs en `antigravity/*` sobre `src/paper_auditor/` (prompts, routing LLM o telemetría tras corridas reales), revisando antes que no choque con un PR abierto de Devin. |
| **Devin** | Los módulos de `src/paper_auditor/` y `tests/` que indique cada issue o handoff, y su nota de entrega (`docs/AUDITORIA_DEVIN.md` u otra similar). |
| **Compartido (avisar en el PR)** | `docs/ARQUITECTURA.md`, `docs/GUIA_RAPIDA_NO_CODE.md`, este `AGENTS.md`. |

Si una tarea obliga a tocar un archivo del otro agente, dilo en la descripción del PR.

## 5. Reglas técnicas no negociables

1. **Aislamiento de IP:** nada de este repo importa ni copia código, ontologías o recetas de `Nebula_Origin_Intelligence` (café, cacao, vino, OriginBlok interno).
2. **Reglas 5(a)(ii) y 5(b) estrictamente separadas:** nunca buscar ni utilizar evaluaciones, revisiones por pares, comentarios, avisos de retractación ni reanálisis externos de terceros (`allow_external_retrieval=False` + firewall en `resource_fetcher.py`). Sí se permite identificar y descargar de forma segura los datasets públicos, repositorios de código y suplementos citados literalmente por el propio artículo (`allow_cited_resource_fetch=True` en modo `hybrid`, con anti-SSRF y staging aislado bajo `fetched/`). Lo que sea restringido (`dbGaP`, `Synapse`, `EGA`) o no pueda comprobarse se marca como `Cannot be assessed`.
3. **Sin citas inventadas:** toda cita aprobada debe coincidir literalmente con un archivo de la colección (lo verifica `CitationGuard`).
4. **Sandbox:** scripts y notebooks de los autores (`.py`, `.R`, `.ipynb`) se ejecutan. Como la guardia solo cubre Python, el aislamiento del código nativo (C/R) se hace en el entorno: Kaggle con Internet desactivado o un contenedor sin red.
5. **Documentación:** todos los `.md` van en español `ES-419`, estilo manual No-Code / Low-Code. El código, los commits y los títulos de PR van en inglés.

## 6. Antes de abrir o actualizar un PR

```bash
ruff check src tests
pytest tests -q
```

Ambos deben pasar. Con cada cambio de código, actualiza los `.md` que lo describen.

## 7. Traspaso entre agentes

- **De Antigravity a Devin:** un issue de GitHub o un `docs/HANDOFF_*.md` con el alcance, los archivos permitidos y la forma de los datos.
- **De Devin a Antigravity:** la descripción del PR (o una nota `.md` en el PR) dice **qué se hizo, con qué prueba y qué queda pendiente** para el otro agente.
- **Validación final:** Antigravity corre la colección real sobre el commit exacto del PR, publica las cifras en un comentario del PR y, si todo está bien, hace el *merge*.

> Antes de hacer público el repositorio para la entrega en Kaggle, revisa este archivo junto con `docs/HANDOFF_*.md` y quita cualquier detalle operativo interno.
