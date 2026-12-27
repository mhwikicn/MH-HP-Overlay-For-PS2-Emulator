import os
import re
import sys
import time
import hashlib

import pymem
import win32gui
import yaml
import signal
import ctypes
import logging
from art import tprint
from struct import unpack
from colorama import Fore
from typing import TypedDict
from functools import lru_cache
from logging.handlers import RotatingFileHandler

green = Fore.GREEN
yellow = Fore.YELLOW
red = Fore.RED
reset = Fore.RESET

max_monsters = 10
max_status = 8


def clear_screen():
    if os.name == "posix":
        os.system("clear")
    else:
        os.system("cls")


def read_int(process_handle, address, length=2):
    return int.from_bytes(pymem.memory.read_bytes(process_handle, address, length), 'little')


def read_float(process_handle, address, length=4):
    return unpack('<f', pymem.memory.read_bytes(process_handle, address, length))[0]


def read_string(process_handle, address, length=10):
    data = pymem.memory.read_bytes(process_handle, address, length)
    null_pos = data.find(b'\0')
    if null_pos != -1:
        data = data[:null_pos]
    return data.decode('ascii', errors='ignore')


def rgba_int(rgb_int, alpha=100):
    return f"rgba{rgb_int // 256 // 256 % 256, rgb_int // 256 % 256, rgb_int % 256, alpha / 100}"


def absolute_path(path: str = ""):
    return os.path.abspath(path).replace("\\modules", "")


def end():
    time.sleep(8)
    sys.exit()


def prevent_keyboard_exit_error():
    def handler(signum, frame):
        sys.exit()

    return signal.signal(signal.SIGINT, handler)


class TextColor:
    @staticmethod
    def green(text):
        return f"{green}{text}{reset}"

    @staticmethod
    def yellow(text):
        return f"{yellow}{text}{reset}"

    @staticmethod
    def red(text):
        return f"{red}{text}{reset}"


def header():
    tprint("MH HP Overlay\n", font="tarty1")
    exit_hotkey = TextColor.yellow("Ctrl + C")
    print(f"Exit with {exit_hotkey} or close the application.\n")


def set_initial_pointer(process_handle, base_address, pointer):
    for game_id, data in pointer.items():
        if game_id in read_string(process_handle, base_address + data["game_id_pointer"]):
            return data["hp_pointer"]


def detect_game(pid, base_address, game_pointers):
    process_handle = pymem.process.open(pid)
    for game, pointer in game_pointers.items():
        hp_pointer = set_initial_pointer(process_handle, base_address, pointer)
        if hp_pointer:
            return game, hp_pointer
    return None, None


def memory_signature(pid, base_address, hp_pointer=None):
    process_handle = pymem.process.open(pid)
    kernel_digest = hashlib.sha1(
        pymem.memory.read_bytes(process_handle, base_address, 0x40000)
    ).digest()
    game_digest = None
    if hp_pointer:
        start = max(0, hp_pointer - 0x8000)
        game_digest = hashlib.sha1(
            pymem.memory.read_bytes(process_handle, base_address + start, 0x40000)
        ).digest()
    return kernel_digest, game_digest


def window_area(win):
    try:
        rect = win32gui.GetWindowRect(int(str(win.id), 0))
        return max(0, rect[2] - rect[0]) * max(0, rect[3] - rect[1])
    except Exception:
        return 0


APP_TITLE_PATTERN = re.compile(r"^pcsx2\b", re.IGNORECASE)
NON_GAME_TITLE_PATTERN = re.compile(r"\b(log|debugger|console)\b", re.IGNORECASE)
GAME_TITLE_PATTERNS = {
    "MH2": re.compile(r"monster hunter 2|モンスターハンター2", re.IGNORECASE),
    "MHG": re.compile(r"monster hunter g|モンスターハンターg", re.IGNORECASE),
    "MH": re.compile(r"monster hunter|モンスターハンター", re.IGNORECASE),
}


def _title_matches_game(title, game):
    pattern = GAME_TITLE_PATTERNS.get(game)
    return bool(pattern and title and pattern.search(title))


