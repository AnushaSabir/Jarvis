"""Ultimate JARVIS - single-file agent-based AI assistant + Lead Generation Agent.

Ek hi file mein:
  * VOICE  : text-to-speech + speech recognition
  * BRAIN  : OpenAI (ChatGPT) aur Anthropic (Claude) support ke saath
             multi-step function-calling agent router
  * AGENTS : System/PC control, Web, Productivity, Files, Communication,
             Media, Memory, aur Lead Generation (CRM + outreach)
  * GUI    : CustomTkinter desktop app  (default)
  * CONSOLE: voice / text mode          (--console)

Chalane ka tareeqa:
    python ultimate_jarvis.py            # GUI (default)
    python ultimate_jarvis.py --console  # console / voice mode

Config `.env` se aati hai. Repo modules (config.py, ai_client.py,
lead_agent.py, lead_storage.py, lead_tools.py) isi folder mein hone chahiye.
"""
from __future__ import annotations

import argparse
import datetime
import inspect
import json
import os
import shutil
import smtplib
import subprocess
import threading
import time
import types
import typing
import urllib.parse
import webbrowser
import xml.etree.ElementTree as ET
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Callable, Dict, List, get_args, get_origin, get_type_hints

# --------------------------------------------------------------------------- #
# Repo project modules (Lead Generation agent + provider clients)
# --------------------------------------------------------------------------- #
from config import settings
from ai_client import call_anthropic_chat, call_openai_chat

try:
    from lead_agent import LeadGenAgent
except Exception as _lead_exc:  # e.g. pandas not installed yet
    LeadGenAgent = None  # type: ignore
    print(f"[Warning] Lead agent load nahi hua: {_lead_exc}")

# --------------------------------------------------------------------------- #
# Optional third-party libraries (defensive imports)
# --------------------------------------------------------------------------- #
try:
    from dotenv import load_dotenv as _load_dotenv
except Exception:  # pragma: no cover
    _load_dotenv = None

try:
    import pyttsx3
except Exception:  # pragma: no cover
    pyttsx3 = None

try:
    import speech_recognition as sr
except Exception:  # pragma: no cover
    sr = None

try:
    import customtkinter as ctk
except Exception:  # pragma: no cover
    ctk = None  # type: ignore

# =========================================================================== #
# 1. CONFIGURATION
# =========================================================================== #
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


if _load_dotenv is not None:
    _load_dotenv(BASE_DIR / ".env")
_load_env_file(BASE_DIR / ".env")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except Exception:
        return default


ASSISTANT_NAME = os.getenv("ASSISTANT_NAME", "Jarvis")
USER_NAME = os.getenv("USER_NAME", "Sir")
LANGUAGE = os.getenv("LANGUAGE", "en-in")
TTS_RATE = _env_int("TTS_RATE", 190)
TTS_VOICE_INDEX = _env_int("TTS_VOICE_INDEX", 0)
USE_WAKE_WORD = os.getenv("USE_WAKE_WORD", "true").lower() in ("1", "true", "yes", "on")
WAKE_WORD = os.getenv("WAKE_WORD", "jarvis").lower()

MAX_AGENT_STEPS = _env_int("MAX_AGENT_STEPS", 6)
DEFAULT_CITY = os.getenv("DEFAULT_CITY", "Karachi")
DEFAULT_COUNTRY = os.getenv("DEFAULT_COUNTRY", "IN")

# =========================================================================== #
# 2. TOOL / AGENT REGISTRY
# =========================================================================== #
_TOOLS: Dict[str, Dict[str, Any]] = {}


def _type_schema(annotation: Any):
    origin = get_origin(annotation)
    if origin is typing.Union or origin is types.UnionType:
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            schema, _ = _type_schema(args[0])
            return schema, True
        return {"anyOf": [_type_schema(a)[0] for a in args]}, False
    if origin in (list, typing.List):
        args = get_args(annotation)
        item = _type_schema(args[0])[0] if args else {"type": "string"}
        return {"type": "array", "items": item}, False
    if origin in (dict, typing.Dict):
        return {"type": "object"}, False
    mapping = {str: "string", int: "integer", float: "number", bool: "boolean"}
    if annotation in mapping:
        return {"type": mapping[annotation]}, False
    return {"type": "string"}, False


def _build_schema(fn: Callable) -> Dict[str, Any]:
    try:
        hints = get_type_hints(fn)
    except Exception:
        hints = {}
    sig = inspect.signature(fn)
    properties: Dict[str, Any] = {}
    required = []
    for name, param in sig.parameters.items():
        if name in ("self", "cls"):
            continue
        schema, optional = _type_schema(hints.get(name, str))
        schema = dict(schema)
        if param.default is not inspect.Parameter.empty:
            schema["default"] = param.default
        elif not optional:
            required.append(name)
        properties[name] = schema
    return {"type": "object", "properties": properties, "required": required}


def tool(description: str | None = None):
    """Register a function as an AI-callable tool."""

    def decorator(fn: Callable):
        name = fn.__name__
        _TOOLS[name] = {
            "name": name,
            "description": (description or inspect.getdoc(fn) or name).strip(),
            "fn": fn,
            "parameters": _build_schema(fn),
        }
        return fn

    return decorator


def openai_tools() -> list[Dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["parameters"],
            },
        }
        for t in _TOOLS.values()
    ]


