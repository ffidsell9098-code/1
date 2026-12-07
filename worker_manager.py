"""
Legacy-compatible hosting process manager.
Keeps the original Bot_Hosting_Bot hosting approach:
system Python + pip requirements installation, subprocess.Popen, log files,
PID tracking, and the same hosted_bots / bot_logs directories.
The platform database and admin/payment/Firebase features remain in database.py.
"""
from __future__ import annotations
import logging, os, shutil, signal, subprocess, sys, time, zipfile
from datetime import datetime
from pathlib import Path
import config
from database import get_bot, get_all_bots, get_user_bots, update_bot_status

logger = logging.getLogger(__name__)
running_processes = {}

def ensure_dirs():
    for d in (config.HOSTING_DIR, config.PENDING_DIR, config.LOGS_DIR):
        Path(d).mkdir(parents=True, exist_ok=True)

def find_main_py(folder_path):
    folder = Path(folder_path).resolve()
    if not folder.exists():
        logger.error("Folder does not exist: %s", folder)
        return None
    candidates = ["main.py","bot.py","app.py","host_bot.py","__main__.py",
                  "run.py","start.py","server.py","index.py","bot_main.py",
                  "worker_manager.py","manager.py"]
    for name in candidates:
        if (folder / name).is_file():
            return name
    root_py = sorted([f.name for f in folder.glob("*.py") if f.is_file()], key=len)
    if root_py:
        return root_py[0]
    for sub in folder.iterdir():
        if sub.is_dir() and not sub.name.startswith("."):
            for name in candidates:
                if (sub / name).is_file():
                    return f"{sub.name}/{name}"
            sub_py = sorted([f.name for f in sub.glob("*.py") if f.is_file()], key=len)
            if sub_py:
                return f"{sub.name}/{sub_py[0]}"
    py_files = list(folder.rglob("*.py"))
    return str(py_files[0].relative_to(folder)) if py_files else None

def extract_if_zip(folder_path, original_filename):
    folder = Path(folder_path)
    zip_path = folder / (original_filename or "")
    if (original_filename or "").lower().endswith(".zip") and zip_path.exists():
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(folder)
            zip_path.unlink(missing_ok=True)
            return True
        except Exception as exc:
            logger.exception("ZIP extraction failed")
            return False
    return True

def is_package_installed(package_name):
    try:
        result = subprocess.run([sys.executable, "-m", "pip", "show", package_name],
                                capture_output=True, text=True, timeout=8)
        return result.returncode == 0
    except Exception:
        return False

def install_requirements(folder_path, log_handle):
    folder = Path(folder_path)
    req_file = folder / "requirements.txt"
    important = ["aiohttp","requests","httpx","python-telegram-bot","pyrogram",
                 "telethon","tgcrypto","python-dotenv","pillow","firebase-admin",
                 "motor","pymongo","apscheduler","pytz","aiofiles","cryptography",
                 "pyTelegramBotAPI"]
    missing = [p for p in important if not is_package_installed(p)]
    if missing:
        log_handle.write(f"📦 Installing missing: {', '.join(missing)}\\n"); log_handle.flush()
        subprocess.run([sys.executable,"-m","pip","install","--quiet",
                        "--disable-pip-version-check"] + missing,
                       cwd=str(folder), stdout=log_handle, stderr=subprocess.STDOUT,
                       timeout=180)
    if req_file.exists():
        log_handle.write("📦 Found requirements.txt → Installing...\\n"); log_handle.flush()
        result = subprocess.run([sys.executable,"-m","pip","install","-r","requirements.txt",
                                 "--quiet","--disable-pip-version-check"],
                                cwd=str(folder), stdout=log_handle,
                                stderr=subprocess.STDOUT, timeout=180)
        log_handle.write("✅ requirements.txt installed\\n" if result.returncode == 0
                         else "⚠️ Some packages from requirements.txt may have failed\\n")
        log_handle.flush()
    return sys.executable

def _is_alive(proc):
    return proc is not None and proc.poll() is None

