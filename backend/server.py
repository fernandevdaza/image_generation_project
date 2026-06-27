#!/usr/bin/env python3
from __future__ import annotations

import copy
import json
import mimetypes
import os
import random
import re
import threading
import time
import uuid
from dataclasses import dataclass
from email.parser import BytesParser
from email.policy import default
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib import error, parse, request


ROOT_DIR = Path(__file__).resolve().parents[1]
FRONTEND_DIR = ROOT_DIR / "frontend"
OUTPUT_DIR = ROOT_DIR / "data" / "outputs"

COMFYUI_BASE_URL = os.getenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188").rstrip("/")
WORKFLOW_PATH = Path(
    os.getenv("WORKFLOW_PATH", str(ROOT_DIR / "workflows" / "qwen-image-edit-api.json"))
).expanduser()
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "7860"))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "24"))
POLL_INTERVAL_SECONDS = float(os.getenv("POLL_INTERVAL_SECONDS", "1.5"))
JOB_TIMEOUT_SECONDS = int(os.getenv("JOB_TIMEOUT_SECONDS", "600"))
MOCK_COMFYUI = os.getenv("MOCK_COMFYUI", "").lower() in {"1", "true", "yes"}


class AppError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass
class UploadFile:
    filename: str
    content_type: str
    content: bytes


jobs: dict[str, dict[str, Any]] = {}
jobs_lock = threading.Lock()


def now_ms() -> int:
    return int(time.time() * 1000)


def safe_filename(filename: str) -> str:
    name = Path(filename or "input.png").name
    name = re.sub(r"[^a-zA-Z0-9._-]+", "-", name).strip(".-")
    return name or "input.png"


def json_dumps(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


def read_json_response(response: Any) -> Any:
    body = response.read()
    if not body:
        return None
    return json.loads(body.decode("utf-8"))


def http_json(method: str, path: str, payload: Any | None = None, timeout: int = 30) -> Any:
    url = f"{COMFYUI_BASE_URL}{path}"
    body = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        body = json_dumps(payload)
        headers["Content-Type"] = "application/json"
    req = request.Request(url, data=body, headers=headers, method=method)
    try:
        with request.urlopen(req, timeout=timeout) as response:
            return read_json_response(response)
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise AppError(f"ComfyUI respondió {exc.code}: {detail}", 502) from exc
    except error.URLError as exc:
        raise AppError(f"No pude conectar con ComfyUI en {COMFYUI_BASE_URL}: {exc.reason}", 502) from exc


def encode_multipart(
    fields: dict[str, str],
    files: dict[str, tuple[str, str, bytes]],
) -> tuple[bytes, str]:
    boundary = f"----spark-image-{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")

    for name, (filename, content_type, content) in files.items():
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(
            (
                f'Content-Disposition: form-data; name="{name}"; '
                f'filename="{safe_filename(filename)}"\r\n'
            ).encode()
        )
        chunks.append(f"Content-Type: {content_type or 'application/octet-stream'}\r\n\r\n".encode())
        chunks.append(content)
        chunks.append(b"\r\n")

    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def parse_multipart_form(content_type: str, body: bytes) -> tuple[dict[str, str], dict[str, UploadFile]]:
    if "multipart/form-data" not in content_type:
        raise AppError("El request debe ser multipart/form-data")

    raw_message = (
        f"Content-Type: {content_type}\r\n"
        "MIME-Version: 1.0\r\n\r\n"
    ).encode("utf-8") + body
    message = BytesParser(policy=default).parsebytes(raw_message)

    fields: dict[str, str] = {}
    files: dict[str, UploadFile] = {}

    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if filename:
            files[name] = UploadFile(
                filename=safe_filename(filename),
                content_type=part.get_content_type() or "application/octet-stream",
                content=payload,
            )
        else:
            fields[name] = payload.decode(part.get_content_charset() or "utf-8", errors="replace")

    return fields, files