def anthropic_tools() -> list[Dict[str, Any]]:
    return [
        {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
        for t in _TOOLS.values()
    ]


def run_tool(name: str, args: Dict[str, Any]) -> str:
    entry = _TOOLS.get(name)
    if entry is None:
        return f"Tool '{name}' is not available."
    try:
        result = entry["fn"](**(args or {}))
    except TypeError as exc:
        return f"Invalid arguments for '{name}': {exc}"
    except Exception as exc:  # noqa: BLE001
        return f"Tool '{name}' failed: {exc}"
    return "Done." if result is None else str(result)


def _parse_args(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except (json.JSONDecodeError, TypeError):
        return {}


# =========================================================================== #
# 3. VOICE (TTS + STT)
# =========================================================================== #
_speak_lock = threading.Lock()


def speak(text: str) -> None:
    text = str(text).strip()
    if not text:
        return
    print(f"\n[{ASSISTANT_NAME}]: {text}")
    if pyttsx3 is None:
        return
    with _speak_lock:
        try:
            engine = pyttsx3.init("sapi5")
            engine.setProperty("rate", TTS_RATE)
            engine.setProperty("volume", 1.0)
            voices = engine.getProperty("voices") or []
            if voices:
                index = max(0, min(TTS_VOICE_INDEX, len(voices) - 1))
                engine.setProperty("voice", voices[index].id)
            engine.say(text)
            engine.runAndWait()
            engine.stop()
        except Exception as exc:  # noqa: BLE001
            print(f"[TTS error]: {exc}")


def has_microphone() -> bool:
    if sr is None:
        return False
    try:
        return len(sr.Microphone.list_microphone_names()) > 0
    except Exception:
        return False


def listen(timeout: float | None = None, phrase_time_limit: float | None = None) -> str:
    if sr is None:
        return ""
    recognizer = sr.Recognizer()
    recognizer.pause_threshold = 1.0
    recognizer.dynamic_energy_threshold = True
    try:
        with sr.Microphone() as source:
            print("\n[Listening...]")
            recognizer.adjust_for_ambient_noise(source, duration=0.4)
            audio = recognizer.listen(
                source, timeout=timeout, phrase_time_limit=phrase_time_limit
            )
    except sr.WaitTimeoutError:
        return ""
    except Exception as exc:  # noqa: BLE001
        print(f"[Mic error]: {exc}")
        return ""
    try:
        query = recognizer.recognize_google(audio, language=LANGUAGE).strip()
        print(f"[You]: {query}")
        return query.lower()
    except sr.UnknownValueError:
        return ""
    except Exception as exc:  # noqa: BLE001
        print(f"[STT error]: {exc}")
        return ""


# =========================================================================== #
# 4. AGENTS / TOOLS
# =========================================================================== #
# ------------------------------- System agent ------------------------------- #
_APP_ALIASES = {
    "notepad": "notepad", "calculator": "calc", "calc": "calc", "paint": "mspaint",
    "mspaint": "mspaint", "chrome": "chrome", "google chrome": "chrome",
    "edge": "msedge", "microsoft edge": "msedge", "browser": "msedge",
    "explorer": "explorer", "file explorer": "explorer", "files": "explorer",
    "cmd": "cmd", "command prompt": "cmd", "terminal": "wt", "powershell": "powershell",
    "task manager": "taskmgr", "settings": "ms-settings:", "word": "winword",
    "excel": "excel", "powerpoint": "powerpnt", "vscode": "code", "vs code": "code",
    "code": "code", "whatsapp": "whatsapp", "spotify": "spotify",
}


@tool("Launches an application on the Windows PC by name (e.g. notepad, calculator, paint, chrome, edge, explorer, cmd, word, excel, vscode, whatsapp).")
def open_app(app_name: str) -> str:
    target = _APP_ALIASES.get(app_name.lower().strip(), app_name.strip())
    try:
        if target.startswith("ms-settings:"):
            os.startfile(target)
        else:
            subprocess.Popen(f'start "" "{target}"', shell=True)
        return f"{app_name} khol diya."
    except Exception as exc:  # noqa: BLE001
        return f"{app_name} kholne mein masla hua: {exc}"


@tool("Opens a file, folder or URL path using the default Windows program.")
def open_path(path: str) -> str:
    path = os.path.expanduser(os.path.expandvars(path))
    try:
        os.startfile(path)
        return f"Khol diya: {path}"
    except Exception as exc:  # noqa: BLE001
        return f"Path kholne mein masla hua: {exc}"


@tool("Locks the Windows screen immediately.")
def lock_pc() -> str:
    try:
        subprocess.Popen("rundll32.exe user32.dll,LockWorkStation", shell=True)
        return "Screen lock kar di."
    except Exception as exc:  # noqa: BLE001
        return f"Lock nahi ho saka: {exc}"


@tool("Shuts down the PC after an optional delay in seconds (default 0).")
def shutdown_pc(seconds: int = 0) -> str:
    try:
        subprocess.Popen(f"shutdown /s /t {int(seconds)}", shell=True)
        return "Shutdown command bhej di." if seconds == 0 else f"PC {seconds} seconds mein shutdown hoga."
    except Exception as exc:  # noqa: BLE001
        return f"Shutdown nahi ho saka: {exc}"


@tool("Restarts the PC after an optional delay in seconds (default 0).")
def restart_pc(seconds: int = 0) -> str:
    try:
        subprocess.Popen(f"shutdown /r /t {int(seconds)}", shell=True)
        return "Restart command bhej di."
    except Exception as exc:  # noqa: BLE001
        return f"Restart nahi ho saka: {exc}"


@tool("Cancels a pending shutdown or restart.")
def cancel_shutdown() -> str:
    try:
        subprocess.Popen("shutdown /a", shell=True)
        return "Pending shutdown cancel kar diya."
    except Exception as exc:  # noqa: BLE001
        return f"Cancel nahi ho saka: {exc}"


@tool("Changes system volume. action is 'up', 'down' or 'mute'. steps is how many times to press (default 5).")
def control_volume(action: str, steps: int = 5) -> str:
    try:
        import pyautogui
    except Exception as exc:  # noqa: BLE001
        return f"pyautogui install karein: {exc}"
    action = action.lower().strip()
    if action.startswith("up"):
        key, count = "volumeup", max(1, steps)
    elif action.startswith("down"):
        key, count = "volumedown", max(1, steps)
    elif action.startswith("mute"):
        key, count = "volumemute", 1
    else:
        return "action 'up', 'down' ya 'mute' hona chahiye."
    for _ in range(count):
        pyautogui.press(key)
    return f"Volume {action} kar diya."


@tool("Sets screen brightness to a percentage between 0 and 100.")
def set_brightness(level: int) -> str:
    try:
        import screen_brightness_control as sbc
    except Exception as exc:  # noqa: BLE001
        return f"screen-brightness-control install karein: {exc}"
    try:
        value = max(0, min(100, int(level)))
        sbc.set_brightness(value)
        return f"Brightness {value}% kar di."
    except Exception as exc:  # noqa: BLE001
        return f"Brightness set nahi ho saki: {exc}"


@tool("Types the given text into the currently focused window. Supports Roman Urdu / Unicode text.")
def type_text(text: str) -> str:
    try:
        import pyautogui
    except Exception as exc:  # noqa: BLE001
        return f"pyautogui install karein: {exc}"
    try:
        import pyperclip

        old = pyperclip.paste()
        pyperclip.copy(text)
        time.sleep(0.2)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.2)
        pyperclip.copy(old)
        return "Text type kar diya."
    except Exception:
        try:
            pyautogui.write(text, interval=0.02)
            return "Text type kar diya."
        except Exception as exc:  # noqa: BLE001
            return f"Text type nahi ho saka: {exc}"


@tool("Presses a single keyboard key, e.g. enter, esc, tab, space, win, f5, volumeup.")
def press_key(key: str) -> str:
    try:
        import pyautogui

        pyautogui.press(key.strip().lower())
        return f"{key} press kar diya."
    except Exception as exc:  # noqa: BLE001
        return f"Key press nahi ho saki: {exc}"


@tool("Presses a keyboard shortcut. Pass the keys separated by '+', e.g. 'ctrl+c' or 'alt+tab'.")
def hotkey(keys: str) -> str:
    try:
        import pyautogui

        combo = [k.strip().lower() for k in keys.replace(" ", "").split("+") if k.strip()]
        pyautogui.hotkey(*combo)
        return f"Shortcut {keys} chalaya."
    except Exception as exc:  # noqa: BLE001
        return f"Shortcut nahi chala: {exc}"


@tool("Copies the given text to the system clipboard.")
def set_clipboard(text: str) -> str:
    try:
        import pyperclip

        pyperclip.copy(text)
        return "Clipboard mein copy kar diya."
    except Exception as exc:  # noqa: BLE001
        return f"Clipboard set nahi hua: {exc}"


@tool("Reads and returns the current system clipboard text.")
def get_clipboard() -> str:
    try:
        import pyperclip

        return pyperclip.paste() or "(clipboard khali hai)"
    except Exception as exc:  # noqa: BLE001
        return f"Clipboard read nahi hua: {exc}"


@tool("Takes a screenshot and saves it to the Desktop. Returns the saved path.")
def take_screenshot() -> str:
    try:
        import pyautogui

        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        os.makedirs(desktop, exist_ok=True)
        path = os.path.join(desktop, f"jarvis_screenshot_{int(time.time())}.png")
        pyautogui.screenshot().save(path)
        return f"Screenshot save ho gaya: {path}"
    except Exception as exc:  # noqa: BLE001
        return f"Screenshot nahi liya ja saka: {exc}"


@tool("Returns PC status: battery, CPU, memory and uptime.")
def system_status() -> str:
    try:
        import psutil

        parts = []
        battery = psutil.sensors_battery()
        if battery:
            parts.append(f"battery {round(battery.percent)}%")
        parts.append(f"CPU {psutil.cpu_percent(interval=0.5)}%")
        parts.append(f"RAM {psutil.virtual_memory().percent}% used")
        return "System status: " + ", ".join(parts) + "."
    except Exception as exc:  # noqa: BLE001
        return f"System status nahi mila: {exc}"


# -------------------------------- Web agent --------------------------------- #
@tool("Searches Google in the browser for the given query.")
def web_search(query: str) -> str:
    webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(query))
    return f"Google par '{query}' search kar raha hoon."