async def start_bot_worker(bot_id: int) -> bool:
    bot = await get_bot(int(bot_id))
    if not bot:
        return False
    folder = Path(bot.get("file_path") or "")
    if not folder.exists():
        await update_bot_status(bot_id, "error", last_error="Bot folder not found")
        return False
    if int(bot_id) in running_processes and _is_alive(running_processes[int(bot_id)]["process"]):
        return True
    main_file = find_main_py(folder)
    if not main_file:
        await update_bot_status(bot_id, "error", last_error="No Python file found")
        return False
    ensure_dirs()
    log_path = Path(config.LOGS_DIR) / f"bot_{bot_id}.log"
    handle = None
    try:
        handle = open(log_path, "a", encoding="utf-8")
        handle.write(f"\\n\\n===== STARTED at {datetime.now()} =====\\n")
        handle.write(f"Folder: {folder}\\nMain file: {main_file}\\n"); handle.flush()
        python_exec = install_requirements(str(folder), handle)
        handle.write(f"Command: {python_exec} {main_file}\\n" + "-"*50 + "\\n"); handle.flush()
        proc = subprocess.Popen([python_exec, main_file], cwd=str(folder),
                                stdout=handle, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)
        running_processes[int(bot_id)] = {"process": proc, "log_handle": handle,
                                         "started_at": datetime.now().isoformat()}
        await update_bot_status(bot_id, "running", pid=proc.pid, last_error="")
        return True
    except Exception as exc:
        if handle:
            try: handle.write(f"\\nSTART ERROR: {exc}\\n"); handle.close()
            except Exception: pass
        await update_bot_status(bot_id, "error", last_error=str(exc)[:500])
        logger.exception("Failed to start bot %s", bot_id)
        return False

async def stop_bot_worker(bot_id: int) -> bool:
    bot_id = int(bot_id)
    info = running_processes.get(bot_id)
    try:
        if info:
            proc = info["process"]
            if _is_alive(proc):
                proc.terminate()
                try: proc.wait(timeout=5)
                except subprocess.TimeoutExpired: proc.kill()
            handle = info.get("log_handle")
            if handle:
                try: handle.close()
                except Exception: pass
            running_processes.pop(bot_id, None)
        else:
            bot = await get_bot(bot_id)
            pid = int((bot or {}).get("pid") or 0)
            if pid:
                try:
                    os.kill(pid, signal.SIGTERM)
                    time.sleep(1)
                    try: os.kill(pid, 0); os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError: pass
                except ProcessLookupError: pass
        await update_bot_status(bot_id, "stopped", pid=0)
        return True
    except Exception as exc:
        logger.exception("Stop failed for bot %s", bot_id)
        await update_bot_status(bot_id, "error", last_error=str(exc)[:500])
        return False

async def stop_user_bots(user_id: int):
    for bot in await get_user_bots(int(user_id)):
        await stop_bot_worker(int(bot["id"]))

async def start_user_bots(user_id: int):
    for bot in await get_user_bots(int(user_id)):
        if bot.get("status") in ("approved","running","stopped"):
            await start_bot_worker(int(bot["id"]))

async def start_all_workers():
    ensure_dirs()
    started = 0
    for bot in await get_all_bots():
        if bot.get("status") in ("approved","running"):
            if await start_bot_worker(int(bot["id"])):
                started += 1
    return started

async def stop_all_workers():
    for bot_id in list(running_processes):
        await stop_bot_worker(bot_id)

def get_bot_log(bot_id: int, lines: int = 40) -> str:
    path = Path(config.LOGS_DIR) / f"bot_{int(bot_id)}.log"
    if not path.exists():
        return "No log file found yet."
    try:
        return "".join(path.read_text(encoding="utf-8", errors="ignore").splitlines(True)[-lines:]) or "Log is empty."
    except Exception as exc:
        return f"Error reading log: {exc}"

def delete_bot_files(bot):
    folder = (bot or {}).get("file_path")
    if folder and os.path.exists(folder):
        shutil.rmtree(folder, ignore_errors=True)
    log = Path(config.LOGS_DIR) / f"bot_{(bot or {}).get('id')}.log"
    try: log.unlink(missing_ok=True)
    except Exception: pass

def running_count() -> int:
    dead=[]
    for bid, info in list(running_processes.items()):
        if not _is_alive(info.get("process")):
            dead.append(bid)
    for bid in dead:
        info=running_processes.pop(bid, {})
        h=info.get("log_handle")
        if h:
            try: h.close()
            except Exception: pass
    return sum(1 for info in running_processes.values() if _is_alive(info.get("process")))
