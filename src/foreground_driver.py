import ctypes
from ctypes import wintypes
import math
import random
import time
from typing import List, Optional, Tuple

# 尝试导入 humanizer（若已由前序任务创建则直接联动，否则使用内置兜底）
try:
    from src import humanizer
except ImportError:
    humanizer = None

FOREGROUND_CONFIG = {
    "enabled": True,                  # 是否启用前台独占模式
    "auto_activate_window": True,     # 游戏失焦时是否自动尝试唤醒置顶
    "focus_retry_count": 3,           # 唤醒窗口重试次数
    "focus_retry_Wait": 0.15,         # 唤醒后等待稳定时间(秒)
    "alt_hud_delay": 0.055,           # 3D态按住Alt呼出鼠标后的等待时间(秒)
}

# ================= Win32 常量与结构体定义 =================
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

XBUTTON1 = 0x0001
XBUTTON2 = 0x0002
WHEEL_DELTA = 120

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

SW_RESTORE = 9
CURSOR_SHOWING = 0x00000001
MAPVK_VK_TO_VSC = 0
SM_CXSCREEN = 0
SM_CYSCREEN = 1

ULONG_PTR = wintypes.WPARAM


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class CURSORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hCursor", wintypes.HANDLE),
        ("ptScreenPos", POINT),
    ]


# 标准键名到 Virtual-Key (VK) 映射表
VK_MAP = {
    "esc": 0x1B, "escape": 0x1B,
    "tab": 0x09, "capslock": 0x14,
    "shift": 0x10, "lshift": 0xA0, "rshift": 0xA1,
    "ctrl": 0x11, "control": 0x11, "lctrl": 0xA2, "rctrl": 0xA3,
    "alt": 0x12, "lalt": 0xA4, "ralt": 0xA5,
    "space": 0x20, "enter": 0x0D, "return": 0x0D, "backspace": 0x08,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    **{str(i): 0x30 + i for i in range(10)},
    **{chr(c): c - 32 for c in range(ord("a"), ord("z") + 1)},
}

# 需要附带 KEYEVENTF_EXTENDEDKEY 标志的扩展键
EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0xA3, 0xA5}

# 全局记录本进程通过 SendInput 合成发送的按键时间戳，供物理按键监听区分人工按键与脚本按键
_LAST_SYNTHETIC_KEY_TIMES = {}


def was_synthetic_key_sent_recently(key: str, window: float = 0.35) -> bool:
    """检查指定键是否在最近 window 秒内由任意 ForegroundDriver 实例通过 SendInput 发送。"""
    k = str(key).strip().lower()
    ts = _LAST_SYNTHETIC_KEY_TIMES.get(k, 0.0)
    return ts > 0.0 and (time.monotonic() - ts) <= window