@tool("Opens any website URL in the default browser.")
def open_url(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    webbrowser.open(url)
    return f"Website khol di: {url}"


@tool("Opens YouTube search results for a query (useful to play a song or video).")
def youtube_search(query: str) -> str:
    webbrowser.open("https://www.youtube.com/results?search_query=" + urllib.parse.quote(query))
    return f"YouTube par '{query}' khol raha hoon."


@tool("Gets current weather for a city. Returns temperature and condition.")
def get_weather(city: str = "") -> str:
    city = (city or DEFAULT_CITY).strip()
    try:
        import requests

        response = requests.get(f"https://wttr.in/{urllib.parse.quote(city)}?format=j1", timeout=10)
        current = response.json()["current_condition"][0]
        temp = current["temp_C"]
        desc = current["weatherDesc"][0]["value"]
        feels = current.get("FeelsLikeC", temp)
        return f"{city} mein temperature {temp}°C hai, mausam {desc} aur feels like {feels}°C."
    except Exception as exc:  # noqa: BLE001
        return f"Mausam ki jankari nahi mil saki: {exc}"


@tool("Gets the latest news headlines. Optionally pass a topic and a country code like IN, US, PK.")
def get_news(topic: str = "", country: str = "") -> str:
    country = (country or DEFAULT_COUNTRY).upper()
    try:
        import requests

        if topic:
            url = (
                "https://news.google.com/rss/search?q="
                + urllib.parse.quote(topic)
                + f"&hl=en-{country}&gl={country}&ceid={country}:en"
            )
        else:
            url = f"https://news.google.com/rss?hl=en-{country}&gl={country}&ceid={country}:en"
        response = requests.get(url, timeout=10)
        root = ET.fromstring(response.content)
        titles = [item.findtext("title") for item in root.iter("item") if item.findtext("title")]
        if not titles:
            return "Koi news headline nahi mili."
        return "Top headlines: " + " | ".join(titles[:6])
    except Exception as exc:  # noqa: BLE001
        return f"News nahi mil saki: {exc}"


@tool("Gives a short Wikipedia summary of a topic.")
def wiki_summary(query: str) -> str:
    try:
        import wikipedia

        return wikipedia.summary(query, sentences=2)
    except Exception as exc:  # noqa: BLE001
        return f"Wikipedia par result nahi mila: {exc}"


# ---------------------------- Productivity agent ---------------------------- #
_NOTES_FILE = DATA_DIR / "notes.json"
_TODOS_FILE = DATA_DIR / "todos.json"


def _load_json(path: Path, default):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def _save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


@tool("Returns the current date and time.")
def get_datetime() -> str:
    now = datetime.datetime.now()
    return now.strftime("Aaj %A, %d %B %Y hai aur waqt %I:%M %p hai.")


@tool("Saves a new text note.")
def add_note(text: str) -> str:
    notes = _load_json(_NOTES_FILE, [])
    notes.append({"text": text, "time": datetime.datetime.now().isoformat(timespec="seconds")})
    _save_json(_NOTES_FILE, notes)
    return f"Note save kar liya. Total notes: {len(notes)}."


@tool("Lists all saved notes.")
def read_notes() -> str:
    notes = _load_json(_NOTES_FILE, [])
    if not notes:
        return "Abhi koi note saved nahi hai."
    return "Aap ke notes: " + " | ".join(f"{i + 1}. {n['text']}" for i, n in enumerate(notes[-15:]))


@tool("Deletes all saved notes.")
def clear_notes() -> str:
    _save_json(_NOTES_FILE, [])
    return "Saare notes delete kar diye."


@tool("Adds a task to the to-do list.")
def add_todo(task: str) -> str:
    todos = _load_json(_TODOS_FILE, [])
    todos.append({"task": task, "done": False})
    _save_json(_TODOS_FILE, todos)
    return f"Task add ho gaya: '{task}'."


@tool("Lists all to-do tasks with their status.")
def list_todos() -> str:
    todos = _load_json(_TODOS_FILE, [])
    if not todos:
        return "To-do list khali hai."
    return "To-do list: " + " | ".join(
        f"{i + 1}. [{'x' if t.get('done') else ' '}] {t['task']}" for i, t in enumerate(todos)
    )


@tool("Marks a to-do task as completed by its number (1-based).")
def complete_todo(index: int) -> str:
    todos = _load_json(_TODOS_FILE, [])
    if not (1 <= int(index) <= len(todos)):
        return f"Task number {index} mojood nahi."
    todos[int(index) - 1]["done"] = True
    _save_json(_TODOS_FILE, todos)
    return f"Task {index} complete mark kar diya."


@tool("Deletes all to-do tasks.")
def clear_todos() -> str:
    _save_json(_TODOS_FILE, [])
    return "To-do list clear kar di."


def _fire_reminder(message: str) -> None:
    print(f"\n[Reminder]: {message}")
    try:
        speak(f"Reminder: {message}")
    except Exception:
        pass


@tool("Sets a reminder after a number of minutes from now.")
def set_reminder(text: str, minutes: float = 1) -> str:
    seconds = max(1.0, float(minutes) * 60.0)
    threading.Timer(seconds, _fire_reminder, args=(text,)).start()
    return f"Reminder set: '{text}' — {minutes} minute baad yaad dilaunga."


@tool("Sets a timer for a number of seconds, with an optional label.")
def set_timer(seconds: int, label: str = "Timer") -> str:
    seconds = max(1, int(seconds))
    threading.Timer(seconds, _fire_reminder, args=(f"{label} complete!",)).start()
    return f"Timer {seconds} seconds ka set kar diya."


# ------------------------------ File agent ---------------------------------- #
def _expand(path: str) -> Path:
    return Path(os.path.expanduser(os.path.expandvars(path))).resolve()


@tool("Lists files and folders inside a directory. Defaults to the current folder.")
def list_files(path: str = ".") -> str:
    try:
        folder = _expand(path)
        entries = sorted(folder.iterdir())
        if not entries:
            return f"{folder} khali hai."
        names = [f"[DIR] {e.name}" if e.is_dir() else e.name for e in entries[:60]]
        return f"{folder} mein {len(entries)} items: " + " | ".join(names)
    except Exception as exc:  # noqa: BLE001
        return f"Folder list nahi ho saka: {exc}"


@tool("Reads and returns the text content of a file.")
def read_file(path: str) -> str:
    try:
        text = _expand(path).read_text(encoding="utf-8", errors="replace")
        return text[:5000] + ("..." if len(text) > 5000 else "")
    except Exception as exc:  # noqa: BLE001
        return f"File read nahi ho saki: {exc}"


@tool("Writes text to a file, creating it (and parent folders) if needed. Overwrites existing content.")
def write_file(path: str, content: str) -> str:
    try:
        file = _expand(path)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        return f"File save ho gayi: {file}"
    except Exception as exc:  # noqa: BLE001
        return f"File save nahi ho saki: {exc}"


@tool("Appends text to the end of a file, creating it if needed.")
def append_file(path: str, content: str) -> str:
    try:
        file = _expand(path)
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("a", encoding="utf-8") as handle:
            handle.write(content)
        return f"Text append kar diya: {file}"
    except Exception as exc:  # noqa: BLE001
        return f"Append nahi ho saka: {exc}"


@tool("Creates a new folder (including parent folders).")
def create_folder(path: str) -> str:
    try:
        folder = _expand(path)
        folder.mkdir(parents=True, exist_ok=True)
        return f"Folder ban gaya: {folder}"
    except Exception as exc:  # noqa: BLE001
        return f"Folder nahi ban saka: {exc}"


@tool("Deletes a file or folder (moves it to the Recycle Bin when possible).")
def delete_path(path: str) -> str:
    try:
        target = _expand(path)
        if not target.exists():
            return f"Path mojood nahi: {target}"
        try:
            import send2trash

            send2trash.send2trash(str(target))
            return f"Recycle Bin mein bhej diya: {target}"
        except Exception:
            shutil.rmtree(target) if target.is_dir() else target.unlink()
            return f"Delete kar diya: {target}"
    except Exception as exc:  # noqa: BLE001
        return f"Delete nahi ho saka: {exc}"


@tool("Searches for files or folders by name under a starting folder. Returns matching paths.")
def search_files(name: str, start_path: str = "~") -> str:
    try:
        start = _expand(start_path)
        matches = []
        for root, dirs, files in os.walk(start):
            for item in dirs + files:
                if name.lower() in item.lower():
                    matches.append(str(Path(root) / item))
                    if len(matches) >= 25:
                        return "Matches: " + " | ".join(matches)
        return ("Matches: " + " | ".join(matches)) if matches else f"'{name}' ke naam se kuch nahi mila."
    except Exception as exc:  # noqa: BLE001
        return f"Search fail ho gaya: {exc}"


@tool("Copies a file or folder from source to destination.")
def copy_path(source: str, destination: str) -> str:
    try:
        src, dst = _expand(source), _expand(destination)
        if src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        return f"Copy ho gaya: {src} -> {dst}"
    except Exception as exc:  # noqa: BLE001
        return f"Copy fail: {exc}"


@tool("Moves or renames a file or folder.")
def move_path(source: str, destination: str) -> str:
    try:
        src, dst = _expand(source), _expand(destination)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return f"Move ho gaya: {src} -> {dst}"
    except Exception as exc:  # noqa: BLE001
        return f"Move fail: {exc}"


# -------------------------- Communication agent ----------------------------- #
def _clean_number(number: str) -> str:
    return "".join(ch for ch in number if ch.isdigit())


@tool("Opens WhatsApp Web to send a message to a phone number (include country code, digits only preferred).")
def send_whatsapp(phone_number: str, message: str) -> str:
    number = _clean_number(phone_number)
    if not number:
        return "Sahi phone number batayein (country code ke sath)."
    webbrowser.open(f"https://wa.me/{number}?text={urllib.parse.quote(message)}")
    return "WhatsApp window khol di, message bhejne ke liye send dabayein."


@tool("Sends an email using the SMTP settings in .env. Requires SMTP_USER and SMTP_PASSWORD.")
def send_email(to: str, subject: str, body: str) -> str:
    user = settings.smtp_user
    password = settings.smtp_password
    host = settings.smtp_host or "smtp.gmail.com"
    port = settings.smtp_port or 587
    if not (user and password):
        return "Email set nahi hai. .env mein SMTP_USER aur SMTP_PASSWORD daalein."
    try:
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = user
        msg["To"] = to
        with smtplib.SMTP(host, port, timeout=20) as server:
            server.starttls()
            server.login(user, password)
            server.sendmail(user, [to], msg.as_string())
        return f"Email {to} ko bhej diya."
    except Exception as exc:  # noqa: BLE001
        return f"Email bhejne mein masla hua: {exc}"


# ------------------------------ Media agent --------------------------------- #
@tool("Controls media playback. action is 'playpause', 'next', 'previous', 'stop' or 'mute'.")
def media_control(action: str) -> str:
    try:
        import pyautogui
    except Exception as exc:  # noqa: BLE001
        return f"pyautogui install karein: {exc}"
    keymap = {
        "playpause": "playpause", "play": "playpause", "pause": "playpause",
        "next": "nexttrack", "nexttrack": "nexttrack", "previous": "prevtrack",
        "prev": "prevtrack", "prevtrack": "prevtrack", "stop": "stop", "mute": "volumemute",
    }
    key = keymap.get(action.lower().strip())
    if not key:
        return "action 'playpause', 'next', 'previous', 'stop' ya 'mute' hona chahiye."
    try:
        pyautogui.press(key)
        return f"Media: {action} chalaya."
    except Exception as exc:  # noqa: BLE001
        return f"Media control fail: {exc}"


@tool("Plays a song or video by opening its YouTube search results.")
def play_song(query: str) -> str:
    webbrowser.open("https://www.youtube.com/results?search_query=" + urllib.parse.quote(query))
    return f"YouTube par '{query}' play kar raha hoon."


# ------------------------------ Memory agent -------------------------------- #
_MEMORY_FILE = DATA_DIR / "memory.json"


@tool("Remembers a fact about the user or anything they want you to recall later.")
def remember(fact: str) -> str:
    items = _load_json(_MEMORY_FILE, [])
    items.append({"fact": fact, "time": datetime.datetime.now().isoformat(timespec="seconds")})
    _save_json(_MEMORY_FILE, items)
    return f"Yaad rakh liya: '{fact}'."


@tool("Recalls saved memories. Optionally pass a keyword to filter them.")
def recall(query: str = "") -> str:
    items = _load_json(_MEMORY_FILE, [])
    if query:
        items = [m for m in items if query.lower() in m["fact"].lower()]
    if not items:
        return "Is baare mein kuch yaad nahi hai."
    return "Mujhe ye yaad hai: " + " | ".join(m["fact"] for m in items[-20:])


@tool("Forgets a saved memory by its number (1-based).")
def forget(index: int) -> str:
    items = _load_json(_MEMORY_FILE, [])
    if not (1 <= int(index) <= len(items)):
        return f"Memory number {index} mojood nahi."
    removed = items.pop(int(index) - 1)
    _save_json(_MEMORY_FILE, items)
    return f"Bhula diya: '{removed['fact']}'"


@tool("Lists every saved memory with numbers.")
def list_memory() -> str:
    items = _load_json(_MEMORY_FILE, [])
    if not items:
        return "Abhi koi memory saved nahi hai."
    return "Memories: " + " | ".join(f"{i + 1}. {m['fact']}" for i, m in enumerate(items))


# --------------------------- Lead Generation agent -------------------------- #
LEAD_HINT = (
    "Lead Generation: business leads dhoondna, website se email/phone scrape karna, "
    "CRM mein save karna, score/qualify karna, Excel/CSV export, cloud sync, "
    "aur WhatsApp / Email outreach."
)


@tool("Lead Generation AI agent. Use for: finding business leads by niche+city, scraping emails/phones, saving to CRM, scoring/qualifying, exporting Excel/CSV, syncing to cloud, and WhatsApp or email outreach. Pass the user's full request.")
def lead_agent_task(request: str) -> str:
    agent = get_lead_agent()
    if agent is None:
        return "Lead agent load nahi hua. `pip install -r requirements.txt` chalayein (pandas zaroori hai)."
    try:
        return agent.run(request)
    except Exception as exc:  # noqa: BLE001
        return f"Lead agent error: {exc}"


LEAD_KEYWORDS = (
    "lead", "leads", "prospect", "scrape", "enrich", "outreach", "cold email",
    "crm", "export leads", "sync cloud", "cloud sync", "supabase", "webhook",
    "qualify", "find businesses", "find clients", "business leads",
)


def is_lead_task(query: str) -> bool:
    return any(keyword in query for keyword in LEAD_KEYWORDS)


# =========================================================================== #
# 5. AI BRAIN (provider-aware multi-step agent router)
# =========================================================================== #
SYSTEM_PROMPT = """You are {name}, an advanced personal AI assistant running on the user's Windows PC.
You control the computer through tools (agents). You can open apps, manage files, browse the web,
get weather/news, send email/WhatsApp, manage notes and reminders, play media, find business leads,
and more.

Rules:
- When the user asks you to DO something on the computer, call the right tool instead of just describing it.
- For lead generation (finding businesses/clients, scraping contacts, CRM, export, cloud sync, outreach)
  use the `lead_agent_task` tool with the user's full request.
- Only say something was done if a tool actually returned success.
- If a required detail is missing (phone number, file path, recipient, etc.), ask a short question.
- Be careful with destructive actions (delete, shutdown, restart): do them only when clearly asked.
- Reply in a natural mix of Roman Urdu and English, max 2-3 short sentences, because replies are spoken aloud.
- Today is {date}. The user's name is {user}.

Available agents/tools are provided separately. Pick the best tool(s) for the request."""


class Brain:
    def __init__(self, on_tool: Callable[[str, Dict, str], None] | None = None):
        self.on_tool = on_tool
        self.openai_history: List[Dict[str, Any]] = []
        self.anthropic_history: List[Dict[str, Any]] = []

    def _system(self) -> str:
        today = datetime.datetime.now().strftime("%A, %d %B %Y, %I:%M %p")
        return SYSTEM_PROMPT.format(name=ASSISTANT_NAME, user=USER_NAME, date=today)

    def _provider(self) -> str:
        return (settings.ai_provider or "openai").strip().lower()

    def reset(self) -> None:
        self.openai_history = []
        self.anthropic_history = []

    # ------------------------------------------------------------------ #
    def respond(self, user_text: str) -> str:
        user_text = (user_text or "").strip()
        if not user_text:
            return ""
        if self._provider() in ("claude", "anthropic"):
            return self._respond_anthropic(user_text)
        return self._respond_openai(user_text)

    # ------------------------------------------------------------------ #
    def _respond_openai(self, user_text: str) -> str:
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": self._system()},
            *self.openai_history[-12:],
            {"role": "user", "content": user_text},
        ]
        for _ in range(MAX_AGENT_STEPS):
            try:
                res = call_openai_chat(messages=messages, tools=openai_tools(), max_tokens=500)
            except Exception as exc:  # noqa: BLE001
                print(f"[Brain] OpenAI error: {exc}")
                return self._offline(user_text)

            if not res["tool_calls"]:
                reply = res["content"] or "Ho gaya."
                self.openai_history.extend(
                    [{"role": "user", "content": user_text},
                     {"role": "assistant", "content": reply}]
                )
                del self.openai_history[:-24]
                return reply

            messages.append(
                {
                    "role": "assistant",
                    "content": res["content"] or None,
                    "tool_calls": res["raw_tool_calls"],
                }
            )
            for call in res["tool_calls"]:
                args = _parse_args(call["arguments"])
                print(f"[Agent] {call['name']}({args})")
                result = run_tool(call["name"], args)
                if self.on_tool:
                    try:
                        self.on_tool(call["name"], args, result)
                    except Exception:
                        pass
                messages.append(
                    {"role": "tool", "tool_call_id": call["id"], "content": result[:4000]}
                )
        return "Maaf kijiye, kaam mukammal nahi ho saka. Dobara koshish karein."

    # ------------------------------------------------------------------ #
    def _respond_anthropic(self, user_text: str) -> str:
        messages: List[Dict[str, Any]] = [
            *self.anthropic_history[-12:],
            {"role": "user", "content": user_text},
        ]
        for _ in range(MAX_AGENT_STEPS):
            try:
                res = call_anthropic_chat(
                    messages=messages,
                    system_prompt=self._system(),
                    tools=anthropic_tools(),
                    max_tokens=800,
                )
            except Exception as exc:  # noqa: BLE001
                print(f"[Brain] Claude error: {exc}")
                return self._offline(user_text)

            if not res["tool_calls"]:
                reply = res["content"] or "Ho gaya."
                self.anthropic_history.extend(
                    [{"role": "user", "content": user_text},
                     {"role": "assistant", "content": reply}]
                )
                del self.anthropic_history[:-24]
                return reply

            messages.append({"role": "assistant", "content": res["raw_blocks"]})
            tool_results = []
            for call in res["tool_calls"]:
                args = _parse_args(call["arguments"])
                print(f"[Agent] {call['name']}({args})")
                result = run_tool(call["name"], args)
                if self.on_tool:
                    try:
                        self.on_tool(call["name"], args, result)
                    except Exception:
                        pass
                tool_results.append(
                    {"type": "tool_result", "tool_use_id": call["id"], "content": result[:4000]}
                )
            messages.append({"role": "user", "content": tool_results})
        return "Maaf kijiye, kaam mukammal nahi ho saka. Dobara koshish karein."

    # ------------------------------------------------------------------ #
    def _offline(self, text: str) -> str:
        t = text.lower()
        result = None
        if any(w in t for w in ("weather", "mausam", "temperature")):
            city = DEFAULT_CITY
            for prefix in ("weather in", "mausam in", "temperature in"):
                if prefix in t:
                    city = t.split(prefix, 1)[1].strip() or city
            result = run_tool("get_weather", {"city": city})
        elif "news" in t or "khabar" in t:
            result = run_tool("get_news", {})
        elif "screenshot" in t:
            result = run_tool("take_screenshot", {})
        elif "time" in t or "waqt" in t:
            result = run_tool("get_datetime", {})
        elif "youtube" in t:
            query = t.replace("youtube", "").replace("open", "").replace("play", "").strip()
            result = run_tool("youtube_search", {"query": query or "trending"})
        elif "google" in t:
            result = run_tool("web_search", {"query": t})
        elif "wikipedia" in t:
            query = t.replace("wikipedia", "").replace("search", "").strip()
            result = run_tool("wiki_summary", {"query": query})
        elif "note" in t and any(w in t for w in ("list", "read", "show")):
            result = run_tool("read_notes", {})
        elif "todo" in t or "task" in t:
            result = run_tool("list_todos", {})
        if result:
            return result
        return (
            "Maaf kijiye, abhi AI brain offline hai. "
            "OPENAI_API_KEY / ANTHROPIC_API_KEY set karein ya internet check karein."
        )


