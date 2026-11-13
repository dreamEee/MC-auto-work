import os
import re
import subprocess
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from PySide6.QtCore import QRegularExpression, Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ok import Logger
from ok.core.icons import Icon
from ok.ui.qt.widget.CustomTab import CustomTab
from src.char.CharFactory import get_all_registered_char_names
from src.char.CustomCharLoader import CHARACTER_DISPLAY_NAMES
from src.char.ExternalCharLoader import (
    ExternalCharLoader,
    format_team_zh_cn,
    get_zh_cn_char_name,
    normalize_team_classes,
)

logger = Logger.get_logger(__name__)

try:
    from qfluentwidgets import (
        ComboBox as FluentComboBox,
        InfoBar as FluentInfoBar,
        InfoBarPosition as FluentInfoBarPosition,
        LineEdit as FluentLineEdit,
        ListWidget as FluentListWidget,
        MessageBox as FluentMessageBox,
        PlainTextEdit as FluentPlainTextEdit,
        PrimaryPushButton as FluentPrimaryPushButton,
        PushButton as FluentPushButton,
        SearchLineEdit as FluentSearchLineEdit,
        SwitchButton as FluentSwitchButton,
    )
    HAS_FLUENT = True
except Exception:
    HAS_FLUENT = False


class _FallbackSwitchButton(QCheckBox):
    checkedChanged = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.toggled.connect(self.checkedChanged.emit)

    def setOnText(self, text: str) -> None:
        self.setText(text)

    def setOffText(self, text: str) -> None:
        self.setText(text)


PushButton = FluentPushButton if HAS_FLUENT else QPushButton
PrimaryPushButton = FluentPrimaryPushButton if HAS_FLUENT else QPushButton
SwitchButton = FluentSwitchButton if HAS_FLUENT else _FallbackSwitchButton
ComboBox = FluentComboBox if HAS_FLUENT else QComboBox
LineEdit = FluentLineEdit if HAS_FLUENT else QLineEdit
SearchLineEdit = FluentSearchLineEdit if HAS_FLUENT else QLineEdit
ListWidget = FluentListWidget if HAS_FLUENT else QListWidget
PlainTextEdit = FluentPlainTextEdit if HAS_FLUENT else QPlainTextEdit


QUICK_SNIPPETS: List[Tuple[str, str]] = [
    ("+ 普攻连点", "self.continues_normal_attack(0.4)"),
    ("+ 单次普攻", "self.normal_attack()"),
    ("+ 重击长按", "self.heavy_attack(0.6)"),
    ("+ 共鸣技能(E)", "self.click_resonance()"),
    ("+ 共鸣解放(R)", "self.click_liberation()"),
    ("+ 声骸技能(Q)", "self.click_echo()"),
    ("+ 等待(Sleep)", "self.sleep(0.15)"),
    ("+ 切人(Switch)", "return self.switch_next_char()"),
    ("+ 闪避(Dodge)", "self.dodge()"),
]


class PythonCodeHighlighter(QSyntaxHighlighter):
    """Python 与鸣潮角色 API 语法高亮器。"""

    def __init__(self, document):
        super().__init__(document)
        self._rules: List[Tuple[QRegularExpression, QTextCharFormat]] = []

        kw_fmt = QTextCharFormat()
        kw_fmt.setForeground(QColor("#569CD6"))
        kw_fmt.setFontWeight(QFont.Weight.Bold)
        keywords = [
            "def", "class", "if", "elif", "else", "return", "while", "for",
            "in", "is", "not", "and", "or", "import", "from", "as", "pass",
            "break", "continue", "try", "except", "finally", "with", "True",
            "False", "None", "self",
        ]
        for kw in keywords:
            self._rules.append((QRegularExpression(rf"\b{kw}\b"), kw_fmt))

        api_fmt = QTextCharFormat()
        api_fmt.setForeground(QColor("#DCDCAA"))
        api_methods = [
            "click_resonance", "click_liberation", "click_echo",
            "continues_normal_attack", "normal_attack", "heavy_attack",
            "switch_next_char", "sleep", "dodge", "wait_intro", "do_perform",
        ]
        for api in api_methods:
            self._rules.append((QRegularExpression(rf"\b{api}\b"), api_fmt))

        str_fmt = QTextCharFormat()
        str_fmt.setForeground(QColor("#CE9178"))
        self._rules.append((QRegularExpression(r'"[^"\\]*(\\.[^"\\]*)*"'), str_fmt))
        self._rules.append((QRegularExpression(r"'[^'\\]*(\\.[^'\\]*)*'"), str_fmt))

        comment_fmt = QTextCharFormat()
        comment_fmt.setForeground(QColor("#6A9955"))
        self._rules.append((QRegularExpression(r"#[^\n]*"), comment_fmt))

    def highlightBlock(self, text: str) -> None:
        for pattern, fmt in self._rules:
            it = pattern.globalMatch(text)
            while it.hasNext():
                match = it.next()
                self.setFormat(match.capturedStart(), match.capturedLength(), fmt)