class ForegroundDriver:
    """
    前台独占模式核心输入驱动：
    1. 维护窗口焦点守卫 (FocusGuard)，绝不在失焦状态下向桌面误发输入。
    2. 利用 GetCursorInfo 自动区分【3D 战斗/跑图视角锁定态】与【2D UI 鼠标显示态】。
    3. 所有键盘输入均转换为硬件扫描码 (ScanCode) 通过 SendInput 发送。
    """

    def __init__(self, send_input_fn=None):
        self._user32 = ctypes.windll.user32 if hasattr(ctypes, "windll") else None
        self._kernel32 = ctypes.windll.kernel32 if hasattr(ctypes, "windll") else None
        self._send_input_override = send_input_fn  # 供单元测试注入 Mock
        self._held_keys = set()
        self._held_mouse_buttons = set()
        self._last_synthetic_key_times = {}

    def was_key_sent_recently(self, key: str, window: float = 0.35) -> bool:
        """检查指定键是否在最近 window 秒内由本驱动通过 SendInput 合成发送。"""
        k = str(key).strip().lower()
        ts = self._last_synthetic_key_times.get(k, 0.0)
        return ts > 0.0 and (time.monotonic() - ts) <= window

    # ----------------- 1. 底层系统状态查询 -----------------
    def is_cursor_showing(self) -> bool:
        """
        检测当前系统鼠标光标是否可见。
        - True: 处于 2D UI 界面（地图/背包/结算/按住了Alt）
        - False: 处于 3D 战斗或大世界跑图视角锁定状态
        """
        if not self._user32:
            return True
        ci = CURSORINFO()
        ci.cbSize = ctypes.sizeof(CURSORINFO)
        if self._user32.GetCursorInfo(ctypes.byref(ci)):
            return bool(ci.flags & CURSOR_SHOWING)
        return True

    def ensure_foreground(self, hwnd: Optional[int]) -> bool:
        """
        焦点守卫：确保目标游戏窗口处于前台激活状态。
        若未给定 hwnd 或 hwnd 无效，默认放行；若给定 hwnd 但不在前台，尝试激活。
        """
        if not hwnd or not self._user32:
            return True

        fg_hwnd = self._user32.GetForegroundWindow()
        if fg_hwnd == hwnd:
            return True

        if not FOREGROUND_CONFIG.get("auto_activate_window", True):
            self.release_all_keys()
            return False

        for _ in range(FOREGROUND_CONFIG.get("focus_retry_count", 3)):
            if self._user32.IsIconic(hwnd):
                self._user32.ShowWindow(hwnd, SW_RESTORE)
                time.sleep(0.10)

            # 使用 AttachThreadInput 解决 Windows SetForegroundWindow 权限限制
            fg_thread = self._user32.GetWindowThreadProcessId(
                self._user32.GetForegroundWindow(), None
            )
            cur_thread = self._kernel32.GetCurrentThreadId()
            attached = False
            if fg_thread and cur_thread and fg_thread != cur_thread:
                attached = bool(self._user32.AttachThreadInput(cur_thread, fg_thread, True))
            try:
                self._user32.BringWindowToTop(hwnd)
                self._user32.SetForegroundWindow(hwnd)
            finally:
                if attached:
                    self._user32.AttachThreadInput(cur_thread, fg_thread, False)

            time.sleep(FOREGROUND_CONFIG.get("focus_retry_Wait", 0.15))
            if self._user32.GetForegroundWindow() == hwnd:
                return True

        # 激活失败，释放所有已按下按键防止卡键，并拒绝本次输入
        self.release_all_keys()
        return False

    def client_to_screen(self, hwnd: Optional[int], client_x: int, client_y: int) -> Tuple[int, int]:
        """将游戏窗口客户区坐标转换为屏幕绝对像素坐标。"""
        if not hwnd or not self._user32:
            return int(client_x), int(client_y)
        pt = POINT(int(client_x), int(client_y))
        if self._user32.ClientToScreen(hwnd, ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
        return int(client_x), int(client_y)

    def to_normalized_abs(self, screen_x: int, screen_y: int) -> Tuple[int, int]:
        """将屏幕像素坐标转换为 SendInput MOUSEEVENTF_ABSOLUTE 所需的 0~65535 归一化坐标。"""
        screen_w = self._user32.GetSystemMetrics(SM_CXSCREEN) if self._user32 else 1920
        screen_h = self._user32.GetSystemMetrics(SM_CYSCREEN) if self._user32 else 1080
        screen_w = max(1, screen_w)
        screen_h = max(1, screen_h)
        nx = int(round((screen_x * 65535) / (screen_w - 1)))
        ny = int(round((screen_y * 65535) / (screen_h - 1)))
        return max(0, min(65535, nx)), max(0, min(65535, ny))

    # ----------------- 2. SendInput 底层派发 -----------------
    def _dispatch_input(self, inp: INPUT) -> int:
        if self._send_input_override is not None:
            return self._send_input_override(inp)
        if not self._user32:
            return 0
        return self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def _send_mouse_event(self, flags: int, dx: int = 0, dy: int = 0, data: int = 0):
        inp = INPUT(type=INPUT_MOUSE)
        inp.union.mi = MOUSEINPUT(
            dx=int(dx),
            dy=int(dy),
            mouseData=int(data),
            dwFlags=int(flags),
            time=0,
            dwExtraInfo=0,
        )
        return self._dispatch_input(inp)

    def resolve_key(self, key: str) -> Tuple[int, int, bool]:
        """将键名解析为 (vk, scan_code, is_extended)。"""
        k = str(key).strip().lower()
        if len(k) == 1 and k not in VK_MAP:
            vk = ord(k.upper())
            if not k.isalnum() and self._user32:
                scanned = self._user32.VkKeyScanW(ord(k))
                if scanned != -1:
                    vk = scanned & 0xFF
        else:
            vk = VK_MAP.get(k, 0)

        scan = 0
        if vk and self._user32:
            scan = self._user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
        if scan == 0 and vk:
            # 离线或特殊环境下的常用扫描码兜底表
            fallback_scans = {
                0x1B: 0x01, 0x31: 0x02, 0x32: 0x03, 0x33: 0x04, 0x34: 0x05,
                0x51: 0x10, 0x57: 0x11, 0x45: 0x12, 0x52: 0x13, 0x54: 0x14,
                0x41: 0x1E, 0x53: 0x1F, 0x44: 0x20, 0x46: 0x21, 0x47: 0x22,
                0x5A: 0x2C, 0x58: 0x2D, 0x43: 0x2E, 0x56: 0x2F, 0x42: 0x30,
                0x4D: 0x32, 0x20: 0x39, 0x09: 0x0F, 0x0D: 0x1C, 0x08: 0x0E,
                0x10: 0x2A, 0xA0: 0x2A, 0xA1: 0x36,
                0x11: 0x1D, 0xA2: 0x1D, 0xA3: 0x1D,
                0x12: 0x38, 0xA4: 0x38, 0xA5: 0x38,
            }
            scan = fallback_scans.get(vk, vk)
        return vk, int(scan), (vk in EXTENDED_VKS)

    # ----------------- 3. 键盘动作 API -----------------
    def key_down(self, hwnd: Optional[int], key: str) -> bool:
        k = str(key).strip().lower()
        if k in ("left", "right", "middle", "mouse4", "mouse5"):
            return self.mouse_down(hwnd, button=k)

        if not self.ensure_foreground(hwnd):
            return False

        vk, scan, is_ext = self.resolve_key(k)
        flags = KEYEVENTF_SCANCODE | (KEYEVENTF_EXTENDEDKEY if is_ext else 0)
        inp = INPUT(type=INPUT_KEYBOARD)
        inp.union.ki = KEYBDINPUT(wVk=0, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
        self._held_keys.add(k)
        now_mono = time.monotonic()
        self._last_synthetic_key_times[k] = now_mono
        _LAST_SYNTHETIC_KEY_TIMES[k] = now_mono
        self._dispatch_input(inp)
        return True

    def key_up(self, hwnd: Optional[int], key: str) -> bool:
        k = str(key).strip().lower()
        if k in ("left", "right", "middle", "mouse4", "mouse5"):
            return self.mouse_up(hwnd, button=k)

        vk, scan, is_ext = self.resolve_key(k)
        flags = KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if is_ext else 0)
        inp = INPUT(type=INPUT_KEYBOARD)
        inp.union.ki = KEYBDINPUT(wVk=0, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
        self._held_keys.discard(k)
        now_mono = time.monotonic()
        self._last_synthetic_key_times[k] = now_mono
        _LAST_SYNTHETIC_KEY_TIMES[k] = now_mono
        self._dispatch_input(inp)
        return True

    def send_key(self, hwnd: Optional[int], key: str, down_time: float = 0.03) -> bool:
        if not self.key_down(hwnd, key):
            return False
        time.sleep(max(0.01, float(down_time)))
        self.key_up(hwnd, key)
        return True

    def release_all_keys(self):
        """安全释放所有处于按下状态的按键与鼠标键，防止失焦卡键。"""
        for k in list(self._held_keys):
            try:
                self.key_up(None, k)
            except Exception:
                pass
        self._held_keys.clear()
        for b in list(self._held_mouse_buttons):
            try:
                self.mouse_up(None, button=b)
            except Exception:
                pass
        self._held_mouse_buttons.clear()

    # ----------------- 4. 鼠标与 3D/2D 智能分流点击 API -----------------
    def _button_flags(self, button: str, is_down: bool) -> Tuple[int, int]:
        b = str(button).strip().lower()
        if b == "right":
            return (MOUSEEVENTF_RIGHTDOWN if is_down else MOUSEEVENTF_RIGHTUP), 0
        if b == "middle":
            return (MOUSEEVENTF_MIDDLEDOWN if is_down else MOUSEEVENTF_MIDDLEUP), 0
        if b == "mouse4":
            return (MOUSEEVENTF_XDOWN if is_down else MOUSEEVENTF_XUP), XBUTTON1
        if b == "mouse5":
            return (MOUSEEVENTF_XDOWN if is_down else MOUSEEVENTF_XUP), XBUTTON2
        return (MOUSEEVENTF_LEFTDOWN if is_down else MOUSEEVENTF_LEFTUP), 0

    def move_Cursor_abs(self, hwnd: Optional[int], client_x: int, client_y: int, smooth: bool = True):
        """在 2D 光标可见模式下，将鼠标移动到客户区目标坐标。"""
        if not self.ensure_foreground(hwnd):
            return False
        sx, sy = self.client_to_screen(hwnd, client_x, client_y)
        if smooth and humanizer is not None:
            pts = humanizer.generate_human_trajectory(sx, sy)
            for px, py, step_sleep in pts:
                nx, ny = self.to_normalized_abs(px, py)
                self._send_mouse_event(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, nx, ny)
                if step_sleep > 0:
                    time.sleep(step_sleep)
        else:
            nx, ny = self.to_normalized_abs(sx, sy)
            self._send_mouse_event(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, nx, ny)
        return True

    def move_relative_camera(self, hwnd: Optional[int], dx: int, dy: int):
        """在 3D 视角锁定模式下，发送相对鼠标位移以旋转摄像机视角。"""
        if not self.ensure_foreground(hwnd):
            return False
        self._send_mouse_event(MOUSEEVENTF_MOVE, int(dx), int(dy))
        return True

    def mouse_down(self, hwnd: Optional[int], x: int = -1, y: int = -1, button: str = "left") -> bool:
        if not self.ensure_foreground(hwnd):
            return False
        if x >= 0 and y >= 0 and self.is_cursor_showing():
            self.move_Cursor_abs(hwnd, x, y, smooth=False)
        b = str(button).strip().lower()
        flags, data = self._button_flags(b, is_down=True)
        self._held_mouse_buttons.add(b)
        self._send_mouse_event(flags, 0, 0, data)
        return True

    def mouse_up(self, hwnd: Optional[int], x: int = -1, y: int = -1, button: str = "left") -> bool:
        b = str(button).strip().lower()
        flags, data = self._button_flags(b, is_down=False)
        self._held_mouse_buttons.discard(b)
        self._send_mouse_event(flags, 0, 0, data)
        return True

    def scroll(self, hwnd: Optional[int], x: int, y: int, scroll_amount: int) -> bool:
        if not self.ensure_foreground(hwnd):
            return False
        if x >= 0 and y >= 0 and self.is_cursor_showing():
            self.move_Cursor_abs(hwnd, x, y, smooth=False)
        self._send_mouse_event(MOUSEEVENTF_WHEEL, 0, 0, int(scroll_amount) * WHEEL_DELTA)
        return True

    def smart_click(
        self,
        hwnd: Optional[int],
        client_x: int = -1,
        client_y: int = -1,
        button: str = "left",
        down_time: float = 0.03,
        is_explicit_ui_target: bool = False,
        smooth_move: bool = True,
    ) -> bool:
        """
        核心 3D / 2D 智能分流点击方法：
        1. 若当前鼠标光标隐藏 (is_cursor_showing() == False，即 3D 战斗/跑图态)：
           - 若不是显式 UI 目标 (is_explicit_ui_target=False，例如常规普攻/重击)：
             严禁发送任何鼠标移动指令 (dx=0, dy=0)，原地触发鼠标按下与抬起，保证 3D 视角绝对不乱转！
           - 若是显式 UI 目标 (is_explicit_ui_target=True，例如点击主界面右上角 HUD 图标)：
             自动按住 Alt 呼出鼠标 -> 移动并点击目标点 -> 松开 Alt。
        2. 若当前鼠标光标可见 (is_cursor_showing() == True，即 2D 菜单/地图/结算界面)：
           - 转换客户区坐标为屏幕绝对坐标 -> 贝塞尔平滑移动 -> 点击。
        """
        if not self.ensure_foreground(hwnd):
            return False

        cursor_visible = self.is_cursor_showing()
        down_flags, data = self._button_flags(button, is_down=True)
        up_flags, _ = self._button_flags(button, is_down=False)

        # 分支 A：3D 视角锁定状态下的常规普攻/重击 -> 零位移原地点击
        if not cursor_visible and not is_explicit_ui_target:
            self._send_mouse_event(down_flags, 0, 0, data)
            time.sleep(max(0.01, float(down_time)))
            self._send_mouse_event(up_flags, 0, 0, data)
            return True

        # 分支 B：3D 视角锁定状态下需要点击 HUD 上的指定 UI 元素 -> 自动包裹 Alt
        already_holding_alt = bool({"alt", "lalt", "ralt"} & self._held_keys)
        need_alt = (
            (not cursor_visible)
            and is_explicit_ui_target
            and client_x >= 0
            and client_y >= 0
            and not already_holding_alt
        )
        if need_alt:
            self.key_down(hwnd, "alt")
            time.sleep(FOREGROUND_CONFIG.get("alt_hud_delay", 0.055))

        try:
            if client_x >= 0 and client_y >= 0:
                self.move_Cursor_abs(hwnd, client_x, client_y, smooth=smooth_move)
                time.sleep(0.012)
            self._send_mouse_event(down_flags, 0, 0, data)
            time.sleep(max(0.01, float(down_time)))
            self._send_mouse_event(up_flags, 0, 0, data)
        finally:
            if need_alt:
                time.sleep(0.025)
                self.key_up(hwnd, "alt")

        return True


try:
    from ok.device.interaction_methods.base import BaseInteraction as _OkBaseInteraction
except ImportError:
    class _OkBaseInteraction:  # pragma: no cover
        KEY_LOG_INTERVAL = 1.0

        def __init__(self, capture):
            self.capture = capture
            self._last_key_log_times = {}

        def should_capture(self):
            return True

        def send_key(self, key, down_time=0.02):
            pass

        def back(self):
            self.send_key("esc")

        def on_run(self):
            pass

        def on_destroy(self):
            pass


class ForegroundExclusive(_OkBaseInteraction):
    """
    ok-script DeviceManager 兼容的前台独占交互后端：
    使前端连接面板、状态栏与直接调用 executor.interaction 的组件统一显示并使用 ForegroundExclusive。
    """

    def __init__(self, capture=None, hwnd_window=None, driver: Optional[ForegroundDriver] = None):
        super().__init__(capture)
        self.hwnd_window = hwnd_window
        self.driver = driver or ForegroundDriver()
        if self.hwnd_window is not None and hasattr(self.hwnd_window, "to_handle_mute"):
            self.hwnd_window.to_handle_mute = False

    @property
    def target_hwnd(self) -> Optional[int]:
        hw = self.hwnd_window
        if hw is None:
            return None
        if isinstance(hw, int) and hw > 0:
            return hw
        val = getattr(hw, "top_hwnd", 0) or getattr(hw, "hwnd", 0) or getattr(hw, "real_hwnd", 0)
        return int(val) if isinstance(val, int) and val > 0 else None

    def should_capture(self):
        if self.hwnd_window is not None and hasattr(self.hwnd_window, "is_foreground"):
            try:
                return bool(self.hwnd_window.is_foreground())
            except Exception:
                return True
        return True

    def activate(self):
        return self.driver.ensure_foreground(self.target_hwnd)

    def on_run(self):
        if self.hwnd_window is not None and hasattr(self.hwnd_window, "bring_to_front"):
            try:
                self.hwnd_window.bring_to_front()
            except Exception:
                pass
        self.driver.ensure_foreground(self.target_hwnd)

    def send_key(self, key, down_time=0.02):
        super().send_key(key, down_time)
        return self.driver.send_key(self.target_hwnd, key, down_time=down_time)

    def send_key_down(self, key):
        return self.driver.key_down(self.target_hwnd, key)

    def send_key_up(self, key):
        return self.driver.key_up(self.target_hwnd, key)

    def move(self, x, y):
        hwnd = self.target_hwnd
        if self.driver.is_cursor_showing():
            return self.driver.move_Cursor_abs(hwnd, int(x), int(y), smooth=False)
        w = getattr(self.capture, "width", 0) or 1920
        h = getattr(self.capture, "height", 0) or 1080
        return self.driver.move_relative_camera(hwnd, int(x) - (w // 2), int(y) - (h // 2))

    def click(self, x=-1, y=-1, move_back=False, name=None, move=True, down_time=0.02, key="left"):
        is_explicit = not (x == -1 and y == -1) and not (x == 0 and y == 0)
        cx = int(x) if is_explicit else -1
        cy = int(y) if is_explicit else -1
        return self.driver.smart_click(
            hwnd=self.target_hwnd,
            client_x=cx,
            client_y=cy,
            button=key,
            down_time=down_time,
            is_explicit_ui_target=is_explicit,
            smooth_move=bool(move),
        )

    def mouse_down(self, x=-1, y=-1, name=None, key="left"):
        return self.driver.mouse_down(self.target_hwnd, x=int(x), y=int(y), button=key)

    def mouse_up(self, key="left", x=-1, y=-1):
        return self.driver.mouse_up(self.target_hwnd, x=int(x), y=int(y), button=key)

    def scroll(self, x, y, scroll_amount):
        return self.driver.scroll(self.target_hwnd, int(x), int(y), int(scroll_amount))

    def swipe(self, from_x, from_y, to_x, to_y, duration=500, settle_time=0):
        hwnd = self.target_hwnd
        if not self.driver.ensure_foreground(hwnd):
            return False
        self.driver.move_Cursor_abs(hwnd, int(from_x), int(from_y), smooth=False)
        time.sleep(0.05)
        self.driver.mouse_down(hwnd, button="left")
        steps = max(2, int(duration / 20))
        dx = (to_x - from_x) / steps
        dy = (to_y - from_y) / steps
        for i in range(1, steps + 1):
            self.driver.move_Cursor_abs(
                hwnd, int(round(from_x + dx * i)), int(round(from_y + dy * i)), smooth=False
            )
            time.sleep(max(0.005, duration / 1000.0 / steps))
        self.driver.mouse_up(hwnd, button="left")
        if settle_time and settle_time > 0:
            time.sleep(settle_time)
        return True