# --------------------------------------------------------------------------- #
# Lazily-created singletons + unified query handler
# --------------------------------------------------------------------------- #
_BRAIN: Brain | None = None
_LEAD_AGENT = None


def get_brain() -> Brain:
    global _BRAIN
    if _BRAIN is None:
        _BRAIN = Brain()
    return _BRAIN


def get_lead_agent():
    global _LEAD_AGENT
    if _LEAD_AGENT is None and LeadGenAgent is not None:
        try:
            _LEAD_AGENT = LeadGenAgent()
        except Exception as exc:  # noqa: BLE001
            print(f"[LeadAgent] init error: {exc}")
            _LEAD_AGENT = None
    return _LEAD_AGENT


def answer_query(text: str) -> str:
    """Single entry point used by both console and GUI."""
    text = (text or "").strip()
    if not text:
        return ""
    low = text.lower()

    # Provider switching
    if "switch to claude" in low or "use claude" in low:
        settings.ai_provider = "anthropic"
        return f"AI brain Claude par switch kar diya ({settings.anthropic_model})."
    if "switch to chatgpt" in low or "switch to openai" in low or "use openai" in low:
        settings.ai_provider = "openai"
        return f"AI brain ChatGPT par switch kar diya ({settings.openai_model})."

    # Lead-generation requests go straight to the dedicated Lead Agent
    if is_lead_task(low):
        agent = get_lead_agent()
        if agent is None:
            return "Lead agent load nahi hua. `pip install -r requirements.txt` chalayein (pandas zaroori hai)."
        return agent.run(text)

    return get_brain().respond(text)