class PythonCodeEditor(QPlainTextEdit):
    """等宽字体的角色代码编辑器，挂载语法高亮与 Tab 缩进支持。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        font = QFont("Consolas", 11)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(font)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self.highlighter = PythonCodeHighlighter(self.document())


class GitWorkerThread(QThread):
    """后台执行 Git 拉取/推送命令的工作线程。"""

    finished_signal = Signal(bool, str)

    def __init__(self, repo_dir: str, commands: List[List[str]], parent=None):
        super().__init__(parent)
        self.repo_dir = repo_dir
        self.commands = commands

    def run(self) -> None:
        outputs: List[str] = []
        try:
            for cmd in self.commands:
                proc = subprocess.run(
                    cmd,
                    cwd=self.repo_dir,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
                if combined:
                    outputs.append(combined)
                if proc.returncode != 0:
                    if cmd[:2] == ["git", "commit"] and "nothing to commit" in combined.lower():
                        continue
                    self.finished_signal.emit(False, combined or f"命令退出码: {proc.returncode}")
                    return
            self.finished_signal.emit(True, "\n".join(outputs) or "Git 操作已完成")
        except Exception as e:
            self.finished_signal.emit(False, str(e))


class NewTeamCodeDialog(QDialog):
    """新建三人队伍代码弹窗：选择 3 位不同角色并输入队伍配置名。"""

    def __init__(self, char_choices: List[Tuple[str, str]], parent=None):
        super().__init__(parent)
        self.setWindowTitle("新建三人队伍代码")
        self.resize(440, 230)
        layout = QFormLayout(self)

        self.combos: List[QComboBox] = []
        for idx in range(3):
            combo = ComboBox(self)
            for cls_name, display_name in char_choices:
                zh_name = get_zh_cn_char_name(cls_name)
                label = f"{zh_name} ({display_name})" if zh_name != display_name else zh_name
                combo.addItem(label, userData=cls_name)
            if idx < len(char_choices):
                combo.setCurrentIndex(idx)
            combo.currentIndexChanged.connect(self._update_default_pack_name)
            self.combos.append(combo)
            layout.addRow(f"角色 {idx + 1}:", combo)

        self.pack_name_edit = LineEdit(self)
        self.pack_name_edit.setPlaceholderText("例如: Jinhsi_Zhezhi_Verina_Custom")
        layout.addRow("队伍代码名称:", self.pack_name_edit)
        self._update_default_pack_name()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def _combo_class(self, combo: QComboBox) -> str:
        data = combo.currentData()
        if data:
            return str(data)
        text = combo.currentText()
        if "(" in text and text.endswith(")"):
            return text.rsplit("(", 1)[-1][:-1]
        return text

    def _update_default_pack_name(self, _index: int = 0) -> None:
        names = [self._combo_class(c) for c in self.combos]
        if all(names):
            self.pack_name_edit.setText("_".join(names) + "_Custom")

    def selected_team(self) -> List[str]:
        return [self._combo_class(c) for c in self.combos]

    def selected_pack_name(self) -> str:
        return self.pack_name_edit.text().strip()


class CharCodeTab(CustomTab):
    """程序内三人队伍角色代码管理与快捷编辑器页面。"""

    icon = getattr(Icon, "CODE", Icon.APPLICATION)

    def __init__(self, loader: Optional[ExternalCharLoader] = None):
        super().__init__()
        self.loader = loader or ExternalCharLoader.instance()
        self._all_packs: List[dict] = []
        self._current_pack: Optional[dict] = None
        self._current_member_cls: Optional[str] = None
        self._current_file_path: Optional[str] = None
        self._git_thread: Optional[GitWorkerThread] = None
        self._updating_switches = False

        self._build_ui()
        self.refresh_file_list()

    @property
    def name(self):
        return "角色代码工坊"

    @property
    def add_after_default_tabs(self):
        return True

    def _build_ui(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal, self.view)
        splitter.setChildrenCollapsible(False)

        # ---- 左侧栏：三人队伍列表与绑定开关 ----
        left_panel = QWidget(splitter)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(8)

        global_row = QHBoxLayout()
        global_row.addWidget(QLabel("启用外部队伍代码库", left_panel))
        self.global_enable_switch = SwitchButton(left_panel)
        self.global_enable_switch.setChecked(self.loader.is_global_enabled())
        self.global_enable_switch.checkedChanged.connect(self._on_global_switch_changed)
        global_row.addStretch(1)
        global_row.addWidget(self.global_enable_switch)
        left_layout.addLayout(global_row)

        self.search_input = SearchLineEdit(left_panel)
        self.search_input.setPlaceholderText("搜索三人队伍 / 作者 / 角色名...")
        self.search_input.textChanged.connect(self.filter_file_list)
        left_layout.addWidget(self.search_input)

        self.file_list = ListWidget(left_panel)
        self.file_list.setMinimumWidth(260)
        self.file_list.currentItemChanged.connect(self._on_pack_selected)
        left_layout.addWidget(self.file_list, 1)

        override_row = QHBoxLayout()
        override_row.addWidget(QLabel("三人组队时启用此代码", left_panel))
        self.team_override_switch = SwitchButton(left_panel)
        self.char_override_switch = self.team_override_switch
        self.team_override_switch.setEnabled(False)
        self.team_override_switch.checkedChanged.connect(self._on_team_override_changed)
        override_row.addStretch(1)
        override_row.addWidget(self.team_override_switch)
        left_layout.addLayout(override_row)

        left_btn_row = QHBoxLayout()
        self.new_file_button = PrimaryPushButton("+ 新建队伍代码", left_panel)
        self.new_file_button.clicked.connect(self._on_new_team_clicked)
        self.delete_file_button = PushButton("删除选中队伍", left_panel)
        self.delete_file_button.clicked.connect(lambda: self.delete_selected_file(confirm=True))
        left_btn_row.addWidget(self.new_file_button)
        left_btn_row.addWidget(self.delete_file_button)
        left_layout.addLayout(left_btn_row)

        # ---- 右侧栏：队员切换 + 快捷插入 + 编辑器 + Git 同步 ----
        right_panel = QWidget(splitter)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(8, 0, 0, 0)
        right_layout.setSpacing(8)

        member_row = QHBoxLayout()
        member_row.addWidget(QLabel("队伍成员脚本:", right_panel))
        self.member_combo = ComboBox(right_panel)
        self.member_combo.setMinimumWidth(220)
        self.member_combo.currentIndexChanged.connect(self._on_member_changed)
        member_row.addWidget(self.member_combo)
        self.current_file_label = QLabel("未选择队伍", right_panel)
        member_row.addWidget(self.current_file_label, 1)
        right_layout.addLayout(member_row)

        snippet_row_1 = QHBoxLayout()
        snippet_row_2 = QHBoxLayout()
        self.snippet_buttons: List[QPushButton] = []
        for idx, (label, snippet) in enumerate(QUICK_SNIPPETS):
            btn = PushButton(label, right_panel)
            btn.clicked.connect(lambda _checked=False, s=snippet: self.insert_snippet(s))
            self.snippet_buttons.append(btn)
            if idx < 5:
                snippet_row_1.addWidget(btn)
            else:
                snippet_row_2.addWidget(btn)
        snippet_row_1.addStretch(1)
        snippet_row_2.addStretch(1)
        right_layout.addLayout(snippet_row_1)
        right_layout.addLayout(snippet_row_2)

        self.editor = PythonCodeEditor(right_panel)
        right_layout.addWidget(self.editor, 1)

        self.status_label = QLabel("", right_panel)
        right_layout.addWidget(self.status_label)

        action_row = QHBoxLayout()
        self.validate_button = PushButton("语法校验", right_panel)
        self.validate_button.clicked.connect(lambda: self.validate_current_code(show_feedback=True))
        self.save_reload_button = PrimaryPushButton("保存并热重载", right_panel)
        self.save_reload_button.clicked.connect(lambda: self.save_and_reload(show_feedback=True))
        self.git_pull_button = PushButton("从 GitHub 拉取", right_panel)
        self.git_pull_button.clicked.connect(self.git_pull_custom_chars)
        self.git_push_button = PushButton("推送至我的 GitHub", right_panel)
        self.git_push_button.clicked.connect(self.git_push_custom_chars)

        action_row.addWidget(self.validate_button)
        action_row.addWidget(self.save_reload_button)
        action_row.addStretch(1)
        action_row.addWidget(self.git_pull_button)
        action_row.addWidget(self.git_push_button)
        right_layout.addLayout(action_row)

        splitter.addWidget(left_panel)
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)

        self.add_widget(splitter, 1)

    def _notify(self, title: str, content: str, is_error: bool = False) -> None:
        self.status_label.setText(f"[{title}] {content}")
        if HAS_FLUENT:
            try:
                fn = FluentInfoBar.error if is_error else FluentInfoBar.success
                fn(
                    title=title,
                    content=content,
                    orient=Qt.Orientation.Horizontal,
                    isClosable=True,
                    position=FluentInfoBarPosition.TOP,
                    duration=3000,
                    parent=self,
                )
            except Exception:
                pass

    def _on_global_switch_changed(self, checked: bool) -> None:
        self.loader.set_global_enabled(bool(checked))
        self._notify("全局开关", "已启用外部队伍代码库" if checked else "已停用外部队伍代码库")

    def _on_team_override_changed(self, checked: bool) -> None:
        if self._updating_switches or not self._current_pack:
            return
        team_key = self._current_pack["team_key"]
        pack_id = self._current_pack["pack_id"]
        if checked:
            self.loader.set_team_binding(team_key, active_pack=pack_id, enabled=True)
            self._notify("队伍绑定", f"已启用三人队伍 [{', '.join(self._current_pack['team_classes'])}] -> {self._current_pack['name']}")
        else:
            binding = self.loader.get_team_binding(team_key)
            if binding.get("active_pack") == pack_id:
                self.loader.set_team_binding_enabled(team_key, False)
            self._notify("队伍绑定", f"已关闭队伍 {self._current_pack['name']} 的覆盖")
        self.refresh_file_list(select_pack_id=pack_id)

    def refresh_file_list(
        self, select_path: Optional[str] = None, select_pack_id: Optional[str] = None
    ) -> None:
        self._all_packs = self.loader.discover_team_packs()
        target_pack_id = select_pack_id
        if target_pack_id is None and self._current_pack is not None:
            target_pack_id = self._current_pack.get("pack_id")
        self.filter_file_list(
            self.search_input.text(),
            select_path=select_path,
            select_pack_id=target_pack_id,
        )

    @staticmethod
    def _is_raw_english_team_title(pack: dict) -> bool:
        norm_title = re.sub(r"[\W_]+", "", str(pack.get("name", ""))).casefold()
        team_classes = pack.get("team_classes", ())
        if not norm_title or not team_classes:
            return False
        for c in team_classes:
            cls_norm = re.sub(r"[\W_]+", "", str(c)).casefold()
            disp_norm = re.sub(r"[\W_]+", "", str(CHARACTER_DISPLAY_NAMES.get(c, c))).casefold()
            if cls_norm not in norm_title and disp_norm not in norm_title:
                return False
        max_len = sum(
            max(
                len(re.sub(r"[\W_]+", "", str(c))),
                len(re.sub(r"[\W_]+", "", str(CHARACTER_DISPLAY_NAMES.get(c, c)))),
            )
            for c in team_classes
        )
        return len(norm_title) <= max_len + 12

    @classmethod
    def format_pack_list_label(cls, pack: dict, is_active: bool = False) -> str:
        team_zh = pack.get("team_zh") or format_team_zh_cn(pack["team_classes"])
        badge = "✔ " if is_active else ""
        pack_name = str(pack.get("name", "")).strip()
        author = str(pack.get("author", "")).strip()
        version = str(pack.get("version", "")).strip()

        # 若包名只是英文角色名拼接，不再重复显示，改为显示中文队伍 + 区分后缀/说明摘要
        parts = [f"{badge}【{team_zh}】"]
        if pack_name and not cls._is_raw_english_team_title(pack):
            parts.append(pack_name)

        # 若作者字段含版本/链数补充（如文件名里的 2绯0洛3穗），提取括号标签
        pack_id = str(pack.get("pack_id", ""))
        variant_tag = ""
        stem_no_ver = ""
        if pack_id.endswith(".zip"):
            stem_no_ver = pack_id[:-4]
        elif pack_id.endswith("_custom"):
            stem_no_ver = pack_id[:-7]
        if author and stem_no_ver:
            if version and stem_no_ver.endswith(f"_{version}"):
                stem_no_ver = stem_no_ver[: -(len(version) + 1)]
            if author in stem_no_ver:
                after_author = stem_no_ver.split(author, 1)[1].strip("_- ")
                if after_author:
                    variant_tag = after_author

        meta_bits = []
        if author:
            meta_bits.append(f"{author}[{variant_tag}]" if variant_tag else author)
        if version:
            meta_bits.append(f"v{version}")
        if pack.get("is_customized") or pack_id.endswith("_custom"):
            meta_bits.append("已定制")
        if meta_bits:
            parts.append(" · ".join(meta_bits))

        desc_first_line = next(
            (ln.strip() for ln in str(pack.get("description", "")).splitlines() if ln.strip()),
            "",
        )
        if desc_first_line and len(desc_first_line) > 22:
            desc_first_line = desc_first_line[:22] + "…"

        title_line = " ".join(parts)
        if desc_first_line and desc_first_line not in title_line:
            return f"{title_line} | {desc_first_line}"
        return title_line

    def filter_file_list(
        self,
        query: str = "",
        select_path: Optional[str] = None,
        select_pack_id: Optional[str] = None,
    ) -> None:
        q = (query or "").strip().lower()
        self.file_list.clear()
        target_row = -1
        for pack in self._all_packs:
            team_zh = pack.get("team_zh") or format_team_zh_cn(pack["team_classes"])
            team_en = ", ".join(pack["team_classes"])
            binding = self.loader.get_team_binding(pack["team_key"])
            is_active = bool(
                binding.get("enabled", False)
                and self.loader.pack_matches_id(pack, binding.get("active_pack", ""))
            )
            label = self.format_pack_list_label(pack, is_active=is_active)
            search_haystack = (
                f"{label} {team_zh} {team_en} {pack['pack_id']} "
                f"{pack.get('author', '')} {pack.get('description', '')}"
            ).lower()
            if q and q not in search_haystack:
                continue

            item = QListWidgetItem(label)
            if pack.get("description"):
                item.setToolTip(f"{team_zh}\n{pack['pack_id']}\n\n{pack['description']}")
            item.setData(Qt.ItemDataRole.UserRole, pack)
            self.file_list.addItem(item)
            if (select_pack_id and self.loader.pack_matches_id(pack, select_pack_id)) or (
                select_path and select_path in pack["members"].values()
            ):
                target_row = self.file_list.count() - 1
        if target_row >= 0:
            self.file_list.setCurrentRow(target_row)

    def _on_pack_selected(self, current: Optional[QListWidgetItem], _previous) -> None:
        if current is None:
            self._current_pack = None
            self._current_member_cls = None
            self._current_file_path = None
            self.member_combo.clear()
            self.current_file_label.setText("未选择队伍")
            self.team_override_switch.setEnabled(False)
            return

        pack = current.data(Qt.ItemDataRole.UserRole)
        self._current_pack = pack

        binding = self.loader.get_team_binding(pack["team_key"])
        is_active = bool(
            binding.get("enabled", False) and binding.get("active_pack") == pack["pack_id"]
        )
        self._updating_switches = True
        try:
            self.team_override_switch.setEnabled(True)
            self.team_override_switch.setChecked(is_active)

            prev_member = self._current_member_cls
            self.member_combo.blockSignals(True)
            self.member_combo.clear()
            target_idx = 0
            for idx, cls_name in enumerate(sorted(pack["members"].keys(), key=str.casefold)):
                zh_name = get_zh_cn_char_name(cls_name)
                self.member_combo.addItem(f"{zh_name} ({cls_name}.py)", userData=cls_name)
                if prev_member and cls_name == prev_member:
                    target_idx = idx
            self.member_combo.setCurrentIndex(target_idx)
            self.member_combo.blockSignals(False)
        finally:
            self._updating_switches = False

        self._on_member_changed(self.member_combo.currentIndex())

    def _on_member_changed(self, _index: int) -> None:
        if not self._current_pack or self.member_combo.count() == 0:
            return
        cls_name = self.member_combo.currentData()
        if not cls_name:
            text = self.member_combo.currentText()
            cls_name = text[:-3] if text.endswith(".py") else text
        self._current_member_cls = str(cls_name)
        file_path = self._current_pack["members"].get(self._current_member_cls)
        self._current_file_path = file_path
        if not file_path:
            return

        zh_member = get_zh_cn_char_name(self._current_member_cls)
        team_zh = self._current_pack.get("team_zh") or format_team_zh_cn(self._current_pack["team_classes"])
        self.current_file_label.setText(f"【{team_zh}】 {zh_member} ({self._current_member_cls}.py)")
        try:
            self.editor.setPlainText(Path(file_path).read_text(encoding="utf-8"))
        except Exception as e:
            self._notify("读取失败", str(e), is_error=True)

    @staticmethod
    def build_char_template(char_cls_name: str) -> str:
        safe_cls = re.sub(r"\W+", "", char_cls_name or "CustomChar") or "CustomChar"
        return (
            "from src.char.BaseChar import BaseChar\n\n\n"
            f"class {safe_cls}(BaseChar):\n"
            "    def do_perform(self):\n"
            "        # 在此编写角色连招循环，可使用上方快捷按钮插入动作\n"
            "        if self.click_liberation():\n"
            "            return self.switch_next_char()\n"
            "        if self.click_resonance()[0]:\n"
            "            return self.switch_next_char()\n"
            "        if self.click_echo():\n"
            "            return self.switch_next_char()\n"
            "        self.continues_normal_attack(0.5)\n"
            "        self.switch_next_char()\n"
        )

    def create_new_team_pack(self, team: Sequence[str], pack_name: str) -> dict:
        team_classes = normalize_team_classes(team)
        templates = {cls_name: self.build_char_template(cls_name) for cls_name in team_classes}
        pack = self.loader.create_team_pack(
            team_classes,
            pack_name=pack_name,
            templates_by_class=templates,
        )
        self.refresh_file_list(select_pack_id=pack["pack_id"])
        self._current_pack = pack
        first_cls = sorted(pack["members"].keys(), key=str.casefold)[0]
        self._current_member_cls = first_cls
        self._current_file_path = pack["members"][first_cls]
        content = Path(self._current_file_path).read_text(encoding="utf-8")
        self.editor.setPlainText(content)
        self._place_cursor_in_do_perform(content)
        self.current_file_label.setText(f"{pack['name']} / {first_cls}.py")
        self._notify("新建队伍成功", f"已创建三人队伍代码 {pack['name']} ({', '.join(team_classes)})")
        return pack

    def _place_cursor_in_do_perform(self, content: str) -> None:
        cursor = self.editor.textCursor()
        anchor_text = "# 在此编写角色连招循环，可使用上方快捷按钮插入动作"
        idx = content.find(anchor_text)
        if idx >= 0:
            cursor.setPosition(idx + len(anchor_text))
            self.editor.setTextCursor(cursor)

    def _on_new_team_clicked(self) -> None:
        choices = get_all_registered_char_names()
        dialog = NewTeamCodeDialog(choices, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            team = dialog.selected_team()
            pack_name = dialog.selected_pack_name()
            try:
                self.create_new_team_pack(team, pack_name)
            except ValueError as e:
                self._notify("创建失败", f"需要选择 3 位不同的角色 ({e})", is_error=True)

    def delete_selected_file(self, confirm: bool = True) -> bool:
        if not self._current_pack:
            self._notify("删除提示", "请先选择一个队伍代码包", is_error=True)
            return False
        if self._current_pack.get("source_type") != "dir":
            self._notify("删除提示", "无法直接删除社区 .zip 归档包，仅支持删除本地自建/定制队伍目录", is_error=True)
            return False
        pack_name = self._current_pack["name"]
        if confirm:
            if HAS_FLUENT:
                box = FluentMessageBox("确认删除", f"确定要删除三人队伍代码 {pack_name} 吗？", self)
                if not box.exec():
                    return False
            else:
                ans = QMessageBox.question(self, "确认删除", f"确定要删除三人队伍代码 {pack_name} 吗？")
                if ans != QMessageBox.StandardButton.Yes:
                    return False
        self.loader.delete_team_pack(self._current_pack)
        self._current_pack = None
        self._current_member_cls = None
        self._current_file_path = None
        self.editor.clear()
        self.refresh_file_list()
        self._notify("已删除", f"已删除队伍 {pack_name}")
        return True

    def insert_snippet(self, snippet_line: str) -> None:
        cursor = self.editor.textCursor()
        block_text = cursor.block().text()
        indent_match = re.match(r"^(\s*)", block_text)
        indent = indent_match.group(1) if indent_match else ""

        if cursor.atBlockStart():
            to_insert = f"{indent}{snippet_line}\n"
        elif block_text.strip() == "":
            cursor.select(QTextCursor.SelectionType.LineUnderCursor)
            to_insert = f"{indent}{snippet_line}"
        else:
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            to_insert = f"\n{indent}{snippet_line}"

        cursor.insertText(to_insert)
        self.editor.setTextCursor(cursor)

    def validate_current_code(self, show_feedback: bool = True) -> Tuple[bool, str]:
        code = self.editor.toPlainText()
        filename = f"{self._current_member_cls}.py" if self._current_member_cls else "<editor>"
        ok_flag, msg = self.loader.validate_code_string(code, filename=filename)
        if show_feedback:
            self._notify("校验通过" if ok_flag else "校验失败", msg, is_error=not ok_flag)
        return ok_flag, msg

    def save_and_reload(
        self, target_path: Optional[str] = None, show_feedback: bool = True
    ) -> Tuple[bool, str]:
        ok_flag, msg = self.validate_current_code(show_feedback=False)
        if not ok_flag:
            if show_feedback:
                self._notify("保存阻止", msg, is_error=True)
            return False, msg

        dest: Optional[Path] = Path(target_path) if target_path else None
        if dest is None:
            if not self._current_pack or not self._current_member_cls:
                if show_feedback:
                    self._notify("保存失败", "请先选择或新建一个三人队伍代码包", is_error=True)
                return False, "未选择目标队伍"
            if self._current_pack.get("source_type") == "zip":
                # 将社区 zip 包复制为本地可编辑队伍目录并切换绑定
                self._current_pack = self.loader.copy_zip_pack_to_editable_dir(self._current_pack)
                self._current_file_path = self._current_pack["members"].get(self._current_member_cls)
            if not self._current_file_path:
                return False, "未找到成员脚本路径"
            dest = Path(self._current_file_path)

        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(self.editor.toPlainText(), encoding="utf-8")
        try:
            loaded_cls = self.loader.reload_file(str(dest))
            if self._current_pack:
                self.loader.set_team_binding(
                    self._current_pack["team_key"],
                    active_pack=self._current_pack["pack_id"],
                    enabled=True,
                )
                self.refresh_file_list(select_pack_id=self._current_pack["pack_id"])
            success_msg = f"已保存并热重载 {dest.name} ({loaded_cls.__name__ if loaded_cls else ''})"
            if show_feedback:
                self._notify("热重载成功", success_msg)
            return True, success_msg
        except Exception as e:
            err_msg = f"热重载失败: {e}"
            if show_feedback:
                self._notify("热重载失败", err_msg, is_error=True)
            return False, err_msg

    def _run_git_commands(self, title: str, commands: List[List[str]]) -> None:
        if self._git_thread and self._git_thread.isRunning():
            self._notify("Git 忙碌中", "已有 Git 同步任务正在执行", is_error=True)
            return
        repo_dir = str(Path(self.loader.codes_dir).parent)
        self._notify(title, "正在后台执行 Git 同步...")
        self._git_thread = GitWorkerThread(repo_dir, commands, self)
        self._git_thread.finished_signal.connect(
            lambda ok, out: self._on_git_finished(title, ok, out)
        )
        self._git_thread.start()

    def _on_git_finished(self, title: str, ok: bool, output: str) -> None:
        self.refresh_file_list()
        self._notify(
            f"{title}{'成功' if ok else '失败'}",
            output[:240],
            is_error=not ok,
        )

    def git_pull_custom_chars(self) -> None:
        self._run_git_commands("Git Pull", [["git", "pull", "origin", "main"]])

    def git_push_custom_chars(self) -> None:
        self._run_git_commands(
            "Git Push",
            [
                ["git", "add", "-A"],
                ["git", "commit", "-m", "Update character codes from built-in editor"],
                ["git", "push", "origin", "main"],
            ],
        )
