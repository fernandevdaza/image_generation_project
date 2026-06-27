const form = document.querySelector("#generationForm");
const imageInput = document.querySelector("#imageInput");
const inputPreview = document.querySelector("#inputPreview");
const outputPreview = document.querySelector("#outputPreview");
const outputPlaceholder = document.querySelector("#outputPlaceholder");
const generateButton = document.querySelector("#generateButton");
const progressFill = document.querySelector("#progressFill");
const statusText = document.querySelector("#statusText");
const healthStatus = document.querySelector("#healthStatus");
const downloadLink = document.querySelector("#downloadLink");
const dropzone = document.querySelector("#dropzone");
const presetButtons = document.querySelector("#presetButtons");
const promptInput = document.querySelector("#promptInput");

const presets = {
  cinematic:
    "Change the scene into a cinematic futuristic spacecraft control room. Keep the face, identity, pose, and expression recognizable. Photorealistic, natural skin texture, soft dramatic lighting, realistic shadows, high detail.",
  product:
    "Turn this into a clean product-style studio portrait with a neutral premium background. Keep the person recognizable and preserve facial features. Realistic lighting, sharp details, polished commercial photography.",
  editorial:
    "Transform this into a high-end editorial magazine portrait. Keep the subject recognizable. Add refined wardrobe styling, elegant background, natural skin texture, realistic lens depth, soft directional light.",
};

let pollTimer = null;

function setProgress(value) {
  const bounded = Math.max(0, Math.min(1, Number(value) || 0));
  progressFill.style.width = `${Math.round(bounded * 100)}%`;
}

function setStatus(text, progress) {
  statusText.textContent = text;
  if (typeof progress === "number") {
    setProgress(progress);
  }
}

function setGenerating(isGenerating) {
  generateButton.disabled = isGenerating;
  generateButton.querySelector("span").textContent = isGenerating ? "Generating..." : "Generate";
}

function showOutput(url) {
  outputPreview.src = `${url}?t=${Date.now()}`;
  outputPreview.classList.add("visible");
  outputPlaceholder.classList.add("hidden");
  downloadLink.href = url;
  downloadLink.classList.remove("disabled");
}

function resetOutput() {
  outputPreview.removeAttribute("src");
  outputPreview.classList.remove("visible");
  outputPlaceholder.classList.remove("hidden");
  downloadLink.href = "#";
  downloadLink.classList.add("disabled");
}

function previewInputFile(file) {
  if (!file) return;
  const url = URL.createObjectURL(file);
  inputPreview.src = url;
  inputPreview.classList.add("visible");
}

async function getJson(url, options = {}) {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.error || `Request failed with ${response.status}`);
  }
  return data;
}

async function refreshHealth() {
  try {
    const health = await getJson("/api/health");
    healthStatus.classList.toggle("ok", Boolean(health.ok));
    healthStatus.classList.toggle("error", !health.ok);

    if (health.mock) {
      healthStatus.querySelector("span:last-child").textContent = "Mock mode";
    } else if (!health.comfyui?.reachable) {
      healthStatus.querySelector("span:last-child").textContent = "ComfyUI offline";
    } else if (!health.workflow?.exists) {
      healthStatus.querySelector("span:last-child").textContent = "Workflow missing";
    } else {
      healthStatus.querySelector("span:last-child").textContent = "Ready";
    }
  } catch (error) {
    healthStatus.classList.add("error");
    healthStatus.querySelector("span:last-child").textContent = "Backend offline";
  }
}

async function pollJob(jobId) {
  const job = await getJson(`/api/jobs/${jobId}`);
  const label = job.stage ? job.stage.replaceAll("_", " ") : job.status;
  setStatus(label, job.progress);

  if (job.status === "completed") {
    clearInterval(pollTimer);
    pollTimer = null;
    setGenerating(false);
    setStatus(`Completed. Seed: ${job.seed || "n/a"}`, 1);
    showOutput(job.outputUrl);
    return;
  }

  if (job.status === "failed") {
    clearInterval(pollTimer);
    pollTimer = null;
    setGenerating(false);
    setStatus(job.error || "Generation failed", 1);
  }
}

imageInput.addEventListener("change", () => {
  previewInputFile(imageInput.files?.[0]);
  resetOutput();
});

dropzone.addEventListener("dragover", (event) => {
  event.preventDefault();
  dropzone.classList.add("dragover");
});

dropzone.addEventListener("dragleave", () => {
  dropzone.classList.remove("dragover");
});

dropzone.addEventListener("drop", (event) => {
  event.preventDefault();
  dropzone.classList.remove("dragover");
  const file = event.dataTransfer?.files?.[0];
  if (!file) return;
  const transfer = new DataTransfer();
  transfer.items.add(file);
  imageInput.files = transfer.files;
  previewInputFile(file);
  resetOutput();
});

presetButtons.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-preset]");
  if (!button) return;
  presetButtons.querySelectorAll("button").forEach((item) => item.classList.remove("active"));
  button.classList.add("active");
  promptInput.value = presets[button.dataset.preset] || "";
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }

  resetOutput();
  setGenerating(true);
  setStatus("Uploading image", 0.08);

  try {
    const body = new FormData(form);
    const job = await getJson("/api/jobs", {
      method: "POST",
      body,
    });

    setStatus("Queued", 0.12);
    pollTimer = setInterval(() => {
      pollJob(job.id).catch((error) => {
        clearInterval(pollTimer);
        pollTimer = null;
        setGenerating(false);
        setStatus(error.message, 1);
      });
    }, 1300);
    await pollJob(job.id);
  } catch (error) {
    setGenerating(false);
    setStatus(error.message, 1);
  }
});

promptInput.value = presets.cinematic;
refreshHealth();
setInterval(refreshHealth, 10000);