# =========================================================================== #
# 6. CONSOLE MODE
# =========================================================================== #
EXIT_WORDS = {"exit", "quit", "goodbye", "good bye", "band karo", "so jao", "shutdown assistant"}


def _strip_wake_word(text: str) -> str:
    if not USE_WAKE_WORD:
        return text
    if WAKE_WORD not in text:
        return ""
    return text.split(WAKE_WORD, 1)[1].strip(" ,.!")


def run_console() -> None:
    speak(
        f"System online. {ASSISTANT_NAME} initialized "
        f"(AI: {settings.ai_provider}). How can I help you today?"
    )
    use_voice = has_microphone()
    if not use_voice:
        print("\n[!] Koi microphone nahi mila. Text mode: command type karein (ya 'exit').\n")

    while True:
        if use_voice:
            query = _strip_wake_word(listen())
        else:
            try:
                query = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
        if not query:
            continue
        if query in EXIT_WORDS or query.startswith(("exit", "quit")):
            speak("Shutting down. Goodbye!")
            break
        if "text mode" in query:
            use_voice = False
            speak("Text mode activate kar diya.")
            continue
        if "voice mode" in query:
            use_voice = has_microphone()
            speak("Voice mode activate kar diya." if use_voice else "Microphone nahi mila.")
            continue
        if any(w in query for w in ("naya baat", "reset", "clear history", "nayi baat")):
            get_brain().reset()
            speak("Naya conversation shuru.")
            continue
        reply = answer_query(query)
        if reply:
            speak(reply)


