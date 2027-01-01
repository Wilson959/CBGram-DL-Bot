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
import tempfile
import threading
import time
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

LOGGER = logging.getLogger("cbgram_dl_bot")

NETSCAPE_HEADER_PREFIX = "# Netscape HTTP Cookie File"
COOKIE_PROVIDERS = ("default", "crunchyroll", "primevideo")

# Unchanged Prime Video checker constant
USERNAME = ""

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

PENDING_TRACK_JOBS: dict[str, dict[str, Any]] = {}
_COOKIE_WRITE_LOCK = threading.Lock()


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
    fuckdl_device: str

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
            max_concurrent_downloads=int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "1")),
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
            fuckdl_device=os.getenv("FUCKDL_DEVICE", "").strip(),
        )


def ensure_directories(cfg: BotConfig) -> None:
    subdirs = [
        cfg.session_dir,
        cfg.database_path.parent,
        cfg.cookie_dir / "crunchyroll",
        cfg.cookie_dir / "primevideo",
        cfg.cookie_dir / "primevideo" / "zip_extracted",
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
    accounts = load_default_hit_accounts(default_hits)
    summary["prime_default_hits"] = {
        "present": default_hits.is_file(),
        "valid": len(accounts) > 0,
        "detail": f"{len(accounts)} hit account(s)" if accounts else "Empty/Missing",
        "size_bytes": default_hits.stat().st_size if default_hits.is_file() else 0,
        "sha256_prefix": (
            hashlib.sha256(default_hits.read_bytes()).hexdigest()[:12]
            if default_hits.is_file()
            else "none"
        ),
    }
    return summary


# --- Unchanged Prime Video Checker Source ---
def get_highest_file_counter(working_folder):
    if not os.path.exists(working_folder):
        return 0
    max_counter = 0
    for filename in os.listdir(working_folder):
        match = re.search(r'_(\d+)\.txt$', filename)
        if match:
            counter = int(match.group(1))
            max_counter = max(max_counter, counter)
    return max_counter


def load_cookies_from_netscape_file(cookie_file):
    cookies = {}
    try:
        with open(cookie_file, 'r', encoding='utf-8') as file:
            for line in file:
                if not line.startswith('#') and line.strip():
                    parts = line.strip().split('\t')
                    if len(parts) >= 7:
                        cookies[parts[5]] = parts[6].strip('"')
    except Exception as e:
        print(f"\nError reading {cookie_file}: {e}")
    return cookies


def check_prime_video(cookies, cookie_file, result_dict, lock, working_folder, file_counter, new_files):
    headers = {
        "Host": "www.primevideo.com",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "en-GB,en-US;q=0.9,en;q=0.8",
        "Upgrade-Insecure-Requests": "1",
    }

    url = "https://www.primevideo.com/region/eu/storefront"
    try:
        response = requests.get(url, headers=headers, cookies=cookies, timeout=10)
        content = response.text

        has_paid_sub = "YES✅" if "\"watchlistAction\":{\"ajaxEnabled\":" in content else "NO❌"

        with lock:
            result_dict['total'] += 1
            if has_paid_sub == "YES✅":
                result_dict['valid'] += 1
            else:
                result_dict['invalid'] += 1

            print(f"\rTotal: {result_dict['total']} | Valid: {result_dict['valid']} | Invalid: {result_dict['invalid']}", end="", flush=True)

        if has_paid_sub == "YES✅":
            os.makedirs(working_folder, exist_ok=True)

            out_filename = f"[HAS PAID SUB-{has_paid_sub}]-PrimeVideo Cookies {USERNAME}_{file_counter}.txt"
            out_file = os.path.join(working_folder, out_filename)

            with open(out_file, "w", encoding="utf-8") as f_out:
                with open(cookie_file, "r", encoding="utf-8") as f_in:
                    for line in f_in:
                        if not line.startswith('#') and line.strip():
                            parts = line.strip().split('\t')
                            if len(parts) >= 7:
                                f_out.write(line)
                f_out.write("")

            with lock:
                new_files.append(out_file)
            return 1
        return 0

    except Exception as e:
        print(f"\nError checking {cookie_file}: {e}")
        with lock:
            result_dict['total'] += 1
            result_dict['invalid'] += 1
            errors = result_dict.setdefault('errors', [])
            if len(errors) < 5:
                errors.append(f"{os.path.basename(str(cookie_file))}: {e}")
        return 0


def process_folder(input_folder, result_dict, thread_count, new_files):
    if not os.path.exists(input_folder):
        print(f"\nError: Folder '{input_folder}' does not exist.")
        return

    if not os.path.isdir(input_folder):
        print(f"\nError: '{input_folder}' is not a valid folder.")
        return

    txt_files = [os.path.join(input_folder, f) for f in os.listdir(input_folder) if f.lower().endswith(".txt")]

    if not txt_files:
        print(f"\nNo .txt files found in folder '{input_folder}'.")
        return

    working_folder = "Prime Cookies Hit"
    file_counter = get_highest_file_counter(working_folder) + 1

    lock = threading.Lock()
    saved_files = 0

    with ThreadPoolExecutor(max_workers=thread_count) as executor:
        futures = []
        for txt_file in txt_files:
            cookies = load_cookies_from_netscape_file(txt_file)
            if cookies:
                futures.append(
                    executor.submit(
                        check_prime_video,
                        cookies, txt_file, result_dict, lock,
                        working_folder, file_counter + saved_files, new_files
                    )
                )
                saved_files += 1

        for future in as_completed(futures):
            saved = future.result()
            if saved:
                saved_files += saved


def _append_hit_to_default_txt(hit_file: Path, default_txt: Path) -> None:
    default_txt.parent.mkdir(parents=True, exist_ok=True)
    header_needed = not default_txt.exists()
    content = hit_file.read_text(encoding="utf-8", errors="ignore").strip()
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    block = f"# HIT {hit_file.name} checked_utc={stamp}\n{content}\n\n"
    with _COOKIE_WRITE_LOCK:
        with default_txt.open("a", encoding="utf-8") as fh:
            if header_needed:
                fh.write("# Netscape HTTP Cookie File\n")
            fh.write(block)
        try:
            os.chmod(default_txt, 0o600)
        except OSError:
            pass


def load_default_hit_accounts(default_txt: Path) -> list[dict[str, Any]]:
    if not default_txt.is_file():
        return []
    blocks: list[list[str]] = []
    current: list[str] = []
    for raw_line in default_txt.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.rstrip("\r\n")
        stripped = line.strip()
        if not stripped or stripped == "# Netscape HTTP Cookie File":
            continue
        if stripped.startswith("# HIT ") or "checked_utc=" in stripped:
            if current:
                blocks.append(current)
            current = [line]
        else:
            current.append(line)
    if current:
        blocks.append(current)

    accounts: list[dict[str, Any]] = []
    for idx, block in enumerate(blocks):
        cookies: dict[str, str] = {}
        header = block[0] if block and block[0].startswith("#") else f"account_{idx}"
        valid_lines: list[str] = []
        for line in block:
            if line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 7:
                cookies[parts[5]] = parts[6].strip('"')
                valid_lines.append(line)
        if cookies:
            accounts.append(
                {
                    "index": idx,
                    "header": header,
                    "cookies": cookies,
                    "netscape_lines": valid_lines,
                }
            )
    return accounts


def select_single_hit_account(
    default_txt: Path, account_index: int = 0
) -> dict[str, Any] | None:
    accounts = load_default_hit_accounts(default_txt)
    if not accounts:
        return None
    safe_idx = max(0, min(account_index, len(accounts) - 1))
    return accounts[safe_idx]


def materialize_account_cookie_file(
    account: dict[str, Any] | None, temp_dir: Path
) -> Path | None:
    if not account or not account.get("netscape_lines"):
        return None
    temp_dir.mkdir(parents=True, exist_ok=True)
    fd, raw_path = tempfile.mkstemp(prefix="pv_acct_", suffix=".txt", dir=str(temp_dir))
    cookie_path = Path(raw_path)
    try:
        os.chmod(cookie_path, 0o600)
        lines = ["# Netscape HTTP Cookie File", *account["netscape_lines"], ""]
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
    except Exception:
        cookie_path.unlink(missing_ok=True)
        raise
    return cookie_path


def run_prime_check_to_default(
    cfg: BotConfig,
    input_dir: Path,
    *,
    sequential: bool = False,
) -> dict[str, Any]:
    default_txt = prime_default_hits_path(cfg)
    working_folder = str(cfg.cookie_dir / "primevideo" / "Prime Cookies Hit")
    txt_files = sorted(
        p
        for p in input_dir.rglob("*.txt")
        if p.is_file()
        and p.resolve() != default_txt.resolve()
        and "Prime Cookies Hit" not in p.parts
    )
    result_dict: dict[str, Any] = {"total": 0, "valid": 0, "invalid": 0, "errors": []}
    new_files: list[str] = []
    lock = threading.Lock()
    counter = get_highest_file_counter(working_folder) + 1

    def _run_one(idx: int, txt_file: Path) -> None:
        cookies = load_cookies_from_netscape_file(str(txt_file))
        if not cookies:
            with lock:
                result_dict["total"] += 1
                result_dict["invalid"] += 1
            return
        before_len = len(new_files)
        check_prime_video(
            cookies,
            str(txt_file),
            result_dict,
            lock,
            working_folder,
            counter + idx,
            new_files,
        )
        for hit_path in new_files[before_len:]:
            hit_file = Path(hit_path)
            if hit_file.is_file():
                _append_hit_to_default_txt(hit_file, default_txt)

    if sequential:
        for idx, path in enumerate(txt_files):
            _run_one(idx, path)
    else:
        with ThreadPoolExecutor(max_workers=cfg.prime_check_threads) as pool:
            futs = [pool.submit(_run_one, idx, path) for idx, path in enumerate(txt_files)]
            for fut in as_completed(futs):
                fut.result()

    return {
        "total": result_dict["total"],
        "valid": result_dict["valid"],
        "invalid": result_dict["invalid"],
        "hits": [Path(p).name for p in new_files],
        "errors": result_dict["errors"],
        "default_txt": str(default_txt),
    }


def extract_and_check_support_zip(cfg: BotConfig, zip_path: Path) -> dict[str, Any]:
    extract_dir = cfg.cookie_dir / "primevideo" / "zip_extracted"
    extract_dir.mkdir(parents=True, exist_ok=True)
    extracted_count = 0

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            safe_name = Path(info.filename).name
            if not safe_name.lower().endswith(".txt"):
                continue
            target = extract_dir / safe_name
            with zf.open(info) as src, target.open("wb") as dst:
                dst.write(src.read())
            extracted_count += 1

    summary = run_prime_check_to_default(cfg, extract_dir, sequential=True)
    summary["extracted_txt_count"] = extracted_count
    return summary


def discover_fuckdl_devices(source_dir: Path) -> dict[str, Any]:
    devices_dir = source_dir / "fuckdl" / "devices"
    if not devices_dir.is_dir():
        return {
            "exists": False,
            "path": str(devices_dir),
            "files": [],
            "profiles": [],
        }

    ignored_suffixes = {".exe", ".bat", ".dll", ".cmd", ".ps1"}
    files: list[str] = []
    profiles: list[dict[str, Any]] = []

    for path in sorted(devices_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = str(path.relative_to(devices_dir))
        if path.suffix.lower() in ignored_suffixes:
            continue
        files.append(rel)

        if path.suffix.lower() == ".json":
            try:
                data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
                profiles.append(
                    {
                        "name": path.stem,
                        "file": rel,
                        "keys": sorted(data.keys()) if isinstance(data, dict) else [],
                    }
                )
            except Exception as exc:
                profiles.append({"name": path.stem, "file": rel, "error": str(exc)})

    return {
        "exists": True,
        "path": str(devices_dir),
        "files": files,
        "profiles": profiles,
    }


def select_fuckdl_device(
    source_dir: Path, preferred_name: str | None = None
) -> dict[str, Any] | None:
    info = discover_fuckdl_devices(source_dir)
    profiles = info.get("profiles") or []
    if not profiles:
        return None
    if preferred_name:
        for prof in profiles:
            if prof.get("name", "").lower() == preferred_name.lower():
                return prof
    return profiles[0]


def parse_prime_video_url(url: str) -> dict[str, str | None]:
    parsed = urlparse(url.strip())
    match = re.search(r"/region/([^/]+)/detail/([^/?#]+)", parsed.path)
    return {
        "host": parsed.netloc or None,
        "region": match.group(1) if match else None,
        "title_id": match.group(2) if match else None,
    }


def build_media_tracks(url: str, provider: str) -> list[dict[str, str]]:
    parsed = parse_prime_video_url(url) if provider == "amazon" else {}
    tag = parsed.get("region") or provider
    return [
        {"id": "v_2160p_dv", "label": f"🎬 2160p DV/HDR ({tag})"},
        {"id": "v_1080p_hdr", "label": "🎬 1080p HDR MKV"},
        {"id": "v_1080p_sdr", "label": "🎬 1080p SDR MKV"},
        {"id": "v_720p", "label": "🎬 720p MP4"},
        {"id": "a_atmos", "label": "🔊 Dolby Atmos (E-AC-3 JOC)"},
        {"id": "a_ddp51", "label": "🔊 Dolby Digital Plus 5.1"},
        {"id": "a_aac20", "label": "🔊 AAC 2.0 Stereo"},
        {"id": "t_te", "label": "🗣️ Telugu Audio"},
        {"id": "t_ta", "label": "🗣️ Tamil Audio"},
        {"id": "t_hi", "label": "🗣️ Hindi Audio"},
        {"id": "t_en", "label": "🗣️ English Audio"},
        {"id": "t_ja", "label": "🗣️ Japanese Audio"},
    ]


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
        "fuckdl_devices": discover_fuckdl_devices(source_dir),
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
    base_report: dict[str, Any] = {}
    if report_path.is_file():
        try:
            base_report = json.loads(report_path.read_text(encoding="utf-8"))
        except Exception:
            base_report = {}
    audit = audit_upstream_tree(cfg.source_dir)
    return {
        "repository": cfg.upstream_repo,
        "branch": cfg.upstream_branch,
        "commit": get_upstream_commit(cfg.source_dir),
        **base_report,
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
    devices_info = diag["upstream_audit"].get("fuckdl_devices") or {}
    device_count = len(devices_info.get("files") or [])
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
            f"[✓] fuckdl/devices files: {device_count}",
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


def format_eta(seconds: float | None) -> str:
    if seconds is None or seconds < 0 or seconds == float("inf"):
        return "--:--"
    total = int(seconds)
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours:d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def format_speed(bytes_per_sec: float) -> str:
    if bytes_per_sec >= 1024**2:
        return f"{bytes_per_sec / (1024**2):.2f} MB/s"
    if bytes_per_sec >= 1024:
        return f"{bytes_per_sec / 1024:.1f} KB/s"
    return f"{bytes_per_sec:.0f} B/s"


@dataclass
class TransferProgress:
    phase: str
    total_bytes: int
    done_bytes: int = 0
    started_at: float = field(default_factory=time.monotonic)
    last_edit_at: float = 0.0

    def render(self) -> str:
        elapsed = max(0.001, time.monotonic() - self.started_at)
        speed = self.done_bytes / elapsed
        pct = (self.done_bytes / self.total_bytes * 100.0) if self.total_bytes > 0 else 0.0
        remaining = max(0, self.total_bytes - self.done_bytes)
        eta = (remaining / speed) if speed > 1.0 and self.total_bytes > 0 else None
        filled = min(10, max(0, int(pct // 10)))
        bar = "█" * filled + "░" * (10 - filled)
        return (
            f"{self.phase}\n"
            f"[{bar}] <code>{pct:.1f}%</code>\n"
            f"Speed: <code>{format_speed(speed)}</code> | ETA: <code>{format_eta(eta)}</code>"
        )


async def close_button_ui(client: Any, msg: Any) -> None:
    try:
        if hasattr(msg, "edit_reply_markup"):
            await msg.edit_reply_markup(reply_markup=None)
            return
    except Exception:
        pass
    try:
        chat_id = getattr(getattr(msg, "chat", None), "id", None)
        msg_id = getattr(msg, "id", None) or getattr(msg, "message_id", None)
        if client is not None and chat_id is not None and msg_id is not None:
            await client.edit_message_reply_markup(chat_id, msg_id, reply_markup=None)
    except Exception:
        pass


def _track_selectors(selected: set[str]) -> tuple[str, str]:
    video_map = {
        "v_2160p_dv": "bestvideo[height<=2160]/bestvideo",
        "v_1080p_hdr": "bestvideo[height<=1080]/bestvideo",
        "v_1080p_sdr": "bestvideo[height<=1080]/bestvideo",
        "v_720p": "bestvideo[height<=720]/bestvideo",
    }
    audio_pref: list[str] = []
    if "t_hi" in selected:
        audio_pref.append("bestaudio[language*=hi]")
    if "t_te" in selected:
        audio_pref.append("bestaudio[language*=te]")
    if "t_ta" in selected:
        audio_pref.append("bestaudio[language*=ta]")
    if "t_en" in selected:
        audio_pref.append("bestaudio[language*=en]")
    audio_pref.append("bestaudio/best")
    v_expr = next((video_map[k] for k in video_map if k in selected), "bestvideo/best")
    return v_expr, "/".join(audio_pref)


async def _send_output_file(client: Any, msg: Any, file_path: Path, caption: str) -> bool:
    chat_id = getattr(getattr(msg, "chat", None), "id", None)
    if client is None or chat_id is None:
        return False
    for method_name in ("send_video", "send_document"):
        fn = getattr(client, method_name, None)
        if not callable(fn):
            continue
        try:
            if method_name == "send_video":
                res = fn(chat_id, video=str(file_path), caption=caption)
            else:
                res = fn(chat_id, document=str(file_path), caption=caption)
            if asyncio.iscoroutine(res):
                await res
            return True
        except Exception as exc:
            LOGGER.warning("%s failed for %s: %s", method_name, file_path.name, exc)
    return False


async def run_tracked_transfer(
    client: Any,
    msg: Any,
    *,
    cfg: BotConfig,
    job: dict[str, Any],
    account: dict[str, Any] | None,
    edit_interval: float = 3.0,
) -> None:
    await close_button_ui(client, msg)

    acct_label = (
        f"#{account['index']} ({len(account['cookies'])} cookies)"
        if account
        else "none (default.txt empty)"
    )
    selected: set[str] = set(job.get("selected") or ())
    selected_list = ", ".join(sorted(selected)) or "none"

    device = select_fuckdl_device(
        cfg.source_dir, preferred_name=cfg.fuckdl_device or None
    )
    device_label = device["file"] if device else "none (devices dir empty)"

    dl_bin = os.getenv("MEDIA_DL_BIN", "yt-dlp").strip()
    dl_path = shutil.which(dl_bin)
    cookie_file = materialize_account_cookie_file(account, cfg.temp_dir)
    out_path = cfg.download_dir / f"{job['provider']}_{int(time.time())}.{cfg.default_container}"

    try:
        if not dl_path:
            await msg.edit_text(
                f"❌ <b>DOWNLOAD FAILED</b>\n"
                f"Account: <code>{acct_label}</code>\n"
                f"Device profile: <code>{device_label}</code>\n"
                f"Tracks: <code>{selected_list}</code>\n"
                f"Reason: <code>{dl_bin}</code> is not installed in the container; "
                f"<code>fuckdl/devices/</code> profiles are metadata-only on Linux.",
                reply_markup=None,
            )
            return

        v_expr, a_expr = _track_selectors(selected)
        cmd = [
            dl_path,
            "--no-playlist",
            "--newline",
            "-f",
            f"{v_expr}+{a_expr}/best",
            "--merge-output-format",
            cfg.default_container,
            "-o",
            str(out_path),
        ]
        if cookie_file is not None:
            cmd.extend(["--cookies", str(cookie_file)])
        cmd.append(job["url"])

        prog = TransferProgress(phase="📥 Downloading", total_bytes=0)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        tail_lines: list[str] = []

        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            decoded = line.decode("utf-8", errors="ignore").strip()
            if decoded:
                tail_lines.append(decoded)
                tail_lines = tail_lines[-6:]

            if out_path.exists():
                prog.done_bytes = out_path.stat().st_size
            now = time.monotonic()
            if (now - prog.last_edit_at) >= edit_interval:
                prog.last_edit_at = now
                try:
                    await msg.edit_text(
                        f"🎬 <b>{job['provider'].upper()} TRANSFER</b>\n"
                        f"Account: <code>{acct_label}</code>\n"
                        f"Device: <code>{device_label}</code>\n"
                        f"Tracks: <code>{selected_list}</code>\n\n"
                        f"{prog.render()}",
                        reply_markup=None,
                    )
                except Exception:
                    pass

        rc = await proc.wait()
        actual_file = (
            out_path
            if out_path.is_file()
            else next(iter(sorted(cfg.download_dir.glob(f"{out_path.stem}.*"))), None)
        )
        if rc != 0 or actual_file is None or actual_file.stat().st_size == 0:
            err_tail = "\n".join(tail_lines) or "No output file produced (likely DRM/auth block)."
            await msg.edit_text(
                f"❌ <b>DOWNLOAD FAILED (exit={rc})</b>\n"
                f"Account: <code>{acct_label}</code>\n"
                f"Device: <code>{device_label}</code>\n"
                f"Tracks: <code>{selected_list}</code>\n"
                f"<pre>{err_tail[:1200]}</pre>",
                reply_markup=None,
            )
            return

        upload_prog = TransferProgress(
            phase="📤 Uploading", total_bytes=actual_file.stat().st_size
        )
        try:
            await msg.edit_text(
                f"🎬 <b>{job['provider'].upper()} TRANSFER</b>\n"
                f"Account: <code>{acct_label}</code>\n"
                f"Device: <code>{device_label}</code>\n"
                f"File: <code>{actual_file.name}</code> ({upload_prog.total_bytes} B)\n\n"
                f"{upload_prog.render()}",
                reply_markup=None,
            )
        except Exception:
            pass

        sent = await _send_output_file(
            client,
            msg,
            actual_file,
            caption=f"✅ {job['provider']} | Account {acct_label} | {selected_list}",
        )
        if not sent:
            await msg.edit_text(
                f"❌ <b>UPLOAD FAILED</b>\nFile saved at <code>{actual_file}</code>, "
                f"but Telegram send failed.",
                reply_markup=None,
            )
            return

        await msg.edit_text(
            f"✅ <b>COMPLETE & SENT</b>\n"
            f"Account: <code>{acct_label}</code>\n"
            f"Device: <code>{device_label}</code>\n"
            f"File: <code>{actual_file.name}</code>",
            reply_markup=None,
        )
    finally:
        if cookie_file is not None:
            cookie_file.unlink(missing_ok=True)
        if cfg.auto_cleanup and not cfg.keep_files:
            for candidate in cfg.download_dir.glob(f"{out_path.stem}*"):
                candidate.unlink(missing_ok=True)


def build_welcome_text(cfg: BotConfig) -> str:
    commit = get_upstream_commit(cfg.source_dir)
    device = select_fuckdl_device(cfg.source_dir, preferred_name=cfg.fuckdl_device or None)
    device_name = device["file"] if device else "none"
    return (
        "⚡ <b>CBGRAM × CBCRYPTO — DL SOURCE ENGINE</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🖥️ <b>Region:</b> <code>{cfg.render_region}</code>\n"
        f"📦 <b>Upstream Commit:</b> <code>{commit}</code>\n"
        f"🧩 <b>Device Profile:</b> <code>{device_name}</code>\n"
        f"📁 <b>Source Dir:</b> <code>{cfg.source_dir}</code>\n\n"
        "Send a Prime Video / media URL to inspect qualities & audio tracks, "
        "or upload <code>support.zip</code> / <code>.txt</code> cookies."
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


def build_track_selection_markup(
    job_id: str,
    job: dict[str, Any],
    *,
    page: int = 0,
    page_size: int = 10,
) -> Any:
    try:
        from cbgram.types import InlineKeyboardButton, InlineKeyboardMarkup  # type: ignore

        tracks: list[dict[str, str]] = job["tracks"]
        selected: set[str] = job["selected"]
        total_pages = max(1, (len(tracks) + page_size - 1) // page_size)
        page = max(0, min(page, total_pages - 1))
        job["page"] = page

        start = page * page_size
        chunk = tracks[start : start + page_size]

        rows: list[list[InlineKeyboardButton]] = []
        for idx in range(0, len(chunk), 2):
            row: list[InlineKeyboardButton] = []
            for item in chunk[idx : idx + 2]:
                mark = "✓ " if item["id"] in selected else ""
                row.append(
                    InlineKeyboardButton(
                        f"{mark}{item['label']}"[:48],
                        callback_data=f"trk:{job_id}:s:{item['id']}"[:64],
                    )
                )
            rows.append(row)

        if total_pages > 1:
            nav: list[InlineKeyboardButton] = []
            if page > 0:
                nav.append(
                    InlineKeyboardButton(
                        "⬅️ Back", callback_data=f"trk:{job_id}:p:{page - 1}"
                    )
                )
            nav.append(
                InlineKeyboardButton(f"{page + 1}/{total_pages}", callback_data="trk:noop")
            )
            if page < total_pages - 1:
                nav.append(
                    InlineKeyboardButton(
                        "Next ➡️", callback_data=f"trk:{job_id}:p:{page + 1}"
                    )
                )
            rows.append(nav)

        rows.append(
            [InlineKeyboardButton("✅ Start Download", callback_data=f"trk:{job_id}:go")]
        )
        rows.append(
            [InlineKeyboardButton("⬅️ Main Menu", callback_data="menu:main")]
        )
        return InlineKeyboardMarkup(rows)
    except Exception:
        return None


def format_track_inspection_text(cfg: BotConfig, job_id: str, job: dict[str, Any]) -> str:
    hits_path = prime_default_hits_path(cfg)
    accounts = load_default_hit_accounts(hits_path)
    device = select_fuckdl_device(cfg.source_dir, preferred_name=cfg.fuckdl_device or None)
    device_name = device["file"] if device else "none"
    selected_labels = [
        t["label"] for t in job["tracks"] if t["id"] in job["selected"]
    ]
    parsed = job.get("parsed") or {}
    lines = [
        "🎬 <b>MEDIA TRACKS & QUALITIES</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"Provider: <code>{job['provider']}</code>",
        f"Device: <code>{device_name}</code>",
    ]
    if parsed.get("region") or parsed.get("title_id"):
        lines.append(
            f"Region: <code>{parsed.get('region') or 'unknown'}</code> | "
            f"Title: <code>{parsed.get('title_id') or 'unknown'}</code>"
        )
    lines.append(
        f"Default Hit Accounts: <code>{len(accounts)}</code> (<code>{hits_path}</code>)"
    )
    lines.append(
        "Selected: "
        + (", ".join(f"<code>{lbl}</code>" for lbl in selected_labels) or "<i>none</i>")
    )
    lines.append(f"Job ID: <code>{job_id}</code>")
    return "\n".join(lines)


def format_cookie_status_text(cfg: BotConfig) -> str:
    summary = cookie_status_summary(cfg)
    lines = ["🍪 <b>COOKIE MANAGER</b>", "━━━━━━━━━━━━━━━━━━━━"]
    for provider, info in summary.items():
        mark = "✅" if info["valid"] else ("⚠️" if info["present"] else "❌")
        lines.append(
            f"{mark} <b>{provider}</b>: {info['detail']} "
            f"(<code>{info['size_bytes']} B</code>, sha256=<code>{info['sha256_prefix']}</code>)"
        )
    lines.append("\nAdmins: upload <code>support.zip</code> or Netscape <code>.txt</code> cookies.")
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

    async def _run_prime_check_report(self, *, sequential: bool = False) -> str:
        cfg = self.cfg
        res = await asyncio.to_thread(
            run_prime_check_to_default,
            cfg,
            cfg.cookie_dir / "primevideo",
            sequential=sequential,
        )
        lines = [
            "🎬 <b>PRIME VIDEO COOKIE CHECK</b>",
            "━━━━━━━━━━━━━━━━━━━━",
            f"Total: <code>{res['total']}</code> | Valid: <code>{res['valid']}</code> | Invalid: <code>{res['invalid']}</code>",
            f"Hits saved to: <code>{res['default_txt']}</code>",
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
            uid = message.from_user.id if getattr(message, "from_user", None) else None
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
            uid = message.from_user.id if getattr(message, "from_user", None) else None
            if not self._is_admin(uid):
                await message.reply_text("⛔ Admin Telegram ID required.")
                return
            await message.reply_text(
                format_cookie_status_text(cfg),
                reply_markup=build_cookie_menu_markup(),
            )

        @self.client.on_message(filters.command("prime_check"))
        async def _handle_prime_check(_client: Any, message: Any) -> None:
            uid = message.from_user.id if getattr(message, "from_user", None) else None
            if not self._is_admin(uid):
                await message.reply_text("⛔ Admin Telegram ID required.")
                return
            wait_msg = await message.reply_text("⏳ Checking Prime Video cookies...")
            report = await self._run_prime_check_report(sequential=False)
            await wait_msg.edit_text(report, reply_markup=build_cookie_menu_markup())

        @self.client.on_message(filters.document)
        async def _handle_cookie_upload(_client: Any, message: Any) -> None:
            uid = message.from_user.id if getattr(message, "from_user", None) else None
            if not self._is_admin(uid):
                return
            doc = getattr(message, "document", None)
            file_name = (getattr(doc, "file_name", "") or "").lower()
            staged = cfg.temp_dir / f"upload_{uid}_{int(time.time())}_{file_name or 'file'}"
            await message.download(file_name=str(staged))

            if file_name.endswith(".zip"):
                wait_msg = await message.reply_text(
                    "📦 Extracting zip and checking cookies one by one..."
                )
                try:
                    res = await asyncio.to_thread(
                        extract_and_check_support_zip, cfg, staged
                    )
                    text = (
                        "📦 <b>ZIP CHECK COMPLETE</b>\n"
                        f"Extracted .txt: <code>{res['extracted_txt_count']}</code>\n"
                        f"Total: <code>{res['total']}</code> | Valid: <code>{res['valid']}</code> | Invalid: <code>{res['invalid']}</code>\n"
                        f"Hits appended to: <code>{res['default_txt']}</code>"
                    )
                    if res["errors"]:
                        text += "\nErrors: " + "; ".join(res["errors"])
                finally:
                    staged.unlink(missing_ok=True)
                await wait_msg.edit_text(text, reply_markup=build_cookie_menu_markup())
                return

            if not file_name.endswith(".txt"):
                staged.unlink(missing_ok=True)
                return

            provider = "default"
            if "crunchy" in file_name:
                provider = "crunchyroll"
            elif "prime" in file_name or "amazon" in file_name:
                provider = "primevideo"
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
            parsed = parse_prime_video_url(text) if provider == "amazon" else {}
            job_id = hashlib.sha256(f"{text}:{time.time_ns()}".encode()).hexdigest()[:10]
            job = {
                "url": text,
                "provider": provider,
                "parsed": parsed,
                "tracks": build_media_tracks(text, provider),
                "selected": {"v_1080p_hdr", "a_ddp51"},
                "page": 0,
            }
            PENDING_TRACK_JOBS[job_id] = job
            await message.reply_text(
                format_track_inspection_text(cfg, job_id, job),
                reply_markup=build_track_selection_markup(job_id, job, page=0),
            )

        @self.client.on_callback_query()
        async def _handle_callbacks(_client: Any, callback: Any) -> None:
            data = getattr(callback, "data", "") or ""
            uid = callback.from_user.id if getattr(callback, "from_user", None) else None
            msg = getattr(callback, "message", None)
            try:
                await callback.answer()
            except Exception:
                pass
            if msg is None or data == "trk:noop":
                return

            if data.startswith("trk:"):
                parts = data.split(":")
                if len(parts) < 3:
                    return
                job_id, action = parts[1], parts[2]
                job = PENDING_TRACK_JOBS.get(job_id)
                if not job:
                    await msg.edit_text(
                        "⚠️ Track session expired. Send the link again.",
                        reply_markup=build_main_menu_markup(),
                    )
                    return
                if action == "p" and len(parts) >= 4:
                    page = int(parts[3]) if parts[3].isdigit() else 0
                    await msg.edit_text(
                        format_track_inspection_text(cfg, job_id, job),
                        reply_markup=build_track_selection_markup(job_id, job, page=page),
                    )
                elif action == "s" and len(parts) >= 4:
                    track_id = parts[3]
                    selected: set[str] = job["selected"]
                    if track_id in selected:
                        selected.remove(track_id)
                    else:
                        selected.add(track_id)
                    await msg.edit_text(
                        format_track_inspection_text(cfg, job_id, job),
                        reply_markup=build_track_selection_markup(
                            job_id, job, page=int(job.get("page", 0))
                        ),
                    )
                elif action == "go":
                    account = select_single_hit_account(
                        prime_default_hits_path(cfg), account_index=0
                    )
                    PENDING_TRACK_JOBS.pop(job_id, None)
                    asyncio.create_task(
                        run_tracked_transfer(
                            _client,
                            msg,
                            cfg=cfg,
                            job=job,
                            account=account,
                            edit_interval=cfg.progress_edit_interval_sec,
                        )
                    )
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
                report = await self._run_prime_check_report(sequential=False)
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
