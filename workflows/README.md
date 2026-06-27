# Workflows

Guarda aquí el workflow exportado desde ComfyUI en formato API.

Ruta esperada por defecto:

```text
workflows/qwen-image-edit-api.json
```

En ComfyUI:

1. Arma y prueba el flujo con una imagen de entrada y un prompt.
2. Activa `Dev mode` si no ves la opción de exportación API.
3. Usa `File -> Export Workflow (API)`.
4. Guarda el JSON como `workflows/qwen-image-edit-api.json`.

El backend intenta detectar automáticamente:

- Nodo `Load Image` para reemplazar la foto subida.
- Nodo de texto positivo para reemplazar el prompt.
- Nodo de texto negativo si existe.
- Campos comunes como `seed`, `steps`, `cfg`, `guidance`, `width`, `height`, `denoise` o `strength`.

Si tu workflow usa nodos custom y la detección automática falla, define ids manualmente:

```bash
export COMFY_IMAGE_NODE=12
export COMFY_IMAGE_FIELD=image
export COMFY_PROMPT_NODE=45
export COMFY_PROMPT_FIELD=text
export COMFY_NEGATIVE_NODE=46
export COMFY_NEGATIVE_FIELD=text
```

Puedes ver los ids dentro del JSON exportado.
