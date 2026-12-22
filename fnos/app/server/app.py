#!/usr/bin/env python3
"""
Media-DL Dual-Engine Web Service (gallery-dl + yt-dlp) for fnOS (.fpk native app)
Zero external dependencies - Python 3 standard library only.
"""

import json
import mimetypes
import os
import queue
import re
import shlex
import shutil
import signal
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

APP_ROOT = Path(__file__).resolve().parent
STATIC_DIR = APP_ROOT / "static"

DATA_DIR = Path(os.environ.get("MEDIA_DL_DATA_DIR", "/tmp/media-dl-data")).resolve()
DEFAULT_DOWNLOAD_DIR = Path(
    os.environ.get("MEDIA_DL_DEFAULT_DOWNLOAD_DIR", str(DATA_DIR / "downloads"))
).resolve()
SHARE_PATHS_RAW = os.environ.get("MEDIA_DL_SHARE_PATHS", "")
APP_HOME_DIR = DATA_DIR / "home"
APP_CACHE_DIR = DATA_DIR / "cache"
APP_CONFIG_DIR = DATA_DIR / "config"
APP_TMP_DIR = DATA_DIR / "tmp"
VENV_DIR = Path(os.environ.get("MEDIA_DL_VENV_DIR", str(DATA_DIR / "venv"))).resolve()
BASE_PYTHON = os.environ.get("MEDIA_DL_BASE_PYTHON", sys.executable)

HOST = os.environ.get("MEDIA_DL_HOST", "0.0.0.0")
PORT = int(os.environ.get("MEDIA_DL_PORT", "18080"))
SOCKET_PATH = os.environ.get("MEDIA_DL_SOCKET", "").strip()

DB_PATH = DATA_DIR / "tasks.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
WIZARD_SEED_PATH = DATA_DIR / "wizard_seed.json"
CONFIG_PATH = DATA_DIR / "gallery-dl.json"
GDL_ARCHIVE_PATH = DATA_DIR / "gdl-archive.sqlite3"
YTDLP_ARCHIVE_PATH = DATA_DIR / "ytdlp-archive.txt"
COOKIES_DIR = DATA_DIR / "cookies"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif"}
VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov", ".m4v", ".ts", ".flv"}
AUDIO_EXTS = {".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav"}

VIDEO_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "music.youtube.com",
    "bilibili.com",
    "b23.tv",
    "vimeo.com",
    "twitch.tv",
    "tiktok.com",
    "douyin.com",
    "nicovideo.jp",
    "dailymotion.com",
    "odysee.com",
    "rumble.com",
    "pornhub.com",
    "xvideos.com",
    "acfun.cn",
    "ixigua.com",
    "youku.com",
    "iqiyi.com",
)

DEFAULT_SETTINGS = {
    "download_dir": str(DEFAULT_DOWNLOAD_DIR),
    "download_subdir": "",
    "concurrency": 2,
    # Proxy settings
    "proxy": "",
    "proxy_for_downloads": True,
    "proxy_for_updates": True,
    "no_proxy": "localhost,127.0.0.1",
    # Common defaults
    "use_archive": True,
    "write_metadata": False,
    "active_cookie": "",
    # Engine-specific defaults
    "gdl_extra_args": "",
    "ytdlp_format": "best",
    "ytdlp_output_template": "%(title)s [%(id)s].%(ext)s",
    "ytdlp_write_subs": False,
    "ytdlp_extra_args": "",
    # Auto-update settings
    "auto_update_enabled": True,
    "auto_update_interval_hours": 24,
    "auto_install_on_start": True,
    "last_auto_update_at": 0,
    "last_auto_update_text": "",
    "pip_index_url": "",
}

DEFAULT_GDL_CONFIG = {
    "extractor": {
        "base-directory": str(DEFAULT_DOWNLOAD_DIR),
        "retries": 4,
        "timeout": 30,
        "sleep": 0,
    },
    "downloader": {
        "retries": 4,
        "timeout": 30,
    },
}

db_lock = threading.Lock()
settings_lock = threading.Lock()
proc_lock = threading.Lock()
active_procs: dict[int, subprocess.Popen] = {}
cancelled_tasks: set[int] = set()
task_queue: "queue.Queue[int]" = queue.Queue()

upgrade_lock = threading.Lock()
upgrade_state = {
    "running": False,
    "status": "idle",
    "target": "",
    "log": "",
    "updated_at": "",
}


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def ensure_dirs() -> None:
    try:
        os.umask(0)
    except Exception:
        pass
    for d in (DATA_DIR, COOKIES_DIR, APP_HOME_DIR, APP_CACHE_DIR / "pip", APP_CONFIG_DIR, APP_TMP_DIR):
        d.mkdir(parents=True, exist_ok=True)
    try:
        DEFAULT_DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass


def is_internal_path(path_str: str) -> bool:
    s = str(path_str or "").replace("\\", "/")
    return any(tok in s for tok in ("/@appshare/", "/@appdata/", "/@appcenter/"))


def check_dir_writable(path_str: str) -> dict:
    if not str(path_str or "").strip():
        return {"path": "", "writable": False, "is_internal": True, "error": "尚未设置用户可见下载目录"}
    p = Path(path_str).expanduser()
    internal = is_internal_path(str(p))
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe = p / f".media_dl_write_test_{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        rp = str(p.resolve())
        return {"path": rp, "writable": True, "is_internal": is_internal_path(rp), "error": ""}
    except Exception as exc:
        return {"path": str(p), "writable": False, "is_internal": internal, "error": str(exc)}


