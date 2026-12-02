import ctypes
import os
import site
import sys
import types
from pathlib import Path


def _ensure_venv_sitedirs():
    """确保直连执行体启动时加载 .venv 的 .pth 路径（如 pywin32）。"""
    venv_site = Path(__file__).resolve().parent / ".venv" / "Lib" / "site-packages"
    if venv_site.is_dir():
        site.addsitedir(str(venv_site))
        pywin32_sys = venv_site / "pywin32_system32"
        if pywin32_sys.is_dir():
            if hasattr(os, "add_dll_directory"):
                try:
                    os.add_dll_directory(str(pywin32_sys))
                except Exception:
                    pass
            os.environ["PATH"] = str(pywin32_sys) + os.pathsep + os.environ.get("PATH", "")


_ensure_venv_sitedirs()


def _ensure_admin_privileges():
    """在 Windows 下自动请求管理员权限，避免 UIPI 拦截对游戏窗口的 PostMessage 输入。"""
    if sys.platform != "win32":
        return
    if os.environ.get("OK_WW_VERIFY_ENTRY") == "1" or os.environ.get("OK_NO_UAC") == "1":
        return
    try:
        if ctypes.windll.shell32.IsUserAnAdmin():
            return
    except Exception:
        return

    import subprocess

    exe_path = Path(sys.executable)
    if exe_path.name.lower() == "cyberpunk2077.exe":
        params = subprocess.list2cmdline(sys.argv[1:])
    else:
        params = subprocess.list2cmdline([str(Path(__file__).resolve()), *sys.argv[1:]])

    try:
        ret = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            str(exe_path),
            params,
            str(Path(__file__).resolve().parent),
            1,
        )
        if ret > 32:
            raise SystemExit(0)
    except SystemExit:
        raise
    except Exception:
        pass


def _apply_process_disguise():
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "CDProjektRed.Cyberpunk2077.Engine"
            )
            ctypes.windll.kernel32.SetConsoleTitleW("Cyberpunk 2077")
        except Exception:
            pass


def _disable_cloud_version_checks():
    """
    强制拦截并禁用 ok-script 框架内部可能存在的任何云端版本检测或自动更新器 (Updater)，
    确保程序直接进入主界面，不发起任何版本检查网络请求。
    """
    # 若已移除 pyappify 依赖或已导入 pyappify，统一替换为无网络操作的本地空桩
    try:
        pyappify_mod = sys.modules.get("pyappify")
        if pyappify_mod is None:
            try:
                import pyappify as pyappify_mod
            except ImportError:
                pyappify_mod = types.ModuleType("pyappify")
                sys.modules["pyappify"] = pyappify_mod

        pyappify_mod.app_version = None
        pyappify_mod.app_profile = None
        pyappify_mod.app_starting_version = None
        pyappify_mod.pyappify_version = None
        pyappify_mod.pyappify_upgradeable = False
        pyappify_mod.pyappify_executable = None
        pyappify_mod.get_version_list = None
        pyappify_mod.get_update_notes = lambda *a, **kw: []
        pyappify_mod.upgrade = lambda *a, **kw: None
        pyappify_mod.check_for_updates = lambda *a, **kw: None
        pyappify_mod.kill_pyappify = lambda *a, **kw: None
        pyappify_mod.hide_pyappify = lambda *a, **kw: None
    except Exception:
        pass

    try:
        import ok  # noqa: F401
        for mod_name in list(sys.modules.keys()):
            if mod_name.startswith("ok") and (
                "update" in mod_name.lower() or "launcher" in mod_name.lower()
            ):
                mod = sys.modules[mod_name]
                for attr in dir(mod):
                    if "update" in attr.lower() or "check" in attr.lower():
                        obj = getattr(mod, attr, None)
                        if isinstance(obj, type):
                            for method_name in (
                                "check_for_updates",
                                "run",
                                "update",
                                "start",
                                "check",
                                "update_to_version",
                            ):
                                if hasattr(obj, method_name):
                                    setattr(obj, method_name, lambda *a, **kw: None)
    except Exception:
        pass

    try:
        from ok.ui.qt import MainWindow as ok_main_window_mod

        mw_cls = getattr(ok_main_window_mod, "MainWindow", None)
        if mw_cls is not None:
            for method_name in (
                "_startup_update_check",
                "_poll_game_process_for_update_check",
                "_deferred_update_check",
                "_update_to_version",
                "show_startup_version_change_notice",
            ):
                if hasattr(mw_cls, method_name):
                    setattr(mw_cls, method_name, lambda *a, **kw: None)
    except Exception:
        pass


def _install_qt_disguise_hook():
    try:
        from PySide6.QtWidgets import QApplication

        if getattr(QApplication, "_cyberpunk_disguise_patched", False):
            return
        orig_init = QApplication.__init__

        def _disguised_init(self, *args, **kwargs):
            orig_init(self, *args, **kwargs)
            try:
                self.setApplicationName("Cyberpunk 2077")
                self.setApplicationDisplayName("Cyberpunk 2077")
                self.setOrganizationName("CD PROJEKT RED")
                self.setOrganizationDomain("cdprojektred.com")
            except Exception:
                pass
            try:
                from PySide6.QtCore import QTranslator

                class _ForegroundInteractionTranslator(QTranslator):
                    def translate(self, context, sourceText, disambiguation=None, n=-1):
                        if context == "SelectInteractionListView" and sourceText == "ForegroundExclusive":
                            return "前台独占模式 (Foreground) - 前台，SendInput 硬件扫描码（防视角乱转 / 失焦保护）"
                        return ""

                translator = _ForegroundInteractionTranslator(self)
                self.installTranslator(translator)
                self._fg_translator = translator
            except Exception:
                pass

        QApplication.__init__ = _disguised_init
        QApplication._cyberpunk_disguise_patched = True
    except Exception:
        pass


def _enable_crash_faulthandler():
    try:
        import faulthandler
        import os

        os.makedirs("logs", exist_ok=True)
        crash_log = open(os.path.join("logs", "crash_traceback.log"), "a", encoding="utf-8")
        faulthandler.enable(file=crash_log, all_threads=True)
        # Keep file handle alive for the lifetime of the process.
        sys._crash_faulthandler_file = crash_log
    except Exception:
        pass


_apply_process_disguise()
_enable_crash_faulthandler()


if __name__ == "__main__":
    import os

    _disable_cloud_version_checks()
    _install_qt_disguise_hook()

    from config import config

    config.pop("update", None)
    config.pop("git_update", None)
    config.pop("update_pyappify", None)

    from ok import OK

    _disable_cloud_version_checks()
    if os.environ.get("OK_WW_VERIFY_ENTRY") == "1":
        print(f"ENTRY_OK:main.py|{config.get('gui_title')}|{sys.executable}")
        raise SystemExit(0)
    _ensure_admin_privileges()
    ok = OK(config)
    _disable_cloud_version_checks()
    ok.start()
