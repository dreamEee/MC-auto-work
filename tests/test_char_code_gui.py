import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication
from src.char.BaseChar import BaseChar
from src.char.ExternalCharLoader import ExternalCharLoader
from src.gui.CharCodeTab import CharCodeTab


class TestCharCodeGui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_char_code_tab_full_workflow(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            codes_dir = tmp_path / "codes"
            codes_dir.mkdir(parents=True)
            bindings_file = tmp_path / "char_bindings.json"
            loader = ExternalCharLoader(codes_dir=str(codes_dir), bindings_file=str(bindings_file))

            tab = CharCodeTab(loader=loader)

            # 1. 新建三人队伍代码模板
            pack = tab.create_new_team_pack(["Jinhsi", "Zhezhi", "Verina"], "Jinhsi_Zhezhi_Verina_Custom")
            self.assertEqual(len(pack["members"]), 3)
            self.assertIn("class ", tab.editor.toPlainText())

            # 2. 快捷插入动作片段
            tab.insert_snippet("self.dodge()")
            self.assertIn("self.dodge()", tab.editor.toPlainText())

            # 3. 语法校验（合法代码）
            ok_valid, _msg_valid = tab.validate_current_code(show_feedback=False)
            self.assertTrue(ok_valid)

            # 4. 语法校验（非法代码）
            saved_text = tab.editor.toPlainText()
            tab.editor.setPlainText("def broken(:\n    pass\n")
            ok_invalid, msg_invalid = tab.validate_current_code(show_feedback=False)
            self.assertFalse(ok_invalid)
            self.assertIn("语法错误", msg_invalid)

            # 5. 保存并热重载
            tab.editor.setPlainText(saved_text + "\n    marker_value = 42\n")
            ok_save, msg_save = tab.save_and_reload(show_feedback=False)
            self.assertTrue(ok_save, msg_save)

            reloaded_cls = loader.load_char_class_from_file(tab._current_file_path)
            self.assertIsNotNone(reloaded_cls)
            self.assertTrue(issubclass(reloaded_cls, BaseChar))
            self.assertEqual(getattr(reloaded_cls, "marker_value", None), 42)


if __name__ == "__main__":
    unittest.main()