def get_authorized_paths() -> list[dict]:
    seen = set()
    visible_paths = []
    for raw in SHARE_PATHS_RAW.split(":"):
        s = raw.strip()
        if not s or s in seen or is_internal_path(s):
            continue
        seen.add(s)
        visible_paths.append(check_dir_writable(s))
    return visible_paths


def load_settings() -> dict:
    with settings_lock:
        data = dict(DEFAULT_SETTINGS)
        if SETTINGS_PATH.exists():
            try:
                loaded = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data.update(loaded)
            except Exception:
                pass
        elif WIZARD_SEED_PATH.exists():
            try:
                seed = json.loads(WIZARD_SEED_PATH.read_text(encoding="utf-8"))
                if isinstance(seed, dict):
                    if seed.get("proxy"):
                        data["proxy"] = str(seed["proxy"]).strip()
                    if seed.get("pip_index_url"):
                        data["pip_index_url"] = str(seed["pip_index_url"]).strip()
                SETTINGS_PATH.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except Exception:
                pass
        # Never stay stuck on internal /@appshare/ path if user has authorized a visible folder
        if is_internal_path(data.get("download_dir", "")):
            for raw in SHARE_PATHS_RAW.split(":"):
                s = raw.strip()
                if s and not is_internal_path(s) and Path(s).exists():
                    data["download_dir"] = s
                    break
        return data


