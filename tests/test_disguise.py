import os
import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


class TestDisguise(unittest.TestCase):
    def test_pyappify_removed_from_repo_and_workflows(self):
        self.assertFalse(
            (PROJECT_ROOT / "pyappify.yml").exists(),
            "pyappify.yml must be removed from project root",
        )
        workflows_dir = PROJECT_ROOT / ".github" / "workflows"
        if workflows_dir.is_dir():
            for wf in workflows_dir.glob("*.yml"):
                content = wf.read_text(encoding="utf-8", errors="ignore")
                self.assertNotIn(
                    "pyappify-action",
                    content,
                    f"{wf.name} still references pyappify-action",
                )

    def test_config_disguise_and_no_cloud_updates(self):
        import config as app_config

        cfg = app_config.config
        self.assertEqual(cfg.get("gui_title"), "Cyberpunk 2077")
        self.assertIsNone(cfg.get("update"))
        self.assertIsNone(cfg.get("git_update"))
        self.assertIsNone(cfg.get("update_pyappify"))
        # 确保被控目标游戏识别特征未被破坏
        self.assertEqual(cfg["windows"]["exe"], "Client-Win64-Shipping.exe")
        self.assertEqual(cfg["windows"]["hwnd_class"], "UnrealWindow")

    def test_main_py_contains_disguise_and_blocker_hooks(self):
        main_src = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn("_apply_process_disguise", main_src)
        self.assertIn("_disable_cloud_version_checks", main_src)
        self.assertIn("CDProjektRed.Cyberpunk2077.Engine", main_src)

    def test_build_disguise_generates_direct_exe_and_version_info(self):
        build_script = PROJECT_ROOT / "scripts" / "build_disguise.py"
        res = subprocess.run(
            [sys.executable, str(build_script)],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"build_disguise.py failed: {res.stderr}\n{res.stdout}")

        exe_path = PROJECT_ROOT / "cyberpunk2077.exe"
        ver_path = PROJECT_ROOT / "cyberpunk2077_version_info.txt"
        self.assertTrue(exe_path.is_file(), "cyberpunk2077.exe was not generated")
        self.assertTrue(ver_path.is_file(), "cyberpunk2077_version_info.txt was not generated")

        ver_txt = ver_path.read_text(encoding="utf-8")
        self.assertIn("CD PROJEKT S.A.", ver_txt)
        self.assertIn("Cyberpunk 2077", ver_txt)
        self.assertIn("2.1.2.0", ver_txt)

        if sys.platform == "win32":
            env = dict(os.environ)
            env["OK_WW_VERIFY_ENTRY"] = "1"
            proc = subprocess.run(
                [str(exe_path)],
                cwd=str(PROJECT_ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, f"cyberpunk2077.exe execution failed: {proc.stderr}\n{proc.stdout}")
            self.assertIn("ENTRY_OK:main.py", proc.stdout)
            self.assertIn("Cyberpunk 2077", proc.stdout)
            self.assertIn("cyberpunk2077.exe", proc.stdout.lower())


if __name__ == "__main__":
    unittest.main()