def post_multipart_to_comfyui(path: str, fields: dict[str, str], files: dict[str, UploadFile]) -> Any:
    encoded_files = {
        key: (upload.filename, upload.content_type, upload.content)
        for key, upload in files.items()
    }
    body, content_type = encode_multipart(fields, encoded_files)
    req = request.Request(
        f"{COMFYUI_BASE_URL}{path}",
        data=body,
        headers={"Content-Type": content_type, "Accept": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=120) as response:
            return read_json_response(response)
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise AppError(f"ComfyUI rechazó la imagen ({exc.code}): {detail}", 502) from exc
    except error.URLError as exc:
        raise AppError(f"No pude subir la imagen a ComfyUI: {exc.reason}", 502) from exc


def load_workflow() -> dict[str, Any]:
    if not WORKFLOW_PATH.exists():
        raise AppError(
            f"No existe el workflow {WORKFLOW_PATH}. Exporta un workflow API desde ComfyUI "
            "y guárdalo ahí, o define WORKFLOW_PATH.",
            422,
        )
    try:
        return json.loads(WORKFLOW_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AppError(f"El workflow no es JSON válido: {exc}", 422) from exc


def node_title(node: dict[str, Any]) -> str:
    meta = node.get("_meta") or {}
    return str(meta.get("title") or node.get("class_type") or "").lower()


def set_node_input(workflow: dict[str, Any], node_id: str, field: str, value: Any) -> bool:
    node = workflow.get(str(node_id))
    if not isinstance(node, dict):
        return False
    inputs = node.setdefault("inputs", {})
    inputs[field] = value
    return True


def patch_configured_node(
    workflow: dict[str, Any],
    node_env: str,
    field_env: str,
    default_field: str,
    value: Any,
    changes: list[str],
) -> bool:
    node_id = os.getenv(node_env)
    if not node_id:
        return False
    field = os.getenv(field_env, default_field)
    if not set_node_input(workflow, node_id, field, value):
        raise AppError(f"{node_env}={node_id} no existe en el workflow", 422)
    changes.append(f"{node_id}.{field}")
    return True


def patch_first_matching_text(
    workflow: dict[str, Any],
    value: str,
    negative: bool,
    changes: list[str],
) -> bool:
    candidates: list[tuple[str, str]] = []
    fallback: list[tuple[str, str]] = []

    for node_id, node in workflow.items():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs") or {}
        title = node_title(node)
        for field in ("text", "prompt", "caption"):
            if field not in inputs:
                continue
            is_negative_title = "negative" in title or "negativo" in title
            if negative and is_negative_title:
                candidates.append((node_id, field))
            elif not negative and not is_negative_title:
                if any(word in title for word in ("positive", "prompt", "text", "clip")):
                    candidates.append((node_id, field))
                else:
                    fallback.append((node_id, field))

    selected = candidates[0] if candidates else (fallback[0] if fallback and not negative else None)
    if not selected:
        return False
    node_id, field = selected
    workflow[node_id]["inputs"][field] = value
    changes.append(f"{node_id}.{field}")
    return True


def patch_all_numeric(workflow: dict[str, Any], fields: tuple[str, ...], value: Any, changes: list[str]) -> int:
    count = 0
    for node_id, node in workflow.items():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs") or {}
        for field in fields:
            if field in inputs:
                inputs[field] = value
                changes.append(f"{node_id}.{field}")
                count += 1
    return count


def patch_workflow(workflow: dict[str, Any], image_name: str, params: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    patched = copy.deepcopy(workflow)
    changes: list[str] = []

    image_patched = patch_configured_node(
        patched,
        "COMFY_IMAGE_NODE",
        "COMFY_IMAGE_FIELD",
        "image",
        image_name,
        changes,
    )
    if not image_patched:
        for node_id, node in patched.items():
            if not isinstance(node, dict):
                continue
            inputs = node.get("inputs") or {}
            title = node_title(node)
            if "image" in inputs and ("loadimage" in title.replace(" ", "") or "load image" in title):
                inputs["image"] = image_name
                changes.append(f"{node_id}.image")
                image_patched = True
                break

    if not image_patched:
        raise AppError(
            "No pude encontrar un nodo de imagen. Define COMFY_IMAGE_NODE con el id del nodo Load Image.",
            422,
        )

    if params.get("prompt"):
        if not patch_configured_node(
            patched,
            "COMFY_PROMPT_NODE",
            "COMFY_PROMPT_FIELD",
            "text",
            params["prompt"],
            changes,
        ):
            if not patch_first_matching_text(patched, params["prompt"], False, changes):
                raise AppError(
                    "No pude encontrar el nodo del prompt. Define COMFY_PROMPT_NODE.",
                    422,
                )

    if params.get("negativePrompt"):
        if not patch_configured_node(
            patched,
            "COMFY_NEGATIVE_NODE",
            "COMFY_NEGATIVE_FIELD",
            "text",
            params["negativePrompt"],
            changes,
        ):
            patch_first_matching_text(patched, params["negativePrompt"], True, changes)

    if params.get("seed") is not None:
        if not patch_configured_node(
            patched, "COMFY_SEED_NODE", "COMFY_SEED_FIELD", "seed", params["seed"], changes
        ):
            patch_all_numeric(patched, ("seed", "noise_seed"), params["seed"], changes)

    numeric_map = (
        ("steps", ("steps",)),
        ("cfg", ("cfg", "guidance")),
        ("width", ("width",)),
        ("height", ("height",)),
        ("strength", ("denoise", "strength")),
    )
    for param_name, fields in numeric_map:
        value = params.get(param_name)
        if value is not None:
            patch_all_numeric(patched, fields, value, changes)

    return patched, changes


def upload_image_to_comfyui(upload: UploadFile) -> str:
    response = post_multipart_to_comfyui(
        "/upload/image",
        {"type": "input", "overwrite": "true"},
        {"image": upload},
    )
    if isinstance(response, dict):
        name = response.get("name") or response.get("filename")
        if name:
            return str(name)
    return upload.filename


def queue_prompt(workflow: dict[str, Any]) -> str:
    payload = {"prompt": workflow, "client_id": str(uuid.uuid4())}
    response = http_json("POST", "/prompt", payload, timeout=60)
    prompt_id = response.get("prompt_id") if isinstance(response, dict) else None
    if not prompt_id:
        raise AppError(f"ComfyUI no devolvió prompt_id: {response}", 502)
    return str(prompt_id)


def wait_for_history(prompt_id: str) -> dict[str, Any]:
    deadline = time.time() + JOB_TIMEOUT_SECONDS
    last_status = "queued"

    while time.time() < deadline:
        history = http_json("GET", f"/history/{parse.quote(prompt_id)}", timeout=30)
        item = history.get(prompt_id) if isinstance(history, dict) else None
        if item:
            status = item.get("status") or {}
            last_status = status.get("status_str") or last_status
            if item.get("outputs"):
                return item
            if status.get("completed") is False and status.get("messages"):
                last_status = str(status.get("messages")[-1])
        time.sleep(POLL_INTERVAL_SECONDS)

    raise AppError(f"ComfyUI no terminó el job antes del timeout. Último estado: {last_status}", 504)


def find_output_images(history_item: dict[str, Any]) -> list[dict[str, str]]:
    images: list[dict[str, str]] = []
    outputs = history_item.get("outputs") or {}
    for output in outputs.values():
        for image in output.get("images") or []:
            filename = image.get("filename")
            if not filename:
                continue
            images.append(
                {
                    "filename": str(filename),
                    "subfolder": str(image.get("subfolder") or ""),
                    "type": str(image.get("type") or "output"),
                }
            )
    return images


def fetch_comfyui_image(image: dict[str, str]) -> tuple[bytes, str]:
    query = parse.urlencode(image)
    url = f"{COMFYUI_BASE_URL}/view?{query}"
    try:
        with request.urlopen(url, timeout=120) as response:
            content_type = response.headers.get("Content-Type") or "image/png"
            return response.read(), content_type
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise AppError(f"No pude descargar la salida de ComfyUI ({exc.code}): {detail}", 502) from exc
    except error.URLError as exc:
        raise AppError(f"No pude descargar la salida de ComfyUI: {exc.reason}", 502) from exc


def write_mock_output(job_id: str, prompt: str) -> tuple[str, str]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{job_id}.svg"
    path = OUTPUT_DIR / filename
    prompt_text = (
        prompt[:180]
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    path.write_text(
        f"""<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="832" viewBox="0 0 1280 832">
  <rect width="1280" height="832" fill="#111827"/>
  <rect x="64" y="64" width="1152" height="704" rx="28" fill="#f8fafc"/>
  <text x="110" y="150" font-family="Arial, sans-serif" font-size="44" font-weight="700" fill="#111827">Mock ComfyUI Output</text>
  <text x="110" y="230" font-family="Arial, sans-serif" font-size="28" fill="#334155">El backend y el frontend funcionan.</text>
  <foreignObject x="110" y="300" width="980" height="260">
    <div xmlns="http://www.w3.org/1999/xhtml" style="font: 30px Arial; color: #111827; line-height: 1.35;">{prompt_text}</div>
  </foreignObject>
</svg>
""",
        encoding="utf-8",
    )
    return filename, "image/svg+xml"


def set_job(job_id: str, **fields: Any) -> None:
    with jobs_lock:
        job = jobs.setdefault(job_id, {})
        job.update(fields)
        job["updatedAt"] = now_ms()


def get_job(job_id: str) -> dict[str, Any] | None:
    with jobs_lock:
        job = jobs.get(job_id)
        return copy.deepcopy(job) if job else None


def run_generation_job(job_id: str, upload: UploadFile, params: dict[str, Any]) -> None:
    try:
        set_job(job_id, status="running", stage="uploading", progress=0.15)

        if MOCK_COMFYUI:
            time.sleep(0.6)
            filename, content_type = write_mock_output(job_id, params.get("prompt", ""))
            set_job(
                job_id,
                status="completed",
                stage="completed",
                progress=1,
                outputUrl=f"/generated/{filename}",
                outputContentType=content_type,
                prompt=params.get("prompt"),
            )
            return

        comfy_image_name = upload_image_to_comfyui(upload)
        set_job(job_id, stage="preparing_workflow", progress=0.3, comfyInput=comfy_image_name)

        workflow = load_workflow()
        patched_workflow, patched_fields = patch_workflow(workflow, comfy_image_name, params)
        set_job(job_id, stage="queued_in_comfyui", progress=0.45, patchedFields=patched_fields)

        prompt_id = queue_prompt(patched_workflow)
        set_job(job_id, stage="generating", progress=0.6, comfyPromptId=prompt_id)

        history_item = wait_for_history(prompt_id)
        output_images = find_output_images(history_item)
        if not output_images:
            raise AppError("ComfyUI terminó, pero no encontré imágenes de salida", 502)

        image_bytes, content_type = fetch_comfyui_image(output_images[0])
        extension = mimetypes.guess_extension(content_type.split(";")[0]) or Path(output_images[0]["filename"]).suffix or ".png"
        extension = ".jpg" if extension == ".jpe" else extension

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        output_filename = f"{job_id}{extension}"
        (OUTPUT_DIR / output_filename).write_bytes(image_bytes)

        set_job(
            job_id,
            status="completed",
            stage="completed",
            progress=1,
            outputUrl=f"/generated/{output_filename}",
            outputContentType=content_type,
            comfyOutput=output_images[0],
            prompt=params.get("prompt"),
        )
    except AppError as exc:
        set_job(job_id, status="failed", stage="failed", progress=1, error=exc.message)
    except Exception as exc:  # noqa: BLE001 - surface unexpected job errors to the UI.
        set_job(job_id, status="failed", stage="failed", progress=1, error=str(exc))


def parse_optional_int(value: str | None) -> int | None:
    if value is None or value.strip() == "":
        return None
    return int(value)


def parse_optional_float(value: str | None) -> float | None:
    if value is None or value.strip() == "":
        return None
    return float(value)


def normalize_job_params(fields: dict[str, str]) -> dict[str, Any]:
    prompt = (fields.get("prompt") or "").strip()
    if not prompt:
        raise AppError("El prompt es obligatorio")

    seed = parse_optional_int(fields.get("seed"))
    if seed is None:
        seed = random.randint(1, 2**31 - 1)

    return {
        "prompt": prompt,
        "negativePrompt": (fields.get("negativePrompt") or "").strip(),
        "seed": seed,
        "steps": parse_optional_int(fields.get("steps")),
        "cfg": parse_optional_float(fields.get("cfg")),
        "width": parse_optional_int(fields.get("width")),
        "height": parse_optional_int(fields.get("height")),
        "strength": parse_optional_float(fields.get("strength")),
    }


class SparkImageHandler(BaseHTTPRequestHandler):
    server_version = "SparkImageStudio/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}")

    def send_cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def send_json(self, data: Any, status: int = 200) -> None:
        body = json_dumps(data)
        self.send_response(status)
        self.send_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, message: str, status: int = 400) -> None:
        self.send_json({"error": message}, status)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_cors()
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        try:
            parsed = parse.urlparse(self.path)
            path = parsed.path

            if path == "/api/health":
                self.handle_health()
                return
            if path.startswith("/api/jobs/"):
                self.handle_get_job(path.rsplit("/", 1)[-1])
                return
            if path.startswith("/generated/"):
                self.serve_generated(path.removeprefix("/generated/"))
                return

            self.serve_frontend(path)
        except AppError as exc:
            self.send_error_json(exc.message, exc.status)
        except Exception as exc:  # noqa: BLE001
            self.send_error_json(str(exc), 500)

    def do_POST(self) -> None:  # noqa: N802
        try:
            parsed = parse.urlparse(self.path)
            if parsed.path == "/api/jobs":
                self.handle_create_job()
                return
            self.send_error_json("Ruta no encontrada", 404)
        except AppError as exc:
            self.send_error_json(exc.message, exc.status)
        except Exception as exc:  # noqa: BLE001
            self.send_error_json(str(exc), 500)

    def handle_health(self) -> None:
        comfy = {"baseUrl": COMFYUI_BASE_URL, "reachable": False}
        if MOCK_COMFYUI:
            comfy.update({"reachable": True, "mock": True})
        else:
            try:
                stats = http_json("GET", "/system_stats", timeout=3)
                comfy.update({"reachable": True, "system": stats})
            except AppError as exc:
                comfy["error"] = exc.message

        workflow_exists = WORKFLOW_PATH.exists()
        self.send_json(
            {
                "ok": MOCK_COMFYUI or (comfy.get("reachable") and workflow_exists),
                "mock": MOCK_COMFYUI,
                "comfyui": comfy,
                "workflow": {
                    "path": str(WORKFLOW_PATH),
                    "exists": workflow_exists,
                },
                "limits": {"maxUploadMb": MAX_UPLOAD_MB, "timeoutSeconds": JOB_TIMEOUT_SECONDS},
            }
        )

    def handle_get_job(self, job_id: str) -> None:
        job = get_job(job_id)
        if not job:
            self.send_error_json("Job no encontrado", 404)
            return
        self.send_json(job)

    def handle_create_job(self) -> None:
        content_length = int(self.headers.get("Content-Length") or "0")
        max_bytes = MAX_UPLOAD_MB * 1024 * 1024
        if content_length <= 0:
            raise AppError("Request vacío")
        if content_length > max_bytes:
            raise AppError(f"La imagen supera el límite de {MAX_UPLOAD_MB} MB", 413)

        body = self.rfile.read(content_length)
        fields, files = parse_multipart_form(self.headers.get("Content-Type") or "", body)
        upload = files.get("image")
        if not upload:
            raise AppError("Falta el campo image")
        if not upload.content_type.startswith("image/"):
            raise AppError("El archivo debe ser una imagen")

        params = normalize_job_params(fields)
        job_id = uuid.uuid4().hex
        with jobs_lock:
            jobs[job_id] = {
                "id": job_id,
                "status": "queued",
                "stage": "queued",
                "progress": 0,
                "createdAt": now_ms(),
                "updatedAt": now_ms(),
                "inputFilename": upload.filename,
                "seed": params.get("seed"),
            }

        thread = threading.Thread(target=run_generation_job, args=(job_id, upload, params), daemon=True)
        thread.start()

        self.send_json(get_job(job_id), 202)

    def serve_generated(self, filename: str) -> None:
        safe_name = safe_filename(filename)
        path = OUTPUT_DIR / safe_name
        if not path.exists() or not path.is_file():
            self.send_error_json("Imagen no encontrada", 404)
            return
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        content = path.read_bytes()
        self.send_response(200)
        self.send_cors()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def serve_frontend(self, path: str) -> None:
        if path in {"", "/"}:
            file_path = FRONTEND_DIR / "index.html"
        else:
            requested = Path(path.lstrip("/"))
            file_path = (FRONTEND_DIR / requested).resolve()
            if not str(file_path).startswith(str(FRONTEND_DIR.resolve())):
                self.send_error_json("Ruta inválida", 400)
                return
            if not file_path.exists():
                file_path = FRONTEND_DIR / "index.html"

        if not file_path.exists():
            self.send_error_json("Frontend no encontrado", 404)
            return

        content = file_path.read_bytes()
        content_type = mimetypes.guess_type(file_path.name)[0] or "text/html"
        self.send_response(200)
        self.send_cors()
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), SparkImageHandler)
    print(f"Spark Image Studio: http://{HOST}:{PORT}")
    print(f"ComfyUI: {COMFYUI_BASE_URL}")
    print(f"Workflow: {WORKFLOW_PATH}")
    if MOCK_COMFYUI:
        print("MOCK_COMFYUI activo: no se llamará a ComfyUI.")
    server.serve_forever()


if __name__ == "__main__":
    main()