def save_settings(updates: dict) -> dict:
    current = load_settings()
    allowed_keys = set(DEFAULT_SETTINGS.keys())
    bool_keys = {
        "proxy_for_downloads",
        "proxy_for_updates",
        "use_archive",
        "write_metadata",
        "ytdlp_write_subs",
        "auto_update_enabled",
        "auto_install_on_start",
    }
    with settings_lock:
        for key, val in updates.items():
            if key not in allowed_keys:
                continue
            if key == "concurrency":
                try:
                    current[key] = max(1, min(6, int(val)))
                except Exception:
                    pass
            elif key == "auto_update_interval_hours":
                try:
                    current[key] = max(1, min(720, int(val)))
                except Exception:
                    pass
            elif key == "last_auto_update_at":
                try:
                    current[key] = float(val)
                except Exception:
                    pass
            elif key in bool_keys:
                current[key] = bool(val)
            else:
                cleaned_val = str(val).strip()
                if key == "download_dir" and cleaned_val and is_internal_path(cleaned_val):
                    raise ValueError("禁止保存到应用内部目录（/@appshare、/@appdata 在文件管理不可见），请选择「我的文件」已授权目录")
                current[key] = cleaned_val
        SETTINGS_PATH.write_text(
            json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return current


def load_gdl_config_text() -> str:
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(
            json.dumps(DEFAULT_GDL_CONFIG, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return CONFIG_PATH.read_text(encoding="utf-8")


def save_gdl_config_text(text: str) -> None:
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("配置必须是 JSON 对象")
    CONFIG_PATH.write_text(
        json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def find_tool_bin(name: str) -> str | None:
    venv_bin = VENV_DIR / "bin" / name
    if venv_bin.exists() and os.access(venv_bin, os.X_OK):
        return str(venv_bin)
    found = shutil.which(name)
    if found:
        return found
    return None


def get_tool_version(name: str) -> dict:
    bin_path = find_tool_bin(name)
    if not bin_path:
        return {"installed": False, "version": "", "path": ""}
    try:
        res = subprocess.run(
            [bin_path, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        out = (res.stdout or res.stderr).strip()
        ver = out.splitlines()[0] if out else ""
        return {"installed": res.returncode == 0, "version": ver, "path": bin_path}
    except Exception as exc:
        return {"installed": False, "version": str(exc), "path": bin_path}


def detect_engine(url: str, requested: str = "auto") -> str:
    if requested in ("gallery-dl", "yt-dlp"):
        return requested
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    for dom in VIDEO_DOMAINS:
        if host == dom or host.endswith("." + dom):
            return "yt-dlp"
    return "gallery-dl"


def init_db() -> None:
    with db_lock:
        conn = sqlite3.connect(DB_PATH)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT NOT NULL,
                engine TEXT NOT NULL DEFAULT 'gallery-dl',
                status TEXT NOT NULL DEFAULT 'queued',
                title TEXT NOT NULL DEFAULT '',
                subdir TEXT NOT NULL DEFAULT '',
                options_json TEXT NOT NULL DEFAULT '{}',
                downloaded_count INTEGER NOT NULL DEFAULT 0,
                log_text TEXT NOT NULL DEFAULT '',
                error_msg TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "UPDATE tasks SET status = 'failed', error_msg = '服务重启中断', updated_at = ? WHERE status = 'running'",
            (now_str(),),
        )
        conn.commit()
        conn.close()


def db_exec(query: str, params: tuple = (), fetch: str = "none"):
    with db_lock:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cur = conn.execute(query, params)
        if fetch == "one":
            row = cur.fetchone()
            res = dict(row) if row else None
        elif fetch == "all":
            res = [dict(r) for r in cur.fetchall()]
        else:
            conn.commit()
            res = cur.lastrowid
        conn.close()
        return res


def append_task_log(task_id: int, line: str, inc_count: int = 0) -> None:
    with db_lock:
        conn = sqlite3.connect(DB_PATH)
        row = conn.execute(
            "SELECT log_text, downloaded_count FROM tasks WHERE id = ?", (task_id,)
        ).fetchone()
        if row:
            old_log = row[0] or ""
            new_log = old_log + line
            if len(new_log) > 24000:
                new_log = "...(日志已截断)...\n" + new_log[-20000:]
            new_count = (row[1] or 0) + inc_count
            conn.execute(
                "UPDATE tasks SET log_text = ?, downloaded_count = ?, updated_at = ? WHERE id = ?",
                (new_log, new_count, now_str(), task_id),
            )
            conn.commit()
        conn.close()


def get_effective_download_root(settings: dict | None = None) -> Path:
    s = settings or load_settings()
    base = Path(s.get("download_dir") or str(DEFAULT_DOWNLOAD_DIR)).expanduser()
    try:
        base.mkdir(parents=True, exist_ok=True)
        return base.resolve()
    except Exception:
        DEFAULT_DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
        return DEFAULT_DOWNLOAD_DIR.resolve()


def sanitize_subdir(subdir: str) -> str:
    cleaned = subdir.strip().replace("\\", "/").strip("/")
    parts = [p for p in cleaned.split("/") if p and p not in (".", "..")]
    safe_parts = [re.sub(r'[<>:"|?*\x00-\x1f]', "_", p) for p in parts]
    return "/".join(safe_parts)


def build_proxy_env(proxy_url: str, no_proxy: str = "") -> dict:
    env = os.environ.copy()
    env["HOME"] = str(APP_HOME_DIR)
    env["XDG_CACHE_HOME"] = str(APP_CACHE_DIR)
    env["XDG_CONFIG_HOME"] = str(APP_CONFIG_DIR)
    env["PIP_CACHE_DIR"] = str(APP_CACHE_DIR / "pip")
    env["TMPDIR"] = str(APP_TMP_DIR)
    if proxy_url:
        env["HTTP_PROXY"] = proxy_url
        env["HTTPS_PROXY"] = proxy_url
        env["ALL_PROXY"] = proxy_url
        env["http_proxy"] = proxy_url
        env["https_proxy"] = proxy_url
        env["all_proxy"] = proxy_url
    if no_proxy:
        env["NO_PROXY"] = no_proxy
        env["no_proxy"] = no_proxy
    return env


def resolve_task_proxy(opts: dict, settings: dict) -> str:
    task_proxy = str(opts.get("proxy") or "").strip()
    if task_proxy.lower() == "direct":
        return ""
    if task_proxy:
        return task_proxy
    if settings.get("proxy_for_downloads", True):
        return str(settings.get("proxy") or "").strip()
    return ""


def build_ytdlp_command(
    bin_path: str,
    url: str,
    target_dir: Path,
    opts: dict,
    settings: dict,
    proxy: str,
    cookie_path: Path | None,
) -> list[str]:
    cmd = [bin_path, "--newline", "--no-color", "-P", str(target_dir)]

    tpl = str(opts.get("output_template") or settings.get("ytdlp_output_template") or "%(title)s [%(id)s].%(ext)s").strip()
    if tpl:
        cmd.extend(["-o", tpl])

    media_mode = str(opts.get("media_mode") or "").strip()
    if media_mode in ("video_audio", "audio_only", "video_only"):
        if media_mode == "audio_only":
            afmt = str(opts.get("audio_format") or "mp3").strip()
            aqual = str(opts.get("audio_quality") or "0").strip()
            cmd.extend(["-x", "--audio-format", afmt, "--audio-quality", aqual])
        elif media_mode == "video_only":
            vq = str(opts.get("video_quality") or "best").strip()
            vc = str(opts.get("video_container") or "mp4").strip()
            if vq.isdigit():
                cmd.extend(["-f", f"bv*[height<={vq}]/bv*"])
            else:
                cmd.extend(["-f", "bv*"])
            if vc in ("mp4", "mkv", "webm"):
                cmd.extend(["--remux-video", vc])
        else:
            vq = str(opts.get("video_quality") or "best").strip()
            vc = str(opts.get("video_container") or "mp4").strip()
            if vq.isdigit():
                cmd.extend(["-f", f"bv*[height<={vq}]+ba/b[height<={vq}]/b"])
            else:
                cmd.extend(["-f", "bv*+ba/b"])
            if vc in ("mp4", "mkv", "webm"):
                cmd.extend(["--merge-output-format", vc])
    else:
        fmt_preset = str(opts.get("format") or settings.get("ytdlp_format") or "best").strip()
        if fmt_preset == "best":
            cmd.extend(["-f", "bv*+ba/b", "--merge-output-format", "mp4"])
        elif fmt_preset == "1080p":
            cmd.extend(["-f", "bv*[height<=1080]+ba/b[height<=1080]/b", "--merge-output-format", "mp4"])
        elif fmt_preset == "720p":
            cmd.extend(["-f", "bv*[height<=720]+ba/b[height<=720]/b", "--merge-output-format", "mp4"])
        elif fmt_preset == "audio_mp3":
            cmd.extend(["-x", "--audio-format", "mp3", "--audio-quality", "0"])
        elif fmt_preset == "audio_m4a":
            cmd.extend(["-x", "--audio-format", "m4a", "--audio-quality", "0"])
        elif fmt_preset:
            cmd.extend(["-f", fmt_preset])

    if opts.get("use_archive", settings.get("use_archive", True)):
        cmd.extend(["--download-archive", str(YTDLP_ARCHIVE_PATH)])

    if opts.get("write_subs", settings.get("ytdlp_write_subs", False)):
        cmd.extend(["--write-subs", "--write-auto-subs", "--sub-langs", "zh.*,en.*"])

    if opts.get("embed_thumbnail"):
        cmd.append("--embed-thumbnail")

    if opts.get("embed_metadata"):
        cmd.append("--embed-metadata")

    if opts.get("write_metadata", settings.get("write_metadata", False)):
        cmd.append("--write-info-json")

    if proxy:
        cmd.extend(["--proxy", proxy])

    if cookie_path:
        cmd.extend(["--cookies", str(cookie_path)])

    extra = str(opts.get("extra_args") or settings.get("ytdlp_extra_args") or "").strip()
    if extra:
        cmd.extend(shlex.split(extra))

    cmd.append(url)
    return cmd


def build_gdl_command(
    bin_path: str,
    url: str,
    target_dir: Path,
    opts: dict,
    settings: dict,
    proxy: str,
    cookie_path: Path | None,
) -> list[str]:
    cmd = [bin_path, "--no-input", "-d", str(target_dir)]

    if CONFIG_PATH.exists():
        cmd.extend(["-c", str(CONFIG_PATH)])

    if opts.get("use_archive", settings.get("use_archive", True)):
        cmd.extend(["--download-archive", str(GDL_ARCHIVE_PATH)])

    if opts.get("write_metadata", settings.get("write_metadata", False)):
        cmd.append("--write-metadata")

    if proxy:
        cmd.extend(["--proxy", proxy])

    if cookie_path:
        cmd.extend(["--cookies", str(cookie_path)])

    file_range = str(opts.get("range") or "").strip()
    if file_range:
        cmd.extend(["--range", file_range])

    extra = str(opts.get("extra_args") or settings.get("gdl_extra_args") or "").strip()
    if extra:
        cmd.extend(shlex.split(extra))

    cmd.append(url)
    return cmd


def run_task(task_id: int) -> None:
    task = db_exec("SELECT * FROM tasks WHERE id = ?", (task_id,), fetch="one")
    if not task or task["status"] == "cancelled":
        return

    with proc_lock:
        if task_id in cancelled_tasks:
            cancelled_tasks.discard(task_id)
            return

    engine = task.get("engine") or "gallery-dl"
    bin_path = find_tool_bin(engine)
    if not bin_path:
        db_exec(
            "UPDATE tasks SET status = 'failed', error_msg = ?, log_text = ?, updated_at = ? WHERE id = ?",
            (
                f"未安装 {engine} 内核，请先到「系统设置」点击一键安装/更新",
                f"[错误] 未检测到 {engine} 可执行文件。\n",
                now_str(),
                task_id,
            ),
        )
        return

    settings = load_settings()
    try:
        opts = json.loads(task.get("options_json") or "{}")
    except Exception:
        opts = {}

    raw_dl = str(settings.get("download_dir") or "").strip()
    if not raw_dl or is_internal_path(raw_dl):
        db_exec(
            "UPDATE tasks SET status = 'failed', error_msg = ?, log_text = ?, updated_at = ? WHERE id = ?",
            (
                "未配置有效的用户可见下载目录（已禁止写入 /@appshare 等内部目录），请先在应用中心授权「我的文件」目录并在设置中填写",
                "[错误] 已拦截：禁止将文件下载到 /@appshare 或 /@appdata 内部目录。\n请在飞牛应用中心 → Media-DL → 文件夹权限 授权「我的文件」目录，并在应用内「代理与内核更新」设置为下载根目录。\n",
                now_str(),
                task_id,
            ),
        )
        return
    root_dir = get_effective_download_root(settings)
    sub_parts = []
    default_sub = sanitize_subdir(settings.get("download_subdir", ""))
    task_sub = sanitize_subdir(task.get("subdir", ""))
    if default_sub:
        sub_parts.append(default_sub)
    if task_sub:
        sub_parts.append(task_sub)
    target_dir = root_dir.joinpath(*sub_parts) if sub_parts else root_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    proxy = resolve_task_proxy(opts, settings)
    cookie_name = (opts.get("cookie") or settings.get("active_cookie") or "").strip()
    cookie_path = None
    if cookie_name:
        cand = (COOKIES_DIR / Path(cookie_name).name).resolve()
        if cand.exists() and cand.is_file():
            cookie_path = cand

    try:
        if engine == "yt-dlp":
            cmd = build_ytdlp_command(bin_path, task["url"], target_dir, opts, settings, proxy, cookie_path)
        else:
            cmd = build_gdl_command(bin_path, task["url"], target_dir, opts, settings, proxy, cookie_path)
    except ValueError as exc:
        db_exec(
            "UPDATE tasks SET status = 'failed', error_msg = ?, updated_at = ? WHERE id = ?",
            (f"附加参数解析失败: {exc}", now_str(), task_id),
        )
        return

    run_env = build_proxy_env(proxy, settings.get("no_proxy", ""))
    db_exec(
        "UPDATE tasks SET status = 'running', error_msg = '', log_text = ?, updated_at = ? WHERE id = ?",
        (f"[{now_str()}] [{engine}] 开始执行: {' '.join(shlex.quote(x) for x in cmd)}\n", now_str(), task_id),
    )

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            errors="replace",
            env=run_env,
        )
        with proc_lock:
            active_procs[task_id] = proc

        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line if raw_line.endswith("\n") else raw_line + "\n"
            stripped = line.strip()
            inc = 0
            if engine == "gallery-dl":
                if stripped and not stripped.startswith(("#", "[", "WARNING", "ERROR", "INFO")):
                    if "/" in stripped and not stripped.startswith("http"):
                        inc = 1
            else:
                if stripped.startswith("[download] Destination:") or stripped.startswith("[Merger] Merging formats into"):
                    inc = 1
            append_task_log(task_id, line, inc_count=inc)

        rc = proc.wait()
        with proc_lock:
            active_procs.pop(task_id, None)
            was_cancelled = task_id in cancelled_tasks
            if was_cancelled:
                cancelled_tasks.discard(task_id)

        if was_cancelled:
            db_exec(
                "UPDATE tasks SET status = 'cancelled', error_msg = '用户已取消', updated_at = ? WHERE id = ?",
                (now_str(), task_id),
            )
            append_task_log(task_id, f"[{now_str()}] 任务已取消。\n")
        elif rc == 0:
            db_exec(
                "UPDATE tasks SET status = 'completed', error_msg = '', updated_at = ? WHERE id = ?",
                (now_str(), task_id),
            )
            append_task_log(task_id, f"[{now_str()}] 任务完成 (exit 0)。\n")
        else:
            db_exec(
                "UPDATE tasks SET status = 'failed', error_msg = ?, updated_at = ? WHERE id = ?",
                (f"退出码 {rc}", now_str(), task_id),
            )
            append_task_log(task_id, f"[{now_str()}] 任务失败 (exit {rc})。\n")
    except Exception as exc:
        with proc_lock:
            active_procs.pop(task_id, None)
        db_exec(
            "UPDATE tasks SET status = 'failed', error_msg = ?, updated_at = ? WHERE id = ?",
            (str(exc), now_str(), task_id),
        )
        append_task_log(task_id, f"[{now_str()}] 异常: {exc}\n")


def worker_loop() -> None:
    while True:
        task_id = task_queue.get()
        try:
            run_task(task_id)
        except Exception as exc:
            print(f"[worker] error on task {task_id}: {exc}", flush=True)
        finally:
            task_queue.task_done()


def start_upgrade_worker(target: str = "all", pip_index_url: str = "", trigger: str = "manual") -> bool:
    if target not in ("all", "gallery-dl", "yt-dlp"):
        target = "all"
    pkgs = ["gallery-dl", "yt-dlp"] if target == "all" else [target]

    with upgrade_lock:
        if upgrade_state["running"]:
            return False
        upgrade_state["running"] = True
        upgrade_state["status"] = "running"
        upgrade_state["target"] = target
        upgrade_state["log"] = f"[{now_str()}] ({trigger}) 开始安装/更新内核: {', '.join(pkgs)}...\n"
        upgrade_state["updated_at"] = now_str()

    def _run():
        def log_line(msg: str):
            with upgrade_lock:
                upgrade_state["log"] += msg + ("" if msg.endswith("\n") else "\n")
                upgrade_state["updated_at"] = now_str()

        try:
            settings = load_settings()
            use_proxy = settings.get("proxy_for_updates", True)
            proxy_url = str(settings.get("proxy") or "").strip() if use_proxy else ""
            run_env = build_proxy_env(proxy_url, settings.get("no_proxy", ""))
            if proxy_url:
                log_line(f"使用代理更新: {proxy_url}")

            if not (VENV_DIR / "bin" / "python3").exists():
                log_line(f"创建独立虚拟环境: {VENV_DIR}")
                VENV_DIR.parent.mkdir(parents=True, exist_ok=True)
                res = subprocess.run(
                    [BASE_PYTHON, "-m", "venv", str(VENV_DIR)],
                    capture_output=True,
                    text=True,
                    errors="replace",
                )
                if res.stdout:
                    log_line(res.stdout.strip())
                if res.stderr:
                    log_line(res.stderr.strip())
                if res.returncode != 0:
                    raise RuntimeError(f"创建 venv 失败 (exit {res.returncode})")

            idx = (pip_index_url or settings.get("pip_index_url") or "").strip()
            pip_cmd = [str(VENV_DIR / "bin" / "python3"), "-m", "pip", "install", "-U", *pkgs]
            if idx:
                pip_cmd.extend(["-i", idx])
            log_line("执行: " + " ".join(pip_cmd))

            proc = subprocess.Popen(
                pip_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                bufsize=1,
                env=run_env,
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                log_line(line.rstrip("\n"))
            rc = proc.wait()

            with upgrade_lock:
                upgrade_state["running"] = False
                upgrade_state["status"] = "completed" if rc == 0 else "failed"
                upgrade_state["updated_at"] = now_str()
            if rc == 0:
                save_settings(
                    {
                        "last_auto_update_at": time.time(),
                        "last_auto_update_text": now_str(),
                    }
                )
            log_line(f"[{now_str()}] 更新结束 (exit {rc})")
        except Exception as exc:
            with upgrade_lock:
                upgrade_state["running"] = False
                upgrade_state["status"] = "failed"
                upgrade_state["updated_at"] = now_str()
            log_line(f"[错误] {exc}")

    threading.Thread(target=_run, daemon=True).start()
    return True


def auto_update_scheduler() -> None:
    # Brief delay after boot
    time.sleep(5)
    settings = load_settings()
    if settings.get("auto_install_on_start", True):
        if not find_tool_bin("gallery-dl") or not find_tool_bin("yt-dlp"):
            start_upgrade_worker(target="all", trigger="startup-init")

    while True:
        time.sleep(1800)  # Check every 30 minutes
        try:
            s = load_settings()
            if not s.get("auto_update_enabled", True):
                continue
            interval_sec = max(1, int(s.get("auto_update_interval_hours") or 24)) * 3600
            last_ts = float(s.get("last_auto_update_at") or 0)
            if time.time() - last_ts >= interval_sec:
                start_upgrade_worker(target="all", trigger="auto-schedule")
        except Exception as exc:
            print(f"[auto-update] error: {exc}", flush=True)


def list_cookie_files() -> list[dict]:
    COOKIES_DIR.mkdir(parents=True, exist_ok=True)
    items = []
    for p in sorted(COOKIES_DIR.iterdir()):
        if p.is_file() and not p.name.startswith("."):
            st = p.stat()
            items.append(
                {
                    "name": p.name,
                    "size": st.st_size,
                    "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
    return items


def browse_files(rel_path: str = "", limit: int = 200) -> dict:
    root = get_effective_download_root()
    cleaned = sanitize_subdir(rel_path)
    target = root.joinpath(*cleaned.split("/")) if cleaned else root
    target = target.resolve()
    if not str(target).startswith(str(root)):
        raise ValueError("非法路径")
    if not target.exists():
        return {"root": str(root), "current": cleaned, "folders": [], "files": []}

    folders = []
    files = []
    for entry in sorted(target.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
        if entry.name.startswith("."):
            continue
        rel = str(entry.relative_to(root)).replace("\\", "/")
        st = entry.stat()
        if entry.is_dir():
            folders.append({"name": entry.name, "path": rel})
        else:
            ext = entry.suffix.lower()
            if ext in IMAGE_EXTS:
                kind = "image"
            elif ext in VIDEO_EXTS:
                kind = "video"
            elif ext in AUDIO_EXTS:
                kind = "audio"
            else:
                kind = "other"
            files.append(
                {
                    "name": entry.name,
                    "path": rel,
                    "size": st.st_size,
                    "kind": kind,
                    "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
            if len(files) >= limit:
                break

    return {
        "root": str(root),
        "current": cleaned,
        "folders": folders,
        "files": files,
    }


def make_handler():
    class MediaDLHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            sys.stdout.write(f"[http] {self.address_string()} - {format % args}\n")
            sys.stdout.flush()

        def send_json(self, payload, status=HTTPStatus.OK):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            if length > 5 * 1024 * 1024:
                raise ValueError("请求体过大")
            raw = self.rfile.read(length).decode("utf-8")
            return json.loads(raw) if raw.strip() else {}

        def serve_static(self, req_path: str):
            if req_path == "/" or req_path == "":
                file_path = STATIC_DIR / "index.html"
            else:
                rel = req_path.lstrip("/")
                file_path = (STATIC_DIR / rel).resolve()
                if not str(file_path).startswith(str(STATIC_DIR.resolve())):
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
            if not file_path.exists() or not file_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(file_path))
            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            ct = mime or "application/octet-stream"
            if ct.startswith("text/") or ct == "application/javascript":
                ct += "; charset=utf-8"
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store, max-age=0")
            self.end_headers()
            self.wfile.write(data)

        def serve_media(self, rel_path: str):
            root = get_effective_download_root()
            cleaned = unquote(rel_path).replace("\\", "/").lstrip("/")
            if not cleaned:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            target = (root / cleaned).resolve()
            if not str(target).startswith(str(root)) or not target.exists() or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(target))
            st = target.stat()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(st.st_size))
            self.send_header("Cache-Control", "public, max-age=300")
            self.end_headers()
            with target.open("rb") as fh:
                shutil.copyfileobj(fh, self.wfile, length=64 * 1024)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            try:
                if path == "/api/status":
                    settings = load_settings()
                    counts_rows = db_exec(
                        "SELECT status, COUNT(*) as c FROM tasks GROUP BY status", fetch="all"
                    )
                    counts = {r["status"]: r["c"] for r in counts_rows}
                    self.send_json(
                        {
                            "gallery_dl": get_tool_version("gallery-dl"),
                            "yt_dlp": get_tool_version("yt-dlp"),
                            "ffmpeg": bool(shutil.which("ffmpeg")),
                            "download_dir": str(get_effective_download_root(settings)),
                            "download_dir_check": check_dir_writable(str(settings.get("download_dir") or DEFAULT_DOWNLOAD_DIR)),
                            "authorized_paths": get_authorized_paths(),
                            "data_dir": str(DATA_DIR),
                            "python": sys.version.split()[0],
                            "counts": counts,
                            "auto_update": {
                                "enabled": settings.get("auto_update_enabled", True),
                                "interval_hours": settings.get("auto_update_interval_hours", 24),
                                "last_text": settings.get("last_auto_update_text", ""),
                            },
                            "upgrade": upgrade_state,
                        }
                    )
                    return

                if path == "/api/tasks":
                    status_filter = (qs.get("status") or [""])[0].strip()
                    engine_filter = (qs.get("engine") or [""])[0].strip()
                    clauses = []
                    params = []
                    if status_filter and status_filter != "all":
                        clauses.append("status = ?")
                        params.append(status_filter)
                    if engine_filter and engine_filter != "all":
                        clauses.append("engine = ?")
                        params.append(engine_filter)
                    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                    rows = db_exec(
                        f"SELECT * FROM tasks {where} ORDER BY id DESC LIMIT 200",
                        tuple(params),
                        fetch="all",
                    )
                    self.send_json({"tasks": rows})
                    return

                m_task = re.fullmatch(r"/api/tasks/(\d+)", path)
                if m_task:
                    tid = int(m_task.group(1))
                    row = db_exec("SELECT * FROM tasks WHERE id = ?", (tid,), fetch="one")
                    if not row:
                        self.send_json({"error": "任务不存在"}, HTTPStatus.NOT_FOUND)
                        return
                    self.send_json({"task": row})
                    return

                if path == "/api/settings":
                    s = load_settings()
                    self.send_json({
                        "settings": s,
                        "download_dir_check": check_dir_writable(str(s.get("download_dir") or DEFAULT_DOWNLOAD_DIR)),
                        "authorized_paths": get_authorized_paths(),
                    })
                    return

                if path == "/api/config":
                    self.send_json({"content": load_gdl_config_text()})
                    return

                if path == "/api/cookies":
                    self.send_json({"cookies": list_cookie_files()})
                    return

                if path == "/api/files":
                    rel = (qs.get("path") or [""])[0]
                    self.send_json(browse_files(rel))
                    return

                if path == "/api/media":
                    rel = (qs.get("path") or [""])[0]
                    self.serve_media(rel)
                    return

                if path == "/api/upgrade/status":
                    self.send_json({"upgrade": upgrade_state})
                    return

                self.serve_static(path)
            except Exception as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                if path == "/api/tasks":
                    body = self.read_json()
                    urls_raw = body.get("urls") or body.get("url") or ""
                    if isinstance(urls_raw, str):
                        urls = [u.strip() for u in re.split(r"[\r\n]+", urls_raw) if u.strip()]
                    elif isinstance(urls_raw, list):
                        urls = [str(u).strip() for u in urls_raw if str(u).strip()]
                    else:
                        urls = []

                    valid_urls = [u for u in urls if u.startswith(("http://", "https://"))]
                    if not valid_urls:
                        self.send_json({"error": "请输入有效的 http:// 或 https:// 链接"}, HTTPStatus.BAD_REQUEST)
                        return

                    req_engine = str(body.get("engine") or "auto").strip()
                    subdir = sanitize_subdir(str(body.get("subdir") or ""))
                    opts = {
                        "range": str(body.get("range") or "").strip(),
                        "format": str(body.get("format") or "").strip(),
                        "media_mode": str(body.get("media_mode") or "").strip(),
                        "video_quality": str(body.get("video_quality") or "best").strip(),
                        "video_container": str(body.get("video_container") or "mp4").strip(),
                        "audio_format": str(body.get("audio_format") or "mp3").strip(),
                        "audio_quality": str(body.get("audio_quality") or "0").strip(),
                        "embed_thumbnail": bool(body.get("embed_thumbnail", False)),
                        "embed_metadata": bool(body.get("embed_metadata", False)),
                        "write_subs": bool(body.get("write_subs", False)),
                        "proxy": str(body.get("proxy") or "").strip(),
                        "cookie": str(body.get("cookie") or "").strip(),
                        "extra_args": str(body.get("extra_args") or "").strip(),
                        "use_archive": body.get("use_archive", True),
                        "write_metadata": bool(body.get("write_metadata", False)),
                    }
                    created = []
                    for url in valid_urls:
                        resolved_engine = detect_engine(url, req_engine)
                        ts = now_str()
                        tid = db_exec(
                            """
                            INSERT INTO tasks (url, engine, status, title, subdir, options_json, created_at, updated_at)
                            VALUES (?, ?, 'queued', ?, ?, ?, ?, ?)
                            """,
                            (url, resolved_engine, url, subdir, json.dumps(opts, ensure_ascii=False), ts, ts),
                        )
                        task_queue.put(tid)
                        created.append({"id": tid, "engine": resolved_engine})
                    self.send_json({"created": created, "count": len(created)}, HTTPStatus.CREATED)
                    return

                m_cancel = re.fullmatch(r"/api/tasks/(\d+)/cancel", path)
                if m_cancel:
                    tid = int(m_cancel.group(1))
                    with proc_lock:
                        cancelled_tasks.add(tid)
                        proc = active_procs.get(tid)
                    if proc:
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                    db_exec(
                        "UPDATE tasks SET status = 'cancelled', error_msg = '用户已取消', updated_at = ? WHERE id = ? AND status IN ('queued', 'running')",
                        (now_str(), tid),
                    )
                    self.send_json({"ok": True})
                    return

                m_retry = re.fullmatch(r"/api/tasks/(\d+)/retry", path)
                if m_retry:
                    tid = int(m_retry.group(1))
                    task = db_exec("SELECT id FROM tasks WHERE id = ?", (tid,), fetch="one")
                    if not task:
                        self.send_json({"error": "任务不存在"}, HTTPStatus.NOT_FOUND)
                        return
                    with proc_lock:
                        cancelled_tasks.discard(tid)
                    db_exec(
                        "UPDATE tasks SET status = 'queued', error_msg = '', updated_at = ? WHERE id = ?",
                        (now_str(), tid),
                    )
                    task_queue.put(tid)
                    self.send_json({"ok": True})
                    return

                if path == "/api/settings":
                    body = self.read_json()
                    saved = save_settings(body)
                    self.send_json({"settings": saved})
                    return

                if path == "/api/config":
                    body = self.read_json()
                    save_gdl_config_text(str(body.get("content") or ""))
                    self.send_json({"ok": True})
                    return

                if path == "/api/cookies":
                    body = self.read_json()
                    name = re.sub(r"[^a-zA-Z0-9._-]", "_", str(body.get("name") or "").strip())
                    content = str(body.get("content") or "")
                    if not name:
                        name = "cookies.txt"
                    if not name.endswith(".txt"):
                        name += ".txt"
                    if not content.strip():
                        self.send_json({"error": "Cookies 内容不能为空"}, HTTPStatus.BAD_REQUEST)
                        return
                    (COOKIES_DIR / name).write_text(content, encoding="utf-8")
                    self.send_json({"ok": True, "name": name, "cookies": list_cookie_files()})
                    return

                if path == "/api/upgrade":
                    body = self.read_json()
                    target = str(body.get("target") or "all").strip()
                    index_url = str(body.get("pip_index_url") or "").strip()
                    started = start_upgrade_worker(target=target, pip_index_url=index_url, trigger="manual")
                    if not started:
                        self.send_json({"error": "正在安装/升级内核中，请稍候"}, HTTPStatus.CONFLICT)
                        return
                    self.send_json({"ok": True, "upgrade": upgrade_state})
                    return

                if path == "/api/archive/clear":
                    for ap in (GDL_ARCHIVE_PATH, YTDLP_ARCHIVE_PATH):
                        try:
                            if ap.exists():
                                ap.unlink()
                        except Exception:
                            pass
                    self.send_json({"ok": True})
                    return

                if path == "/api/tasks/clear":
                    db_exec("DELETE FROM tasks WHERE status IN ('completed', 'failed', 'cancelled')")
                    self.send_json({"ok": True})
                    return

                self.send_json({"error": "未知接口"}, HTTPStatus.NOT_FOUND)
            except ValueError as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_DELETE(self):
            parsed = urlparse(self.path)
            path = parsed.path

            m_task = re.fullmatch(r"/api/tasks/(\d+)", path)
            if m_task:
                tid = int(m_task.group(1))
                with proc_lock:
                    cancelled_tasks.add(tid)
                    proc = active_procs.get(tid)
                if proc:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                db_exec("DELETE FROM tasks WHERE id = ?", (tid,))
                self.send_json({"ok": True})
                return

            m_cookie = re.fullmatch(r"/api/cookies/([^/]+)", path)
            if m_cookie:
                name = Path(unquote(m_cookie.group(1))).name
                target = (COOKIES_DIR / name).resolve()
                if target.exists() and str(target).startswith(str(COOKIES_DIR.resolve())):
                    target.unlink()
                self.send_json({"ok": True, "cookies": list_cookie_files()})
                return

            self.send_json({"error": "未知接口"}, HTTPStatus.NOT_FOUND)

    return MediaDLHandler


class ThreadingUnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def main():
    ensure_dirs()
    init_db()
    load_gdl_config_text()

    settings = load_settings()
    workers = max(1, min(6, int(settings.get("concurrency") or 2)))
    for _ in range(workers):
        threading.Thread(target=worker_loop, daemon=True).start()

    # Background auto-update & first-run installer
    threading.Thread(target=auto_update_scheduler, daemon=True).start()

    pending = db_exec("SELECT id FROM tasks WHERE status = 'queued' ORDER BY id ASC", fetch="all")
    for row in pending:
        task_queue.put(row["id"])

    handler = make_handler()

    if SOCKET_PATH:
        sock_file = Path(SOCKET_PATH)
        sock_file.parent.mkdir(parents=True, exist_ok=True)
        if sock_file.exists():
            sock_file.unlink()
        server = ThreadingUnixHTTPServer(str(sock_file), handler)
        os.chmod(sock_file, 0o660)
        print(f"[media-dl] Listening on unix socket: {sock_file}", flush=True)
    else:
        server = ThreadingHTTPServer((HOST, PORT), handler)
        print(f"[media-dl] Listening on http://{HOST}:{PORT}", flush=True)

    def _shutdown(signum, frame):
        print(f"[media-dl] Received signal {signum}, shutting down...", flush=True)
        with proc_lock:
            for p in list(active_procs.values()):
                try:
                    p.terminate()
                except Exception:
                    pass
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    try:
        server.serve_forever()
    finally:
        server.server_close()
        if SOCKET_PATH and Path(SOCKET_PATH).exists():
            try:
                Path(SOCKET_PATH).unlink()
            except Exception:
                pass


if __name__ == "__main__":
    main()
