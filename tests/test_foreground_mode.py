import ctypes
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config as app_config
from ok import Box
from src.foreground_driver import (
    FOREGROUND_CONFIG,
    ForegroundDriver,
    ForegroundExclusive,
    INPUT,
    INPUT_KEYBOARD,
    INPUT_MOUSE,
    KEYEVENTF_KEYUP,
    KEYEVENTF_SCANCODE,
    MOUSEEVENTF_ABSOLUTE,
    MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_MIDDLEDOWN,
    MOUSEEVENTF_MIDDLEUP,
    MOUSEEVENTF_MOVE,
)
from src.task.BaseWWTask import BaseWWTask


def _clone_input(inp: INPUT) -> INPUT:
    buf = ctypes.string_at(ctypes.byref(inp), ctypes.sizeof(INPUT))
    return INPUT.from_buffer_copy(buf)


class TestForegroundMode(unittest.TestCase):
    def test_scancode_mapping(self):
        captured = []

        def mock_send(inp):
            captured.append(_clone_input(inp))
            return 1

        driver = ForegroundDriver(send_input_fn=mock_send)
        keys = [
            "w", "a", "s", "d", "e", "r", "q", "f", "t", "v", "b", "c", "m", "j",
            "1", "2", "3", "space", "shift", "alt", "ctrl", "esc", "tab", "enter",
            "f1", "f2", "f4",
        ]
        for k in keys:
            vk, scan, _is_ext = driver.resolve_key(k)
            self.assertGreater(vk, 0, f"VK mapping missing for key={k!r}")
            self.assertGreater(scan, 0, f"ScanCode mapping missing for key={k!r}")

        ok = driver.send_key(None, "e", down_time=0.02)
        self.assertTrue(ok)
        self.assertEqual(len(captured), 2)
        for ev in captured:
            self.assertEqual(ev.type, INPUT_KEYBOARD)
            self.assertTrue(bool(ev.union.ki.dwFlags & KEYEVENTF_SCANCODE))
        self.assertFalse(bool(captured[0].union.ki.dwFlags & KEYEVENTF_KEYUP))
        self.assertTrue(bool(captured[1].union.ki.dwFlags & KEYEVENTF_KEYUP))

    def test_3d_combat_normal_attack_zero_move(self):
        captured = []

        def mock_send(inp):
            captured.append(_clone_input(inp))
            return 1

        driver = ForegroundDriver(send_input_fn=mock_send)
        driver.is_cursor_showing = lambda: False

        ok = driver.smart_click(
            hwnd=None,
            client_x=-1,
            client_y=-1,
            button="left",
            down_time=0.02,
            is_explicit_ui_target=False,
        )
        self.assertTrue(ok)
        self.assertEqual(len(captured), 2)
        for ev in captured:
            self.assertEqual(ev.type, INPUT_MOUSE)
            self.assertFalse(bool(ev.union.mi.dwFlags & MOUSEEVENTF_MOVE))
            self.assertEqual(ev.union.mi.dx, 0)
            self.assertEqual(ev.union.mi.dy, 0)
        self.assertEqual(captured[0].union.mi.dwFlags, MOUSEEVENTF_LEFTDOWN)
        self.assertEqual(captured[1].union.mi.dwFlags, MOUSEEVENTF_LEFTUP)

    def test_3d_hud_click_alt_wrapper(self):
        captured = []

        def mock_send(inp):
            captured.append(_clone_input(inp))
            return 1

        driver = ForegroundDriver(send_input_fn=mock_send)
        driver.is_cursor_showing = lambda: False
        _, alt_scan, _ = driver.resolve_key("alt")

        ok = driver.smart_click(
            hwnd=None,
            client_x=1800,
            client_y=80,
            button="left",
            down_time=0.02,
            is_explicit_ui_target=True,
            smooth_move=False,
        )
        self.assertTrue(ok)
        self.assertEqual(len(captured), 5)

        # 1. Alt down
        self.assertEqual(captured[0].type, INPUT_KEYBOARD)
        self.assertEqual(captured[0].union.ki.wScan, alt_scan)
        self.assertFalse(bool(captured[0].union.ki.dwFlags & KEYEVENTF_KEYUP))

        # 2. Mouse absolute move
        self.assertEqual(captured[1].type, INPUT_MOUSE)
        self.assertEqual(
            captured[1].union.mi.dwFlags, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE
        )

        # 3. Mouse left down
        self.assertEqual(captured[2].type, INPUT_MOUSE)
        self.assertEqual(captured[2].union.mi.dwFlags, MOUSEEVENTF_LEFTDOWN)

        # 4. Mouse left up
        self.assertEqual(captured[3].type, INPUT_MOUSE)
        self.assertEqual(captured[3].union.mi.dwFlags, MOUSEEVENTF_LEFTUP)

        # 5. Alt up
        self.assertEqual(captured[4].type, INPUT_KEYBOARD)
        self.assertEqual(captured[4].union.ki.wScan, alt_scan)
        self.assertTrue(bool(captured[4].union.ki.dwFlags & KEYEVENTF_KEYUP))

    def test_2d_ui_click(self):
        captured = []

        def mock_send(inp):
            captured.append(_clone_input(inp))
            return 1

        driver = ForegroundDriver(send_input_fn=mock_send)
        driver.is_cursor_showing = lambda: True

        ok = driver.smart_click(
            hwnd=None,
            client_x=960,
            client_y=540,
            button="left",
            down_time=0.02,
            is_explicit_ui_target=True,
            smooth_move=True,
        )
        self.assertTrue(ok)
        self.assertGreaterEqual(len(captured), 3)
        self.assertFalse(any(ev.type == INPUT_KEYBOARD for ev in captured))

        move_events = captured[:-2]
        self.assertGreaterEqual(len(move_events), 1)
        for ev in move_events:
            self.assertEqual(ev.type, INPUT_MOUSE)
            self.assertEqual(ev.union.mi.dwFlags, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE)
            self.assertGreaterEqual(ev.union.mi.dx, 0)
            self.assertLessEqual(ev.union.mi.dx, 65535)
            self.assertGreaterEqual(ev.union.mi.dy, 0)
            self.assertLessEqual(ev.union.mi.dy, 65535)

        self.assertEqual(captured[-2].union.mi.dwFlags, MOUSEEVENTF_LEFTDOWN)
        self.assertEqual(captured[-1].union.mi.dwFlags, MOUSEEVENTF_LEFTUP)

    def test_focus_guard_blocks_unfocused_input(self):
        captured = []

        def mock_send(inp):
            captured.append(_clone_input(inp))
            return 1

        driver = ForegroundDriver(send_input_fn=mock_send)
        orig_auto = FOREGROUND_CONFIG.get("auto_activate_window", True)
        try:
            FOREGROUND_CONFIG["auto_activate_window"] = False
            click_ok = driver.smart_click(hwnd=99999999, client_x=500, client_y=500)
            key_ok = driver.send_key(hwnd=99999999, key="e")
            self.assertFalse(click_ok)
            self.assertFalse(key_ok)
            self.assertEqual(len(captured), 0)
        finally:
            FOREGROUND_CONFIG["auto_activate_window"] = orig_auto

    def test_base_ww_task_integration_and_config(self):
        self.assertIn("foreground", app_config.config)
        self.assertIs(app_config.config["foreground"], FOREGROUND_CONFIG)
        self.assertEqual(app_config.config["windows"]["interaction"], [ForegroundExclusive])
        self.assertFalse(app_config.config["windows"].get("mute", True))

        captured = []

        def mock_send(inp):
            captured.append(_clone_input(inp))
            return 1

        driver = ForegroundDriver(send_input_fn=mock_send)
        driver.is_cursor_showing = lambda: False
        interaction = ForegroundExclusive(capture=None, hwnd_window=None, driver=driver)
        self.assertTrue(interaction.should_capture())
        self.assertTrue(interaction.click())
        self.assertEqual(captured[0].union.mi.dwFlags, MOUSEEVENTF_LEFTDOWN)
        self.assertEqual(captured[1].union.mi.dwFlags, MOUSEEVENTF_LEFTUP)

        captured.clear()
        task = BaseWWTask.__new__(BaseWWTask)
        task._executor = None
        task._fg_driver = ForegroundDriver(send_input_fn=mock_send)
        task._fg_driver.is_cursor_showing = lambda: False
        task._in_combat_combo = True
        task.last_click_time = 0
        task.handle_mute()

        # 1. 无坐标中键锁敌 & 普攻：在 3D 态下均不得发出 MOUSEEVENTF_MOVE
        self.assertTrue(task.middle_click())
        self.assertEqual(captured[0].union.mi.dwFlags, MOUSEEVENTF_MIDDLEDOWN)
        self.assertEqual(captured[1].union.mi.dwFlags, MOUSEEVENTF_MIDDLEUP)

        captured.clear()
        self.assertTrue(task.click())
        self.assertFalse(any(bool(ev.union.mi.dwFlags & MOUSEEVENTF_MOVE) for ev in captured if ev.type == INPUT_MOUSE))

        # 2. click_box 显式 UI 点击：即使 _in_combat_combo=True 仍视为显式 UI 并触发 Alt 包裹
        captured.clear()
        box = Box(1750, 40, 80, 60, name="hud_icon")
        task._fg_driver.is_cursor_showing = lambda: False
        self.assertTrue(task.click_box(box, after_sleep=0))
        self.assertEqual(captured[0].type, INPUT_KEYBOARD)
        self.assertEqual(captured[-1].type, INPUT_KEYBOARD)

        # 3. 3D 视角相对移动
        captured.clear()
        task.move(1060, 540)
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0].union.mi.dwFlags, MOUSEEVENTF_MOVE)
        self.assertEqual(captured[0].union.mi.dx, 100)
        self.assertEqual(captured[0].union.mi.dy, 0)

        # 4. send_key 走 ScanCode SendInput
        captured.clear()
        task.validate_key = Mock(side_effect=lambda k: k)
        self.assertTrue(task.send_key("r", down_time=0.02))
        self.assertEqual(len(captured), 2)
        self.assertTrue(bool(captured[0].union.ki.dwFlags & KEYEVENTF_SCANCODE))


if __name__ == "__main__":
    unittest.main()
