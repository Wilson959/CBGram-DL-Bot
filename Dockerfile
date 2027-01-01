FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
        git \
        git-lfs \
        ca-certificates \
        build-essential \
    && git lfs install --system \
    && rm -rf /var/lib/apt/lists/*

ARG UPSTREAM_REPOSITORY=https://github.com/Wilson959/DL
ARG UPSTREAM_BRANCH=main
ARG UPSTREAM_COMMIT=e82d203

RUN mkdir -p /app/vendor /app/data/source \
    && git clone --branch "${UPSTREAM_BRANCH}" "${UPSTREAM_REPOSITORY}" /app/vendor/DL \
    && cd /app/vendor/DL \
    && if [ -n "${UPSTREAM_COMMIT}" ]; then git checkout "${UPSTREAM_COMMIT}"; fi \
    && git lfs pull \
    && COMMIT_HASH="$(git rev-parse HEAD)" \
    && INSTALLED_UTC="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    && echo "${COMMIT_HASH}" > /app/data/source/commit.txt \
    && printf "repo=%s\nbranch=%s\ncommit=%s\ninstalled_utc=%s\n" \
        "${UPSTREAM_REPOSITORY}" "${UPSTREAM_BRANCH}" "${COMMIT_HASH}" "${INSTALLED_UTC}" \
        > /app/data/source/diagnostics.txt \
    && UPSTREAM_COMMIT_HASH="${COMMIT_HASH}" INSTALLED_UTC_ENV="${INSTALLED_UTC}" python - <<'PY'
import json
import os
from pathlib import Path

src = Path("/app/vendor/DL")
expected_dirs = ["Tools", "assets", "binaries", "example_configs", "fuckdl", "scripts"]
expected_files = [
    ".gitattributes",
    "How.to.use.txt",
    "README.md",
    "pyproject.toml",
    "help.bat",
    "install.bat",
]

bat_scripts = sorted(p.name for p in src.glob("*.bat"))
service_scripts = [
    name for name in bat_scripts if name.startswith("download.") and name.endswith(".bat")
]
services = [
    name[len("download.") : -len(".bat")].lower() for name in service_scripts
]

pyproject = src / "pyproject.toml"
if pyproject.is_file():
    Path("/app/data/source/upstream_pyproject.toml").write_text(
        pyproject.read_text(encoding="utf-8", errors="ignore"), encoding="utf-8"
    )

devices_dir = src / "fuckdl" / "devices"
device_files = (
    sorted(str(p.relative_to(devices_dir)) for p in devices_dir.rglob("*") if p.is_file())
    if devices_dir.is_dir()
    else []
)

missing_dirs = [d for d in expected_dirs if not (src / d).is_dir()]
missing_files = [f for f in expected_files if not (src / f).is_file()]

report = {
    "repository": os.environ.get("UPSTREAM_REPOSITORY", "https://github.com/Wilson959/DL"),
    "commit": os.environ.get("UPSTREAM_COMMIT_HASH", ""),
    "installed_utc": os.environ.get("INSTALLED_UTC_ENV", ""),
    "missing_dirs": missing_dirs,
    "missing_files": missing_files,
    "fuckdl_devices_count": len(device_files),
    "fuckdl_devices_files": device_files,
    "windows_only_artifacts": {
        "bat_script_count": len(bat_scripts),
        "has_binaries_dir": (src / "binaries").is_dir(),
        "has_tools_dir": (src / "Tools").is_dir(),
    },
    "upstream_service_count": len(services),
    "upstream_services": services,
    "linux_compatibility": "incompatible_bat_binaries_requires_python_adapter_check",
}
Path("/app/data/source/report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
PY

COPY requirements.txt /build/requirements.txt
RUN python -m pip install --upgrade pip \
    && pip install --no-cache-dir --force-reinstall --prefix=/install -r /build/requirements.txt \
    && pip install --no-cache-dir --prefix=/install "yt-dlp>=2026.01.01"


FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/app/data \
    SOURCE_DIR=/app/vendor/DL \
    UPSTREAM_COMMIT=e82d203 \
    CBGRAM_RUST_CORE=1 \
    CBGRAM_UVLOOP=0 \
    CBCRYPTO_DEBUG=0 \
    RENDER_REGION=singapore

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        aria2 \
        git \
        git-lfs \
        ca-certificates \
    && git lfs install --system \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local
COPY --from=builder /app/vendor/DL /app/vendor/DL
COPY --from=builder /app/data/source /app/data/source

RUN mkdir -p \
        /app/data/sessions \
        /app/data/database \
        /app/data/cookies/crunchyroll \
        /app/data/cookies/primevideo \
        /app/data/cookies/primevideo/zip_extracted \
        /app/data/downloads \
        /app/data/uploads \
        /app/data/thumbnails \
        /app/data/temp \
        /app/data/logs \
        /app/data/backups \
    && chmod 700 \
        /app/data/cookies \
        /app/data/cookies/crunchyroll \
        /app/data/cookies/primevideo \
        /app/data/sessions

COPY bot.py /app/bot.py
RUN python -m py_compile /app/bot.py \
    && python -c "import requests, cbgram, yt_dlp; print('deps_ok:', requests.__version__, yt_dlp.version.__version__)" \
    && which ffmpeg aria2c yt-dlp

CMD ["python", "/app/bot.py"]