def is_game_window_title(title, game=None):
    title = (title or "").strip()
    if not title:
        return False
    if _title_matches_game(title, game):
        return True
    if APP_TITLE_PATTERN.match(title):
        return False
    if NON_GAME_TITLE_PATTERN.search(title):
        return False
    return True


def pick_game_window(windows, game=None):
    if not windows:
        return None

    valid = []
    for win in windows:
        try:
            if is_game_window_title(win.title, game):
                valid.append(win)
        except Exception:
            continue
    if not valid:
        valid = list(windows)

    if game:
        matched = []
        for win in valid:
            try:
                if _title_matches_game((win.title or "").strip(), game):
                    matched.append(win)
            except Exception:
                continue
        if matched:
            return max(matched, key=window_area)

    return max(valid, key=window_area)


def is_foreground_window(win):
    try:
        return win32gui.GetForegroundWindow() == int(str(win.id), 0)
    except Exception:
        return False


def find_pcsx2_windows(ahk):
    def is_pcsx2(win):
        try:
            return "pcsx2" in (win.process_name or "").lower()
        except Exception:
            return False

    try:
        windows = ahk.find_windows(func=is_pcsx2)
    except Exception:
        return {}

    result = {}
    for win in windows:
        try:
            pid = win.pid
        except Exception:
            continue
        result.setdefault(pid, []).append(win)
    return result


def get_crown(size, crowns, enable):
    if not enable or not size:
        return ""

    g = crowns.get("g")
    s = crowns.get("s")
    m = crowns.get("m")

    if g is not None and size >= g:
        return " Gold"
    if s is not None and size >= s:
        return " Silver"
    if m is not None and size <= m:
        return " Mini"

    return ""


class PassiveTimer:
    def __init__(self):
        self.end_time = None

    def start(self, duration: int):
        self.end_time = time.monotonic() + duration

    @property
    def end(self):
        return time.monotonic() > self.end_time


class Option(TypedDict):
    type: str
    msg: str


class Translator:
    def __init__(self, language="en_US", path="locales"):
        self.language = language
        self.path = path
        self.translations = {}
        self.load_translations()

    def load_translations(self):
        try:
            with open(f"{absolute_path(self.path)}/{self.language}.yaml", "r", encoding="utf-8") as f:
                self.translations = yaml.safe_load(f) or {}
        except FileNotFoundError:
            self.translations = {}

    def set_language(self, language):
        self.language = language
        self.load_translations()

    def __call__(self, key, **kwargs):
        text = self.translations.get(key, key)
        return text.format(**kwargs) if kwargs else text


def log_timer(pt: PassiveTimer, options: list[Option]):
    if pt.end:
        for option in options:
            if option['type'] == "info":
                log_info(option['msg'])
            if option['type'] == "error":
                log_error(option['msg'])
        pt.start(5)


def logger_init(filename: str):
    if os.path.exists(filename):
        os.remove(filename)
    rfh = RotatingFileHandler(filename, maxBytes=10 * 1024 * 1024, backupCount=1)
    logging.basicConfig(
        encoding='utf-8',
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
        handlers=[rfh]
    )


@lru_cache(5)
def log_info(msg: str):
    logging.info(msg)


@lru_cache(5)
def log_error(msg: str):
    logging.error(msg)


def enable_ansi_colors():
    if sys.platform != "win32":
        return

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE = -11

    mode = ctypes.c_uint()
    kernel32.GetConsoleMode(handle, ctypes.byref(mode))

    ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
    new_mode = mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING
    kernel32.SetConsoleMode(handle, new_mode)


def disable_quick_edit():
    if sys.platform != "win32":
        return

    kernel32 = ctypes.windll.kernel32
    hStdin = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE = -10

    # Get current console mode
    mode = ctypes.c_uint()
    kernel32.GetConsoleMode(hStdin, ctypes.byref(mode))

    # Disable ENABLE_QUICK_EDIT_MODE (0x40)
    # Keep the other flags
    new_mode = mode.value & ~0x40
    kernel32.SetConsoleMode(hStdin, new_mode)


def reset_app():
    clear_screen()
    python = sys.executable
    os.execl(python, python, *sys.argv)
