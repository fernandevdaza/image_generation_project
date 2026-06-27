# Configurar Spark Image Studio con ComfyUI

Esta app usa ComfyUI como motor interno. El navegador habla con `backend/server.py`, y el backend habla con la API de ComfyUI.

## 1. Arrancar ComfyUI en la Spark

En la DGX Spark:

```bash
cd ~/ComfyUI
python3 main.py --listen 0.0.0.0 --port 8188
```

Si usas un virtualenv:

```bash
cd ~/ComfyUI
source venv/bin/activate
python3 main.py --listen 0.0.0.0 --port 8188
```

Comprueba que la API responde desde la misma Spark:

```bash
curl http://127.0.0.1:8188/system_stats
```

Si entras desde tu PC externa, abre:

```text
http://IP_DE_LA_SPARK:8188
```

Importante: cualquier descarga iniciada con clicks en ese navegador baja a tu PC. Para que los modelos queden en la Spark, descárgalos por SSH dentro de las carpetas de ComfyUI.

## 2. Preparar el workflow en ComfyUI

En ComfyUI crea y prueba primero el flujo normal, manualmente:

```text
Load Image -> modelo de edición -> Save Image
Prompt positivo -> modelo de edición
Prompt negativo -> modelo de edición, si el modelo lo usa
```

Para que este backend pueda parchear el workflow automáticamente, conviene que el workflow tenga:

- Un nodo `Load Image`.
- Un campo de prompt positivo, idealmente en un nodo titulado `Positive Prompt`.
- Un campo de prompt negativo, idealmente en un nodo titulado `Negative Prompt`.
- Un nodo final `Save Image`.
- Campos estándar si quieres controlarlos desde el front: `seed`, `steps`, `cfg`, `guidance`, `width`, `height`, `denoise` o `strength`.

Prueba el workflow dentro de ComfyUI antes de exportarlo. Si no funciona en ComfyUI, tampoco va a funcionar desde este frontend.

## 3. Exportar el workflow API

En ComfyUI:

1. Abre `Settings`.
2. Activa `Dev mode` si no ves opciones API.
3. Usa `File -> Export Workflow (API)`.
4. Guarda el archivo exportado en este proyecto:

```text
workflows/qwen-image-edit-api.json
```

El nombre no es obligatorio, pero esa es la ruta por defecto del backend.

Si quieres usar otra ruta:

```bash
WORKFLOW_PATH=/ruta/al/workflow-api.json python3 backend/server.py
```

## 4. Arrancar Spark Image Studio en la Spark

En otra terminal SSH, desde esta carpeta:

```bash
cd /Users/fernandev/Coding/proyecto-spark
HOST=0.0.0.0 COMFYUI_BASE_URL=http://127.0.0.1:8188 python3 backend/server.py
```

Abre desde tu PC:

```text
http://IP_DE_LA_SPARK:7860
```

Si copiaste este proyecto a Linux dentro de la Spark, usa la ruta donde lo copiaste en vez de `/Users/fernandev/Coding/proyecto-spark`.

## 5. Si el backend corre en tu Mac y ComfyUI en la Spark

También puedes dejar el backend en tu Mac y abrir un túnel SSH hacia ComfyUI:

```bash
ssh -L 8188:127.0.0.1:8188 sergio@spark-06b4
```

Luego en tu Mac:

```bash
cd /Users/fernandev/Coding/proyecto-spark
COMFYUI_BASE_URL=http://127.0.0.1:8188 python3 backend/server.py
```

Abre:

```text
http://127.0.0.1:7860
```

Este modo sirve para desarrollo, pero para una demo más real conviene correr backend y ComfyUI en la Spark.

## 6. Configurar nodos manualmente si falla la detección

Si al generar ves un error como:

```text
No pude encontrar el nodo del prompt
```

abre `workflows/qwen-image-edit-api.json` y busca los ids de nodos. Un nodo se ve así:

```json
{
  "45": {
    "class_type": "CLIPTextEncode",
    "inputs": {
      "text": "example prompt"
    },
    "_meta": {
      "title": "Positive Prompt"
    }
  }
}
```

Arranca el backend indicando esos ids:

```bash
COMFY_IMAGE_NODE=12 \
COMFY_PROMPT_NODE=45 \
COMFY_NEGATIVE_NODE=46 \
HOST=0.0.0.0 \
COMFYUI_BASE_URL=http://127.0.0.1:8188 \
python3 backend/server.py
```

Si el campo no se llama `text` o `image`, también puedes definirlo:

```bash
COMFY_IMAGE_NODE=12 \
COMFY_IMAGE_FIELD=image \
COMFY_PROMPT_NODE=45 \
COMFY_PROMPT_FIELD=prompt \
python3 backend/server.py
```

## 7. Checklist de diagnóstico

ComfyUI responde:

```bash
curl http://127.0.0.1:8188/system_stats
```

El backend ve ComfyUI y el workflow:

```bash
curl http://127.0.0.1:7860/api/health
```

El workflow existe:

```bash
ls -lh workflows/qwen-image-edit-api.json
```

El frontend abre:

```text
http://127.0.0.1:7860
```

## 8. Probar sin ComfyUI

Para validar solo la interfaz:

```bash
MOCK_COMFYUI=true python3 backend/server.py
```

Esto no usa GPU ni modelos. Solo confirma que el frontend, el upload y la cola de jobs funcionan.
