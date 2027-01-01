from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    import requests
except Exception:  # pragma: no cover
    requests = None  # type: ignore

LOGGER = logging.getLogger("cbgram_dl_bot")

NETSCAPE_HEADER_PREFIX = "# Netscape HTTP Cookie File"
COOKIE_PROVIDERS = ("default", "crunchyroll", "primevideo")

PRIME_HEADERS = {
    "Host": "www.primevideo.com",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,image/apng,*/*;q=0.8,"
        "application/signed-exchange;v=b3;q=0.7"
    ),
    "Accept-Encoding": "gzip, deflate",
    "Accept-Language": "en-GB,en-US;q=0.9,en;q=0.8",
    "Upgrade-Insecure-Requests": "1",
}

BOT_COMMANDS: list[tuple[str, str]] = [
    ("start", "Open welcome message & main menu"),
    ("menu", "Display main inline menu"),
    ("cookies", "Admin: open Cookie Manager"),
    ("prime_check", "Admin: check Prime cookies -> default.txt"),
    ("source", "Admin: view upstream source report"),
    ("source_status", "Admin: check /app/vendor/DL status"),
    ("status", "Server & Singapore network monitor"),
    ("help", "Show usage & command list"),
]

UPSTREAM_SERVICES_E82D203: tuple[str, ...] = (
    "adn",
    "amazon",
    "amazondefaultlang",
    "appletvplus",
    "arte",
    "bbciplayer",
    "britbox",
    "ctv",
    "canal+",
    "clarovideo",
    "crave",
    "crunchyroll",
    "dscpus",
    "discoveryplus",
    "disneyplus",
    "fandango",
    "fawesome",
    "fujitv",
    "hbomax",
    "hidive",
    "hulu",
    "hulujp",
    "itv",
    "kocowa",
    "m6",
    "mgm+",
    "my5",
    "meliplay",
    "molotov",
    "moviesanywhere",
    "mubi",
    "nfb",
    "paramountplus",
    "paramountplus4k",
    "peacock",
    "plex",
    "plutotv",
    "rakutentv",
    "skyshowtime",
    "stan",
    "tfo",
    "tubi",
    "tv5unis",
    "tenk",
    "toutv",
    "uplay",
    "universcine",
    "universalplus",
    "viki",
    "vix",
    "wowtv",
    "youtube",
    "iq",
    "itunes",
)


@dataclass(frozen=True)
class BotConfig:
    bot_token: str
    api_id: int
    api_hash: str
    session_string: str
    session_name: str
    admin_ids: frozenset[int]
    bot_name: str
    upstream_repo: str
    upstream_branch: str
    upstream_commit: str
    data_dir: Path
    source_dir: Path
    cookie_dir: Path
    download_dir: Path
    temp_dir: Path
    session_dir: Path
    database_path: Path
    log_dir: Path
    max_file_size_mb: int
    min_free_disk_mb: int
    max_concurrent_downloads: int
    max_concurrent_uploads: int
    download_timeout: int
    upload_timeout: int
    progress_edit_interval_sec: float
    keep_files: bool
    auto_cleanup: bool
    default_container: str
    prefer_stream_copy: bool
    cbgram_rust_core: int
    cbgram_uvloop: int
    cbcrypto_debug: int
    render_region: str
    log_level: str
    prime_check_url: str
    prime_check_timeout_sec: float
    prime_check_threads: int

    @classmethod
    def from_env(cls) -> "BotConfig":
        raw_admins = os.getenv("ADMIN_IDS", "")
        admin_ids = frozenset(
            int(token.strip())
            for token in raw_admins.split(",")
            if token.strip().isdigit()
        )
        data_dir = Path(os.getenv("DATA_DIR", "/app/data"))
        bot_name = os.getenv("BOT_NAME", "CBGram_DL_Bot").strip()
        return cls(
            bot_token=os.getenv("BOT_TOKEN", "").strip(),
            api_id=int(os.getenv("API_ID", "0") or "0"),
            api_hash=os.getenv("API_HASH", "").strip(),
            session_string=os.getenv("TELEGRAM_SESSION_STRING", "").strip(),
            session_name=os.getenv("TELEGRAM_SESSION_NAME", bot_name).strip(),
            admin_ids=admin_ids,
            bot_name=bot_name,
            upstream_repo=os.getenv(
                "UPSTREAM_REPOSITORY", "https://github.com/Wilson959/DL"
            ).strip(),
            upstream_branch=os.getenv("UPSTREAM_BRANCH", "main").strip(),
            upstream_commit=os.getenv("UPSTREAM_COMMIT", "e82d203").strip(),
            data_dir=data_dir,
            source_dir=Path(os.getenv("SOURCE_DIR", "/app/vendor/DL")),
            cookie_dir=Path(os.getenv("COOKIE_DIR", str(data_dir / "cookies"))),
            download_dir=Path(os.getenv("DOWNLOAD_DIR", str(data_dir / "downloads"))),
            temp_dir=Path(os.getenv("TEMP_DIR", str(data_dir / "temp"))),
            session_dir=Path(os.getenv("SESSION_DIR", str(data_dir / "sessions"))),
            database_path=Path(
                os.getenv("DATABASE_PATH", str(data_dir / "database/bot.db"))
            ),
            log_dir=Path(os.getenv("LOG_DIR", str(data_dir / "logs"))),
            max_file_size_mb=int(os.getenv("MAX_FILE_SIZE_MB", "4096")),
            min_free_disk_mb=int(os.getenv("MIN_FREE_DISK_MB", "4096")),
            max_concurrent_downloads=int(
                os.getenv("MAX_CONCURRENT_DOWNLOADS", "1")
            ),
            max_concurrent_uploads=int(os.getenv("MAX_CONCURRENT_UPLOADS", "1")),
            download_timeout=int(os.getenv("DOWNLOAD_TIMEOUT", "1800")),
            upload_timeout=int(os.getenv("UPLOAD_TIMEOUT", "3600")),
            progress_edit_interval_sec=float(
                os.getenv("PROGRESS_EDIT_INTERVAL_SEC", "3.0")
            ),
            keep_files=os.getenv("KEEP_FILES", "false").lower() == "true",
            auto_cleanup=os.getenv("AUTO_CLEANUP", "true").lower() == "true",
            default_container=os.getenv("DEFAULT_CONTAINER", "mkv").lower().strip(),
            prefer_stream_copy=os.getenv("PREFER_STREAM_COPY", "true").lower() == "true",
            cbgram_rust_core=int(os.getenv("CBGRAM_RUST_CORE", "1")),
            cbgram_uvloop=int(os.getenv("CBGRAM_UVLOOP", "0")),
            cbcrypto_debug=int(os.getenv("CBCRYPTO_DEBUG", "0")),
            render_region=os.getenv("RENDER_REGION", "singapore").strip(),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper().strip(),
            prime_check_url=os.getenv(
                "PRIME_CHECK_URL", "https://www.primevideo.com/region/eu/storefront"
            ).strip(),
            prime_check_timeout_sec=float(
                os.getenv("PRIME_CHECK_TIMEOUT_SEC", "10.0")
            ),
            prime_check_threads=max(1, int(os.getenv("PRIME_CHECK_THREADS", "10"))),
        )


def ensure_directories(cfg: BotConfig) -> None:
    subdirs = [
        cfg.session_dir,
        cfg.database_path.parent,
        cfg.cookie_dir / "crunchyroll",
        cfg.cookie_dir / "primevideo",
        cfg.download_dir,
        cfg.data_dir / "uploads",
        cfg.data_dir / "thumbnails",
        cfg.temp_dir,
        cfg.log_dir,
        cfg.data_dir / "source",
        cfg.data_dir / "backups",
    ]
    for path in subdirs:
        path.mkdir(parents=True, exist_ok=True)
    for secure_dir in (
        cfg.cookie_dir,
        cfg.cookie_dir / "crunchyroll",
        cfg.cookie_dir / "primevideo",
        cfg.session_dir,
    ):
        try:
            os.chmod(secure_dir, 0o700)
        except OSError:
            pass


def init_sqlite(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            url TEXT NOT NULL,
            provider TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cookie_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT NOT NULL,
            action TEXT NOT NULL,
            actor_id INTEGER NOT NULL,
            sha256_prefix TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        """
    )
    conn.commit()
    return conn


def cookie_target_path(cfg: BotConfig, provider: str = "default") -> Path:
    if provider == "default":
        return cfg.cookie_dir / "netscape.txt"
    if provider in ("crunchyroll", "primevideo"):
        return cfg.cookie_dir / provider / "netscape.txt"
    raise ValueError(f"Unsupported cookie provider: {provider}")


def prime_default_hits_path(cfg: BotConfig) -> Path:
    return cfg.cookie_dir / "primevideo" / "default.txt"


def validate_netscape_cookies(path: Path) -> tuple[bool, str]:
    if not path.is_file():
        return False, "Cookie file does not exist."
    raw = path.read_bytes()
    if b"\x00" in raw:
        return False, "Binary/null bytes are not allowed in Netscape cookie files."
    text = raw.decode("utf-8", errors="strict")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return False, "Cookie file is empty."
    if not any(ln.startswith(NETSCAPE_HEADER_PREFIX) for ln in lines[:3]):
        return False, "Missing Netscape HTTP Cookie File header."
    entry_count = 0
    for ln in lines:
        if ln.startswith("#"):
            continue
        fields = ln.split("\t")
        if len(fields) != 7:
            return False, "Invalid Netscape cookie row (expected 7 tab-separated fields)."
        entry_count += 1
    if entry_count == 0:
        return False, "No cookie entries found."
    return True, f"Valid ({entry_count} entries)."


def _record_cookie_audit(
    cfg: BotConfig, provider: str, action: str, actor_id: int, digest: str
) -> None:
    conn = init_sqlite(cfg.database_path)
    try:
        conn.execute(
            """
            INSERT INTO cookie_audit (provider, action, actor_id, sha256_prefix, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (provider, action, actor_id, digest, time.time()),
        )
        conn.commit()
    finally:
        conn.close()


def install_cookie_atomic(
    cfg: BotConfig,
    staged_file: Path,
    actor_id: int,
    provider: str = "default",
) -> tuple[bool, str]:
    if actor_id not in cfg.admin_ids:
        staged_file.unlink(missing_ok=True)
        return False, "Unauthorized: admin Telegram ID required."
    ok, reason = validate_netscape_cookies(staged_file)
    if not ok:
        staged_file.unlink(missing_ok=True)
        return False, f"Validation failed: {reason}"

    target = cookie_target_path(cfg, provider)
    target.parent.mkdir(parents=True, exist_ok=True)
    backup = cfg.data_dir / "backups" / f"{provider}_netscape_{int(time.time())}.bak"
    tmp_target = target.parent / f".netscape.txt.tmp.{os.getpid()}"

    try:
        shutil.copyfile(staged_file, tmp_target)
        os.chmod(tmp_target, 0o600)
        if target.exists():
            shutil.copy2(target, backup)
            os.chmod(backup, 0o600)
        os.replace(tmp_target, target)
        os.chmod(target, 0o600)

        digest = hashlib.sha256(target.read_bytes()).hexdigest()[:12]
        _record_cookie_audit(cfg, provider, "replace", actor_id, digest)
        return True, f"Installed {provider} cookie ({reason}; sha256={digest})."
    except Exception as exc:
        tmp_target.unlink(missing_ok=True)
        if backup.exists():
            shutil.copy2(backup, target)
            os.chmod(target, 0o600)
        LOGGER.exception("Cookie installation failed for %s", provider)
        return False, f"Installation failed; restored backup if present: {exc}"
    finally:
        staged_file.unlink(missing_ok=True)


def delete_cookie(
    cfg: BotConfig, actor_id: int, provider: str = "default"
) -> tuple[bool, str]:
    if actor_id not in cfg.admin_ids:
        return False, "Unauthorized: admin Telegram ID required."
    target = cookie_target_path(cfg, provider)
    target.unlink(missing_ok=True)
    for leftover in target.parent.glob(".netscape.txt.tmp.*"):
        leftover.unlink(missing_ok=True)
    _record_cookie_audit(cfg, provider, "delete", actor_id, "none")
    return True, f"Deleted {provider} cookie and temporary artifacts."


def cookie_status_summary(cfg: BotConfig) -> dict[str, dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for provider in COOKIE_PROVIDERS:
        path = cookie_target_path(cfg, provider)
        if path.is_file():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
            ok, detail = validate_netscape_cookies(path)
            summary[provider] = {
                "present": True,
                "valid": ok,
                "detail": detail,
                "size_bytes": path.stat().st_size,
                "sha256_prefix": digest,
            }
        else:
            summary[provider] = {
                "present": False,
                "valid": False,
                "detail": "Missing",
                "size_bytes": 0,
                "sha256_prefix": "none",
            }
    default_hits = prime_default_hits_path(cfg)
    summary["prime_default_hits"] = {
        "present": default_hits.is_file(),
        "valid": default_hits.is_file() and default_hits.stat().st_size > 0,
        "detail": "Hits file" if default_hits.is_file() else "Empty/Missing",
        "size_bytes": default_hits.stat().st_size if default_hits.is_file() else 0,
        "sha256_prefix": (
            hashlib.sha256(default_hits.read_bytes()).hexdigest()[:12]
            if default_hits.is_file()
            else "none"
        ),
    }
    return summary


def parse_prime_video_url(url: str) -> dict[str, str | None]:
    parsed = urlparse(url.strip())
    match = re.search(r"/region/([^/]+)/detail/([^/?#]+)", parsed.path)
    return {
        "host": parsed.netloc or None,
        "region": match.group(1) if match else None,
        "title_id": match.group(2) if match else None,
    }


def load_cookies_from_netscape_file(cookie_file: Path) -> dict[str, str]:
    cookies: dict[str, str] = {}
    if not cookie_file.is_file():
        return cookies
    for line in cookie_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = line.rstrip("\r\n").split("\t")
        if len(parts) >= 7:
            cookies[parts[5]] = parts[6].strip('"')
    return cookies


def check_prime_cookie_file(
    cookie_file: Path,
    *,
    storefront_url: str,
    timeout: float,
) -> dict[str, Any]:
    cookies = load_cookies_from_netscape_file(cookie_file)
    if not cookies:
        return {
            "file": str(cookie_file),
            "has_paid_sub": False,
            "badge": "NO❌",
            "error": "No Netscape cookie entries parsed.",
        }
    if requests is None:
        return {
            "file": str(cookie_file),
            "has_paid_sub": False,
            "badge": "NO❌",
            "error": "requests package is not installed.",
        }
    try:
        resp = requests.get(
            storefront_url,
            headers=PRIME_HEADERS,
            cookies=cookies,
            timeout=timeout,
        )
        has_paid = '"watchlistAction":{"ajaxEnabled":' in resp.text
        return {
            "file": str(cookie_file),
            "http_status": resp.status_code,
            "has_paid_sub": has_paid,
            "badge": "YES✅" if has_paid else "NO❌",
            "error": None,
        }
    except Exception as exc:
        return {
            "file": str(cookie_file),
            "has_paid_sub": False,
            "badge": "NO❌",
            "error": str(exc),
        }


def store_prime_hit_to_default(
    cookie_file: Path,
    default_hit_file: Path,
    *,
    badge: str,
    lock: threading.Lock,
) -> None:
    default_hit_file.parent.mkdir(parents=True, exist_ok=True)
    header_needed = not default_hit_file.exists()
    entries: list[str] = []
    for line in cookie_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if len(line.rstrip("\r\n").split("\t")) >= 7:
            entries.append(line.rstrip("\r\n"))

    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    block_lines = [
        f"# HIT [{badge}] source={cookie_file.name} checked_utc={stamp}",
        *entries,
        "",
    ]
    with lock:
        with default_hit_file.open("a", encoding="utf-8") as fh:
            if header_needed:
                fh.write("# Netscape HTTP Cookie File\n")
            fh.write("\n".join(block_lines))
        try:
            os.chmod(default_hit_file, 0o600)
        except OSError:
            pass


def run_prime_folder_check(
    input_dir: Path,
    default_hit_file: Path,
    *,
    max_workers: int = 10,
    storefront_url: str = "https://www.primevideo.com/region/eu/storefront",
    timeout: float = 10.0,
) -> dict[str, Any]:
    txt_files = sorted(
        p
        for p in input_dir.rglob("*.txt")
        if p.is_file() and p.resolve() != default_hit_file.resolve()
    )
    lock = threading.Lock()
    total = valid = invalid = 0
    hits: list[str] = []
    errors: list[str] = []

    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
        futures = {
            pool.submit(
                check_prime_cookie_file,
                path,
                storefront_url=storefront_url,
                timeout=timeout,
            ): path
            for path in txt_files
        }
        for fut in as_completed(futures):
            src_path = futures[fut]
            res = fut.result()
            total += 1
            if res.get("has_paid_sub"):
                valid += 1
                store_prime_hit_to_default(
                    src_path, default_hit_file, badge=res["badge"], lock=lock
                )
                hits.append(src_path.name)
            else:
                invalid += 1
                if res.get("error"):
                    errors.append(f"{src_path.name}: {res['error']}")

    return {
        "total": total,
        "valid": valid,
        "invalid": invalid,
        "hits": hits,
        "errors": errors[:5],
        "default_hit_file": str(default_hit_file),
    }


def detect_provider_from_tree(url: str) -> str:
    lowered = url.lower()
    if "crunchyroll.com" in lowered:
        return "crunchyroll"
    if "primevideo.com" in lowered or "amazon." in lowered:
        return "amazon"
    for service in UPSTREAM_SERVICES_E82D203:
        token = service.rstrip("+")
        if token and f"{token}." in lowered:
            return service
    return "upstream"


def validate_media_url(url: str) -> bool:
    return bool(re.match(r"^https?://[^\s]+$", url.strip()))


def audit_upstream_tree(source_dir: Path) -> dict[str, Any]:
    required_dirs = (
        "Tools",
        "assets",
        "binaries",
        "example_configs",
        "fuckdl",
        "scripts",
    )
    present_dirs = [d for d in required_dirs if (source_dir / d).is_dir()]
    bat_count = len(list(source_dir.glob("*.bat"))) if source_dir.is_dir() else 0
    return {
        "exists": source_dir.is_dir(),
        "present_dirs": present_dirs,
        "missing_dirs": [d for d in required_dirs if d not in present_dirs],
        "bat_scripts_detected": bat_count,
        "linux_native_execution": False,
        "supported_service_catalog_count": len(UPSTREAM_SERVICES_E82D203),
    }


def run_cmd_version(args: list[str]) -> str:
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, timeout=5, check=False
        )
        first_line = (proc.stdout or proc.stderr or "").splitlines()
        return first_line[0] if first_line else "unavailable"
    except Exception:
        return "unavailable"


def read_meminfo_available_mib() -> float | None:
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return None
    for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.startswith("MemAvailable:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return round(int(parts[1]) / 1024.0, 1)
    return None


def get_upstream_commit(source_dir: Path) -> str:
    diag = Path("/app/data/source/commit.txt")
    if diag.is_file():
        return diag.read_text(encoding="utf-8").strip() or "unknown"
    if (source_dir / ".git").exists():
        rev = run_cmd_version(["git", "-C", str(source_dir), "rev-parse", "HEAD"])
        if rev != "unavailable":
            return rev
    return "not-cloned"


def get_source_report(cfg: BotConfig) -> dict[str, Any]:
    report_path = cfg.data_dir / "source" / "report.json"
    if report_path.is_file():
        try:
            return json.loads(report_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    audit = audit_upstream_tree(cfg.source_dir)
    return {
        "repository": cfg.upstream_repo,
        "branch": cfg.upstream_branch,
        "commit": get_upstream_commit(cfg.source_dir),
        **audit,
    }


def collect_diagnostics(cfg: BotConfig) -> dict[str, Any]:
    cbgram_ver = "not-installed"
    cbcrypto_ok = False
    try:
        import cbgram  # type: ignore

        cbgram_ver = getattr(cbgram, "__version__", "installed")
    except Exception:
        pass
    try:
        import cbcrypto  # type: ignore

        cbcrypto_ok = cbcrypto is not None
    except Exception:
        cbcrypto_ok = False

    disk = shutil.disk_usage(cfg.data_dir if cfg.data_dir.exists() else Path("/"))
    return {
        "hosting": "Render.com",
        "service_name": os.getenv("RENDER_SERVICE_NAME", cfg.bot_name),
        "service_type": "Background Worker",
        "region": os.getenv("RENDER_REGION", cfg.render_region),
        "cpu_count": os.cpu_count() or 1,
        "ram_available_mib": read_meminfo_available_mib(),
        "disk_free_gb": round(disk.free / (1024**3), 2),
        "python": sys.version.split()[0],
        "cbgram": cbgram_ver,
        "cbcrypto": cbcrypto_ok,
        "ffmpeg": run_cmd_version([os.getenv("FFMPEG_BIN", "ffmpeg"), "-version"]),
        "ffprobe": run_cmd_version([os.getenv("FFPROBE_BIN", "ffprobe"), "-version"]),
        "upstream_commit": get_upstream_commit(cfg.source_dir),
        "upstream_audit": audit_upstream_tree(cfg.source_dir),
    }


def format_startup_banner(diag: dict[str, Any], tg_reachable: bool) -> str:
    cb_mark = "✓" if diag["cbcrypto"] else "!"
    tg_mark = "✓" if tg_reachable else "!"
    ram_str = (
        f"{diag['ram_available_mib']} MiB available"
        if diag["ram_available_mib"] is not None
        else "unavailable"
    )
    return "\n".join(
        [
            "CBGRAM × CBCRYPTO",
            "RENDER SINGAPORE ENGINE",
            f"[✓] Hosting provider: {diag['hosting']}",
            f"[✓] Service name: {diag['service_name']}",
            f"[✓] Service type: {diag['service_type']}",
            f"[✓] Configured region: {diag['region']}",
            f"[✓] CPU resources: {diag['cpu_count']} vCPU",
            f"[✓] Available RAM: {ram_str}",
            f"[✓] Disk space: {diag['disk_free_gb']} GiB free",
            f"[✓] Python version: {diag['python']}",
            f"[{cb_mark}] CBGram version: {diag['cbgram']}",
            f"[{cb_mark}] CBCrypto availability: {diag['cbcrypto']}",
            f"[✓] FFmpeg version: {diag['ffmpeg']}",
            f"[✓] FFprobe version: {diag['ffprobe']}",
            f"[✓] Upstream source commit: {diag['upstream_commit']}",
            f"[{tg_mark}] Telegram connectivity: {'reachable' if tg_reachable else 'unreachable'}",
        ]
    )


async def measure_tcp_latency_ms(
    host: str, port: int, timeout: float = 4.0
) -> float | None:
    start = time.perf_counter()
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
        writer.close()
        await writer.wait_closed()
        return (time.perf_counter() - start) * 1000.0
    except Exception:
        return None


def _measure_https_head_ms(url: str, timeout: float = 5.0) -> float | None:
    start = time.perf_counter()
    req = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=timeout):
            return (time.perf_counter() - start) * 1000.0
    except Exception:
        return None


async def run_network_monitor() -> tuple[str, bool]:
    tg_host = os.getenv("NET_CHECK_TELEGRAM_HOST", "api.telegram.org")
    gh_host = os.getenv("NET_CHECK_GITHUB_HOST", "github.com")
    dns_host = os.getenv("NET_CHECK_DNS_HOST", "1.1.1.1")
    timeout = float(os.getenv("NET_CHECK_TIMEOUT_SEC", "4.0"))

    tg_tcp, gh_tcp, dns_tcp = await asyncio.gather(
        measure_tcp_latency_ms(tg_host, 443, timeout=timeout),
        measure_tcp_latency_ms(gh_host, 443, timeout=timeout),
        measure_tcp_latency_ms(dns_host, 53, timeout=timeout),
    )
    tg_https = await asyncio.to_thread(
        _measure_https_head_ms, f"https://{tg_host}", timeout + 1.0
    )
    tg_ok = tg_tcp is not None or tg_https is not None
    status = "healthy" if (tg_ok and gh_tcp is not None) else "degraded"

    if tg_tcp is not None and tg_https is not None:
        tg_str = f"{tg_tcp:.1f} ms (HTTPS {tg_https:.1f} ms)"
    elif tg_tcp is not None:
        tg_str = f"{tg_tcp:.1f} ms"
    else:
        tg_str = "unreachable"

    gh_str = f"{gh_tcp:.1f} ms" if gh_tcp is not None else "unreachable"
    dns_str = f"{dns_tcp:.1f} ms" if dns_tcp is not None else "unreachable"

    report = "\n".join(
        [
            "SINGAPORE NETWORK MONITOR",
            "Region: Singapore",
            f"Telegram API latency: {tg_str}",
            f"GitHub latency: {gh_str}",
            f"DNS latency: {dns_str}",
            f"Network status: {status}",
        ]
    )
    return report, tg_ok


def build_welcome_text(cfg: BotConfig) -> str:
    commit = get_upstream_commit(cfg.source_dir)
    return (
        "⚡ <b>CBGRAM × CBCRYPTO — DL SOURCE ENGINE</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🖥️ <b>Region:</b> <code>{cfg.render_region}</code>\n"
        f"📦 <b>Upstream Commit:</b> <code>{commit}</code>\n"
        f"📁 <b>Source Dir:</b> <code>{cfg.source_dir}</code>\n\n"
        "Send a Prime Video / media URL to inspect it, or use the buttons below."
    )


def build_main_menu_markup() -> Any:
    try:
        from cbgram.types import InlineKeyboardButton, InlineKeyboardMarkup  # type: ignore

        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📥 Download Media", callback_data="menu:download")],
                [
                    InlineKeyboardButton("🍿 Crunchyroll", callback_data="menu:crunchyroll"),
                    InlineKeyboardButton("🎬 Prime Video", callback_data="menu:primevideo"),
                ],
                [
                    InlineKeyboardButton("🍪 Cookie Manager", callback_data="menu:cookies"),
                    InlineKeyboardButton("📦 Source Status", callback_data="menu:source"),
                ],
                [
                    InlineKeyboardButton("🖥️ Server Status", callback_data="menu:status"),
                    InlineKeyboardButton("❓ Help", callback_data="menu:help"),
                ],
            ]
        )
    except Exception:
        return None


def build_cookie_menu_markup() -> Any:
    try:
        from cbgram.types import InlineKeyboardButton, InlineKeyboardMarkup  # type: ignore

        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📊 View Cookie Status", callback_data="cookie:status")],
                [InlineKeyboardButton("🎬 Run Prime Check -> default.txt", callback_data="prime:check")],
                [InlineKeyboardButton("🗑️ Delete Default Cookie", callback_data="cookie:del:default")],
                [
                    InlineKeyboardButton("🗑️ Del Crunchyroll", callback_data="cookie:del:crunchyroll"),
                    InlineKeyboardButton("🗑️ Del PrimeVideo", callback_data="cookie:del:primevideo"),
                ],
                [InlineKeyboardButton("⬅️ Back", callback_data="menu:main")],
            ]
        )
    except Exception:
        return None


def format_cookie_status_text(cfg: BotConfig) -> str:
    summary = cookie_status_summary(cfg)
    lines = ["🍪 <b>COOKIE MANAGER</b>", "━━━━━━━━━━━━━━━━━━━━"]
    for provider, info in summary.items():
        mark = "✅" if info["valid"] else ("⚠️" if info["present"] else "❌")
        lines.append(
            f"{mark} <b>{provider}</b>: {info['detail']} "
            f"(<code>{info['size_bytes']} B</code>, sha256=<code>{info['sha256_prefix']}</code>)"
        )
    lines.append("\nAdmins: send a Netscape <code>.txt</code> cookie file to install/replace.")
    return "\n".join(lines)


def _clean_session_string(raw: str) -> str:
    return "".join(raw.split()).strip('"').strip("'")


class CBGramDLWorker:
    def __init__(self, cfg: BotConfig) -> None:
        self.cfg = cfg
        self.stop_event = asyncio.Event()
        self.download_sem = asyncio.Semaphore(cfg.max_concurrent_downloads)
        self.upload_sem = asyncio.Semaphore(cfg.max_concurrent_uploads)
        self.db: sqlite3.Connection | None = None
        self.client: Any = None

    def _build_client(self, *, include_session_string: bool = True) -> Any:
        import cbgram  # type: ignore

        client_cls = getattr(cbgram, "Client", None)
        if client_cls is None:
            raise RuntimeError("cbgram.Client not found in installed cbgram package.")

        session_path = str(self.cfg.session_dir / self.cfg.session_name)
        cleaned_session = _clean_session_string(self.cfg.session_string)
        kwargs: dict[str, Any] = {
            "name": session_path,
            "api_id": self.cfg.api_id,
            "api_hash": self.cfg.api_hash,
            "bot_token": self.cfg.bot_token,
        }
        if include_session_string and cleaned_session:
            kwargs["session_string"] = cleaned_session
        return client_cls(**kwargs)

    def _is_admin(self, user_id: int | None) -> bool:
        return user_id is not None and user_id in self.cfg.admin_ids

    async def _register_bot_commands(self) -> None:
        if self.client is None or not hasattr(self.client, "set_bot_commands"):
            LOGGER.warning(
                "cbgram client does not expose set_bot_commands(); skipping auto-menu."
            )
            return
        try:
            from cbgram.types import BotCommand  # type: ignore

            commands = [BotCommand(cmd, desc) for cmd, desc in BOT_COMMANDS]
            await self.client.set_bot_commands(commands)
            LOGGER.info("Registered %d Telegram bot commands automatically.", len(commands))
        except Exception as exc:
            LOGGER.warning("Could not register bot commands automatically: %s", exc)

    async def _run_prime_check_report(self) -> str:
        cfg = self.cfg
        res = await asyncio.to_thread(
            run_prime_folder_check,
            cfg.cookie_dir / "primevideo",
            prime_default_hits_path(cfg),
            max_workers=cfg.prime_check_threads,
            storefront_url=cfg.prime_check_url,
            timeout=cfg.prime_check_timeout_sec,
        )
        lines = [
            "🎬 <b>PRIME VIDEO COOKIE CHECK</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            f"Total: <code>{res['total']}</code> | Valid: <code>{res['valid']}</code> | Invalid: <code>{res['invalid']}</code>",
            f"Hits saved to: <code>{res['default_hit_file']}</code>",
        ]
        if res["hits"]:
            lines.append("Hits: " + ", ".join(f"<code>{h}</code>" for h in res["hits"][:10]))
        if res["errors"]:
            lines.append("Errors: " + "; ".join(res["errors"]))
        return "\n".join(lines)

    def _register_handlers(self) -> None:
        if self.client is None:
            return
        cfg = self.cfg
        from cbgram import filters  # type: ignore

        @self.client.on_message(filters.command(["start", "menu"]))
        async def _handle_start(_client: Any, message: Any) -> None:
            await message.reply_text(
                build_welcome_text(cfg),
                reply_markup=build_main_menu_markup(),
            )

        @self.client.on_message(filters.command("help"))
        async def _handle_help(_client: Any, message: Any) -> None:
            lines = ["❓ <b>COMMANDS</b>", "━━━━━━━━━━━━━━━━━━━━"]
            for cmd, desc in BOT_COMMANDS:
                lines.append(f"/{cmd} — {desc}")
            await message.reply_text(
                "\n".join(lines), reply_markup=build_main_menu_markup()
            )

        @self.client.on_message(filters.command("status"))
        async def _handle_status(_client: Any, message: Any) -> None:
            net_report, tg_ok = await run_network_monitor()
            diag = collect_diagnostics(cfg)
            text = (
                f"<pre>{format_startup_banner(diag, tg_ok)}</pre>\n\n"
                f"<pre>{net_report}</pre>"
            )
            await message.reply_text(text, reply_markup=build_main_menu_markup())

        @self.client.on_message(filters.command(["source", "source_status"]))
        async def _handle_source(_client: Any, message: Any) -> None:
            uid = (
                message.from_user.id
                if getattr(message, "from_user", None)
                else None
            )
            if not self._is_admin(uid):
                await message.reply_text("⛔ Admin Telegram ID required.")
                return
            report = get_source_report(cfg)
            await message.reply_text(
                f"📦 <b>UPSTREAM SOURCE REPORT</b>\n<pre>{json.dumps(report, indent=2)}</pre>",
                reply_markup=build_main_menu_markup(),
            )

        @self.client.on_message(filters.command("cookies"))
        async def _handle_cookies(_client: Any, message: Any) -> None:
            uid = (
                message.from_user.id
                if getattr(message, "from_user", None)
                else None
            )
            if not self._is_admin(uid):
                await message.reply_text("⛔ Admin Telegram ID required.")
                return
            await message.reply_text(
                format_cookie_status_text(cfg),
                reply_markup=build_cookie_menu_markup(),
            )

        @self.client.on_message(filters.command("prime_check"))
        async def _handle_prime_check(_client: Any, message: Any) -> None:
            uid = (
                message.from_user.id
                if getattr(message, "from_user", None)
                else None
            )
            if not self._is_admin(uid):
                await message.reply_text("⛔ Admin Telegram ID required.")
                return
            wait_msg = await message.reply_text("⏳ Checking Prime Video cookies...")
            report = await self._run_prime_check_report()
            await wait_msg.edit_text(report, reply_markup=build_cookie_menu_markup())

        @self.client.on_message(filters.document)
        async def _handle_cookie_upload(_client: Any, message: Any) -> None:
            uid = (
                message.from_user.id
                if getattr(message, "from_user", None)
                else None
            )
            if not self._is_admin(uid):
                return
            doc = getattr(message, "document", None)
            file_name = (getattr(doc, "file_name", "") or "").lower()
            if not file_name.endswith(".txt"):
                return
            provider = "default"
            if "crunchy" in file_name:
                provider = "crunchyroll"
            elif "prime" in file_name or "amazon" in file_name:
                provider = "primevideo"
            staged = cfg.temp_dir / f"upload_{uid}_{int(time.time())}.txt"
            await message.download(file_name=str(staged))
            ok, msg = install_cookie_atomic(cfg, staged, uid, provider=provider)
            await message.reply_text(
                f"{'✅' if ok else '❌'} {msg}",
                reply_markup=build_cookie_menu_markup(),
            )

        @self.client.on_message(filters.text)
        async def _handle_url_text(_client: Any, message: Any) -> None:
            text = (getattr(message, "text", "") or "").strip()
            if not text or text.startswith("/") or not validate_media_url(text):
                return
            provider = detect_provider_from_tree(text)
            if provider == "amazon":
                parsed = parse_prime_video_url(text)
                hits_path = prime_default_hits_path(cfg)
                await message.reply_text(
                    "🎬 <b>PRIME VIDEO LINK INSPECTED</b>\n"
                    f"Region: <code>{parsed['region'] or 'unknown'}</code>\n"
                    f"Title ID: <code>{parsed['title_id'] or 'unknown'}</code>\n"
                    f"Default hits file: <code>{hits_path}</code> "
                    f"(<code>{hits_path.stat().st_size if hits_path.is_file() else 0} B</code>)\n"
                    "<i>Note: /app/vendor/DL Windows binaries are audited only and not executed on Linux.</i>",
                    reply_markup=build_main_menu_markup(),
                )
                return
            await message.reply_text(
                f"🔎 Detected provider: <code>{provider}</code>\n"
                "<i>Note: /app/vendor/DL Windows binaries are audited only and not executed on Linux.</i>",
                reply_markup=build_main_menu_markup(),
            )

        @self.client.on_callback_query()
        async def _handle_callbacks(_client: Any, callback: Any) -> None:
            data = getattr(callback, "data", "") or ""
            uid = (
                callback.from_user.id
                if getattr(callback, "from_user", None)
                else None
            )
            msg = getattr(callback, "message", None)
            try:
                await callback.answer()
            except Exception:
                pass
            if msg is None:
                return

            if data == "menu:main":
                await msg.edit_text(
                    build_welcome_text(cfg),
                    reply_markup=build_main_menu_markup(),
                )
            elif data == "menu:help":
                lines = ["❓ <b>COMMANDS</b>", "━━━━━━━━━━━━━━━━━━━━"]
                for cmd, desc in BOT_COMMANDS:
                    lines.append(f"/{cmd} — {desc}")
                await msg.edit_text(
                    "\n".join(lines), reply_markup=build_main_menu_markup()
                )
            elif data == "menu:status":
                net_report, tg_ok = await run_network_monitor()
                diag = collect_diagnostics(cfg)
                await msg.edit_text(
                    f"<pre>{format_startup_banner(diag, tg_ok)}</pre>\n\n<pre>{net_report}</pre>",
                    reply_markup=build_main_menu_markup(),
                )
            elif data == "menu:source":
                if not self._is_admin(uid):
                    await msg.edit_text(
                        "⛔ Admin Telegram ID required.",
                        reply_markup=build_main_menu_markup(),
                    )
                    return
                report = get_source_report(cfg)
                await msg.edit_text(
                    f"📦 <b>UPSTREAM SOURCE REPORT</b>\n<pre>{json.dumps(report, indent=2)}</pre>",
                    reply_markup=build_main_menu_markup(),
                )
            elif data in ("menu:cookies", "cookie:status"):
                if not self._is_admin(uid):
                    await msg.edit_text(
                        "⛔ Admin Telegram ID required.",
                        reply_markup=build_main_menu_markup(),
                    )
                    return
                await msg.edit_text(
                    format_cookie_status_text(cfg),
                    reply_markup=build_cookie_menu_markup(),
                )
            elif data == "prime:check":
                if not self._is_admin(uid):
                    await msg.edit_text(
                        "⛔ Admin Telegram ID required.",
                        reply_markup=build_main_menu_markup(),
                    )
                    return
                await msg.edit_text("⏳ Checking Prime Video cookies...")
                report = await self._run_prime_check_report()
                await msg.edit_text(report, reply_markup=build_cookie_menu_markup())
            elif data.startswith("cookie:del:"):
                provider = data.split(":", 2)[2]
                ok, text = delete_cookie(cfg, uid or 0, provider=provider)
                await msg.edit_text(
                    f"{'✅' if ok else '❌'} {text}\n\n{format_cookie_status_text(cfg)}",
                    reply_markup=build_cookie_menu_markup(),
                )
            elif data in ("menu:download", "menu:crunchyroll", "menu:primevideo"):
                await msg.edit_text(
                    "📥 Send a supported media URL (for example a Prime Video detail URL).\n"
                    "<i>Note: Windows-only upstream .bat/binaries in /app/vendor/DL "
                    "are audited and not executed on Linux.</i>",
                    reply_markup=build_main_menu_markup(),
                )
            else:
                await msg.edit_text(
                    build_welcome_text(cfg),
                    reply_markup=build_main_menu_markup(),
                )

    async def _start_client_with_fallback(self) -> None:
        cleaned_session = _clean_session_string(self.cfg.session_string)
        self.client = self._build_client(include_session_string=True)
        self._register_handlers()

        try:
            if hasattr(self.client, "start"):
                await self.client.start()
            elif hasattr(self.client, "connect"):
                await self.client.connect()
            return
        except ValueError as exc:
            if not cleaned_session or "corrupted" not in str(exc).lower():
                raise
            LOGGER.warning(
                "TELEGRAM_SESSION_STRING failed integrity check; falling back to bot_token + disk session."
            )

        await self._stop_client_quietly()
        self.client = self._build_client(include_session_string=False)
        self._register_handlers()
        if hasattr(self.client, "start"):
            await self.client.start()
        elif hasattr(self.client, "connect"):
            await self.client.connect()

    async def start(self) -> None:
        ensure_directories(self.cfg)
        self.db = init_sqlite(self.cfg.database_path)
        net_report, tg_ok = await run_network_monitor()
        diag = collect_diagnostics(self.cfg)
        LOGGER.info("\n%s", format_startup_banner(diag, tg_ok))
        LOGGER.info("\n%s", net_report)
        LOGGER.info("Source report: %s", json.dumps(get_source_report(self.cfg)))

        if not self.cfg.bot_token or not self.cfg.api_id or not self.cfg.api_hash:
            LOGGER.warning(
                "BOT_TOKEN, API_ID, or API_HASH missing; idling in diagnostics mode."
            )
            await self.stop_event.wait()
            return

        await self._start_client_with_fallback()
        await self._register_bot_commands()
        LOGGER.info("CBGram worker started and listening for updates.")
        await self.stop_event.wait()

    async def _stop_client_quietly(self) -> None:
        if self.client is None:
            return
        for method_name in ("stop", "disconnect", "close"):
            method = getattr(self.client, method_name, None)
            if callable(method):
                try:
                    res = method()
                    if asyncio.iscoroutine(res):
                        await res
                except Exception:
                    pass
                break
        self.client = None

    async def shutdown(self) -> None:
        self.stop_event.set()
        await self._stop_client_quietly()
        if self.db is not None:
            self.db.close()
            self.db = None
        LOGGER.info("CBGram worker shut down cleanly.")


async def main() -> None:
    cfg = BotConfig.from_env()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    worker = CBGramDLWorker(cfg)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, worker.stop_event.set)
        except NotImplementedError:
            pass
    try:
        await worker.start()
    finally:
        await worker.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
