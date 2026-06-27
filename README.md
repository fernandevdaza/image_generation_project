# Spark Image Studio

Frontend y backend mínimo para editar imágenes con una foto de entrada, un prompt y ComfyUI corriendo en una DGX Spark.

## Arquitectura

```text
Browser
  -> backend Python en este proyecto
  -> ComfyUI API en la Spark
  -> workflow API exportado desde ComfyUI
  -> imagen final servida por el backend
```

El navegador no llama directo a ComfyUI. El backend se encarga de subir la imagen, parchear el workflow, crear el job, esperar el resultado y exponer la salida.

## Ejecutar

Desde esta carpeta:

```bash
python3 backend/server.py
```

Abre:

```text
http://127.0.0.1:7860
```

Si lo corres dentro de la DGX Spark y quieres entrar desde otra PC:

```bash
HOST=0.0.0.0 python3 backend/server.py
```

Luego abre:

```text
http://IP_DE_LA_SPARK:7860
```

## Requisitos en la Spark

ComfyUI debe estar corriendo y accesible para el backend:

```bash
python3 main.py --listen 0.0.0.0 --port 8188
```

Por defecto el backend apunta a:

```text
http://127.0.0.1:8188
```

Puedes cambiarlo:

```bash
COMFYUI_BASE_URL=http://127.0.0.1:8188 python3 backend/server.py
```

## Workflow

El backend espera este archivo:

```text
workflows/qwen-image-edit-api.json
```

Ese archivo debe ser un workflow exportado desde ComfyUI con `File -> Export Workflow (API)`. Más detalles en `workflows/README.md`.

Guía completa de integración:

```text
docs/comfyui-config.md
```

## Probar sin ComfyUI

Para validar solo el frontend/backend:

```bash
MOCK_COMFYUI=true python3 backend/server.py
```

Esto genera un SVG falso como salida y no llama a ComfyUI.

## Variables útiles

```bash
HOST=0.0.0.0
PORT=7860
COMFYUI_BASE_URL=http://127.0.0.1:8188
WORKFLOW_PATH=workflows/qwen-image-edit-api.json
MAX_UPLOAD_MB=24
JOB_TIMEOUT_SECONDS=600
```

Si la detección automática no encuentra los nodos:

```bash
COMFY_IMAGE_NODE=12
COMFY_PROMPT_NODE=45
COMFY_NEGATIVE_NODE=46
```