# =========================================================================== #
# 7. DESKTOP GUI (CustomTkinter)
# =========================================================================== #
class JarvisGUI(ctk.CTk if ctk is not None else object):  # type: ignore[misc]
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.title(f"Ultimate {ASSISTANT_NAME}")
        self.geometry("940x700")
        self.minsize(720, 520)

        self.busy = False
        self.auto_listening = False
        self.mic_available = has_microphone()

        self._build_ui()
        self._append("System", f"{ASSISTANT_NAME} online. AI: {settings.ai_provider}. Aap kya karna chahte hain?")
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, corner_radius=0)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            header, text=f"  {ASSISTANT_NAME.upper()}",
            font=ctk.CTkFont(size=22, weight="bold"),
        ).grid(row=0, column=0, padx=(12, 8), pady=12, sticky="w")
        self.status = ctk.CTkLabel(header, text="Ready", text_color="#7CFC00", anchor="e")
        self.status.grid(row=0, column=1, padx=(0, 16), sticky="e")

        self.chat = ctk.CTkTextbox(self, wrap="word", font=ctk.CTkFont(size=14))
        self.chat.grid(row=1, column=0, padx=14, pady=(12, 8), sticky="nsew")
        self.chat.configure(state="disabled")

        bottom = ctk.CTkFrame(self, corner_radius=0)
        bottom.grid(row=2, column=0, sticky="ew")
        bottom.grid_columnconfigure(0, weight=1)
        self.entry = ctk.CTkEntry(bottom, placeholder_text="Type a command... (ya mic dabayein)", height=42)
        self.entry.grid(row=0, column=0, padx=(14, 8), pady=(0, 6), sticky="ew")
        self.entry.bind("<Return>", lambda _e: self.send())

        self.mic_btn = ctk.CTkButton(bottom, text="\U0001F3A4 Mic", width=90, height=42, command=self.mic)
        self.mic_btn.grid(row=0, column=1, padx=4, pady=(0, 6))
        if not self.mic_available:
            self.mic_btn.configure(state="disabled")

        ctk.CTkButton(bottom, text="Send", width=90, height=42, command=self.send).grid(
            row=0, column=2, padx=(4, 14), pady=(0, 6)
        )

        controls = ctk.CTkFrame(bottom, fg_color="transparent")
        controls.grid(row=1, column=0, columnspan=3, padx=14, pady=(0, 10), sticky="ew")
        self.auto_switch = ctk.CTkSwitch(controls, text="Always listen (wake word)", command=self._toggle_auto)
        self.auto_switch.grid(row=0, column=0, sticky="w")
        if not self.mic_available:
            self.auto_switch.configure(state="disabled")
        ctk.CTkLabel(controls, text=f"Wake word: '{WAKE_WORD}'", text_color="gray").grid(
            row=0, column=1, padx=16, sticky="w"
        )

    # -- thread-safe helpers --
    def _append(self, who: str, text: str) -> None:
        self.chat.configure(state="normal")
        prefix = f"\n{who}: " if who != "System" else f"\n[{who}] "
        self.chat.insert("end", prefix + text + "\n")
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def _status(self, text: str, color: str = "#7CFC00") -> None:
        self.status.configure(text=text, text_color=color)

    def _after(self, fn, *args) -> None:
        self.after(0, lambda: fn(*args))

    def _idle(self) -> None:
        self.busy = False
        self._status("Ready")

    def _reset_busy(self) -> None:
        self.busy = False

    # -- actions --
    def send(self) -> None:
        text = self.entry.get().strip()
        if not text or self.busy:
            return
        self.entry.delete(0, "end")
        self.busy = True
        self._append("You", text)
        self._status("Thinking...", "#FFD700")
        threading.Thread(target=self._respond, args=(text,), daemon=True).start()

    def mic(self) -> None:
        if self.busy or not self.mic_available:
            return
        self.busy = True
        self._status("Listening...", "#00BFFF")
        threading.Thread(target=self._listen_once, daemon=True).start()

    def _listen_once(self) -> None:
        query = listen(timeout=8, phrase_time_limit=8)
        if not query:
            self._after(self._status, "Ready")
            self._after(self._reset_busy)
            return
        self._after(self._append, "You", query)
        self._after(self._status, "Thinking...", "#FFD700")
        self._respond(query)

    def _respond(self, text: str) -> None:
        try:
            reply = answer_query(text)
        except Exception as exc:  # noqa: BLE001
            reply = f"Error: {exc}"
        reply = reply or "Ho gaya."
        self._after(self._append, ASSISTANT_NAME, reply)
        self._after(self._status, "Speaking...", "#FFA07A")
        speak(reply)
        self._after(self._idle)

    def _toggle_auto(self) -> None:
        self.auto_listening = bool(self.auto_switch.get())
        if self.auto_listening:
            self._status("Auto-listening...", "#00BFFF")
            threading.Thread(target=self._auto_worker, daemon=True).start()

    def _auto_worker(self) -> None:
        while self.auto_listening:
            if not self.busy:
                query = listen(timeout=6, phrase_time_limit=8)
                if query:
                    if USE_WAKE_WORD:
                        if WAKE_WORD not in query:
                            continue
                        query = query.split(WAKE_WORD, 1)[1].strip(" ,.!")
                    if not query:
                        continue
                    self.busy = True
                    self._after(self._append, "You", query)
                    self._after(self._status, "Thinking...", "#FFD700")
                    self._respond(query)
            time.sleep(0.2)
        self._after(self._status, "Ready")

    def _on_close(self) -> None:
        self.auto_listening = False
        self.destroy()


# =========================================================================== #
# 8. ENTRY POINT
# =========================================================================== #
def main() -> None:
    parser = argparse.ArgumentParser(description="Ultimate JARVIS + Lead Generation Agent")
    parser.add_argument("--console", action="store_true", help="console/voice mode (no GUI)")
    parser.add_argument("--text", action="store_true", help="force text mode in console")
    args = parser.parse_args()

    if args.console or ctk is None:
        if ctk is None and not args.console:
            print("[!] CustomTkinter nahi mila — console mode mein chal raha hoon.")
        run_console()
    else:
        JarvisGUI().mainloop()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nBye!")
