import ast
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.Labels import Labels
from src.char.Baizhi import Baizhi
from src.char.BaseChar import BaseChar
from src.char.CharFactory import apply_team_char_classes
from src.char.ExternalCharLoader import ExternalCharLoader
from src.char.Jinhsi import Jinhsi
from src.char.Phrolova import Phrolova
from src.char.Verina import Verina
from src.char.Zhezhi import Zhezhi


def _collect_self_method_calls(py_path: Path, target_cls_name: str):
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    calls = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == target_cls_name:
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and isinstance(sub.func.value, ast.Name)
                    and sub.func.value.id == "self"
                ):
                    calls.add(sub.func.attr)
    return calls


class TestExternalCharCodes(unittest.TestCase):
    def test_all_external_char_codes_load_zero_error(self):
        loader = ExternalCharLoader.instance()
        entries = loader.discover_code_files()
        self.assertGreater(len(entries), 0, "Expected external char code files in custom_chars/codes/")

        for entry in entries:
            file_path = entry["file_path"]
            with self.subTest(file=entry["display_name"]):
                cls = loader.load_char_class_from_file(file_path)
                self.assertIsNotNone(cls)
                self.assertTrue(isinstance(cls, type) and issubclass(cls, BaseChar))

                called_methods = _collect_self_method_calls(Path(file_path), cls.__name__)
                for method_name in called_methods:
                    if not hasattr(cls, method_name):
                        src = Path(file_path).read_text(encoding="utf-8")
                        self.assertIn(
                            f"self.{method_name}",
                            src,
                            f"{entry['display_name']} missing self.{method_name} on {cls.__name__}",
                        )

    def test_team_code_only_applies_when_exact_three_chars_form_team(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            codes_dir = tmp_path / "codes"
            codes_dir.mkdir(parents=True)
            bindings_file = tmp_path / "char_bindings.json"
            loader = ExternalCharLoader(codes_dir=str(codes_dir), bindings_file=str(bindings_file))

            # 创建一个三人队伍包 (Baizhi, Phrolova, Verina) 并启用绑定
            templates = {
                "Baizhi": (
                    "from src.char.Baizhi import Baizhi as BuiltinBaizhi\n"
                    "class Baizhi(BuiltinBaizhi):\n"
                    "    team_marker = 'bpv_team'\n"
                ),
                "Phrolova": (
                    "from src.char.Phrolova import Phrolova as BuiltinPhrolova\n"
                    "class Phrolova(BuiltinPhrolova):\n"
                    "    team_marker = 'bpv_team'\n"
                ),
                "Verina": (
                    "from src.char.Verina import Verina as BuiltinVerina\n"
                    "class Verina(BuiltinVerina):\n"
                    "    team_marker = 'bpv_team'\n"
                ),
            }
            loader.create_team_pack(
                ["Baizhi", "Phrolova", "Verina"],
                pack_name="BPV_Custom",
                templates_by_class=templates,
            )

            # 1. 单人查询绝不覆盖
            self.assertIs(loader.get_override_cls(Verina), Verina)

            # 2. 不满三人（仅两人）绝不触发队伍代码
            self.assertIs(loader.get_team_override_cls(Verina, [Baizhi, Verina]), Verina)

            # 3. 不同三人队伍（即使包含 Verina）绝不触发 BPV 队伍代码
            self.assertIs(loader.get_team_override_cls(Verina, [Jinhsi, Zhezhi, Verina]), Verina)

            # 4. 完整三人组队（任意顺序）精准命中并加载指定队伍代码
            resolved_verina = loader.get_team_override_cls(Verina, [Phrolova, Verina, Baizhi])
            self.assertIsNot(resolved_verina, Verina)
            self.assertEqual(getattr(resolved_verina, "team_marker", None), "bpv_team")

            # 5. 通过 CharFactory.apply_team_char_classes 验证完整切队与离队恢复
            task = Mock()
            with patch.object(ExternalCharLoader, "instance", return_value=loader):
                team_chars = [
                    Phrolova(task, 0, char_name=Labels.char_phrolova),
                    Verina(task, 1, char_name=Labels.char_verina),
                    Baizhi(task, 2, char_name=Labels.char_baizhi),
                ]
                apply_team_char_classes(task, team_chars)
                self.assertEqual([getattr(type(c), "team_marker", None) for c in team_chars], ["bpv_team"] * 3)

                # 当 Verina 被换入其他队伍 [Jinhsi, Zhezhi, Verina] 时自动恢复为内置类
                other_team = [
                    Jinhsi(task, 0, char_name=Labels.char_jinhsi),
                    Zhezhi(task, 1, char_name=Labels.char_zhezhi),
                    team_chars[1],
                ]
                apply_team_char_classes(task, other_team)
                self.assertIs(type(other_team[2]), Verina)

                # 当退化为 2 人队伍时也自动恢复为内置类
                two_chars = [team_chars[0], team_chars[2]]
                apply_team_char_classes(task, two_chars)
                self.assertIs(type(two_chars[0]), Phrolova)
                self.assertIs(type(two_chars[1]), Baizhi)

    def test_hot_reload_updates_class_reference(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            codes_dir = tmp_path / "codes"
            codes_dir.mkdir(parents=True)
            bindings_file = tmp_path / "char_bindings.json"
            loader = ExternalCharLoader(codes_dir=str(codes_dir), bindings_file=str(bindings_file))

            char_file = codes_dir / "Jinhsi.py"
            char_file.write_text(
                "from src.char.BaseChar import BaseChar\n\n"
                "class Jinhsi(BaseChar):\n"
                "    version_tag = 'v1'\n"
                "    def do_perform(self):\n"
                "        self.switch_next_char()\n",
                encoding="utf-8",
            )
            cls_v1 = loader.load_char_class_from_file(str(char_file))
            self.assertEqual(cls_v1.version_tag, "v1")

            char_file.write_text(
                "from src.char.BaseChar import BaseChar\n\n"
                "class Jinhsi(BaseChar):\n"
                "    version_tag = 'v2'\n"
                "    def do_perform(self):\n"
                "        self.switch_next_char()\n",
                encoding="utf-8",
            )
            cls_v2 = loader.reload_file(str(char_file))
            self.assertIsNot(cls_v1, cls_v2)
            self.assertEqual(cls_v2.version_tag, "v2")

    def test_broken_file_falls_back_safely_to_default_cls(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            codes_dir = tmp_path / "codes"
            codes_dir.mkdir(parents=True)
            bindings_file = tmp_path / "char_bindings.json"
            loader = ExternalCharLoader(codes_dir=str(codes_dir), bindings_file=str(bindings_file))

            pack = loader.create_team_pack(["Baizhi", "Phrolova", "Verina"], pack_name="BrokenTeam")
            Path(pack["members"]["Verina"]).write_text("def broken(:\n", encoding="utf-8")

            resolved = loader.get_team_override_cls(Verina, [Baizhi, Phrolova, Verina])
            self.assertIs(resolved, Verina)

    def test_customized_zip_pack_does_not_duplicate_and_restores_on_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            codes_dir = tmp_path / "codes"
            codes_dir.mkdir(parents=True)
            bindings_file = tmp_path / "char_bindings.json"

            zip_path = codes_dir / "Baizhi_Phrolova_Verina_Tester_1.0.0.zip"
            manifest = {
                "team": "Baizhi, Phrolova, Verina",
                "name": "Test Team Pack",
                "author": "Tester",
                "version": "1.0.0",
                "description": "Test zip pack",
            }
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("team.json", json.dumps(manifest))
                for cls_name in ("Baizhi", "Phrolova", "Verina"):
                    zf.writestr(
                        f"{cls_name}.py",
                        f"from src.char.{cls_name} import {cls_name}\r\n\r\n"
                        f"class {cls_name}Custom({cls_name}):\r\n"
                        f"    def do_perform(self):\r\n"
                        f"        super().do_perform()\r\n",
                    )

            loader = ExternalCharLoader(codes_dir=str(codes_dir), bindings_file=str(bindings_file))
            initial_packs = loader.discover_team_packs()
            self.assertEqual(len(initial_packs), 1)
            self.assertEqual(initial_packs[0]["source_type"], "zip")

            # 模拟编辑并保存 .zip 包：解包为 *_custom 目录并修改其中代码
            custom_pack = loader.copy_zip_pack_to_editable_dir(initial_packs[0])
            self.assertEqual(custom_pack["source_type"], "dir")
            Path(custom_pack["members"]["Verina"]).write_text(
                "from src.char.Verina import Verina\n\n"
                "class VerinaEdited(Verina):\n"
                "    def do_perform(self):\n"
                "        pass\n",
                encoding="utf-8",
            )

            packs_after_edit = loader.discover_team_packs()
            self.assertEqual(len(packs_after_edit), 1)
            self.assertEqual(packs_after_edit[0]["source_type"], "dir")
            self.assertTrue(packs_after_edit[0]["is_customized"])
            self.assertEqual(
                loader.get_team_override_cls(Verina, [Baizhi, Phrolova, Verina]).__name__,
                "VerinaEdited",
            )

            # 删除 *_custom 目录后，原始 .zip 包应自动恢复显示
            self.assertTrue(loader.delete_team_pack(packs_after_edit[0]))
            packs_after_delete = loader.discover_team_packs()
            self.assertEqual(len(packs_after_delete), 1)
            self.assertEqual(packs_after_delete[0]["source_type"], "zip")


if __name__ == "__main__":
    unittest.main()
