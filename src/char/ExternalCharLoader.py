import ast
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import types
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple, Type

from ok import Logger
from src.char.BaseChar import BaseChar

logger = Logger.get_logger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EXTERNAL_CODES_DIR = os.path.join(str(PROJECT_ROOT), "custom_chars", "codes")
BINDINGS_FILE = os.path.join(str(PROJECT_ROOT), "custom_chars", "char_bindings.json")
_ZIP_EXTRACT_CACHE_ROOT = Path(tempfile.gettempdir()) / "ok_ww_external_chars"

_DISPLAY_TO_CLASS = {
    "buling": "Douling",
    "sigrika": "Xigelika",
    "lynae": "Linnai",
    "luuk herssen": "Luhesi",
    "xiangli yao": "Xiangliyao",
    "shorekeeper": "ShoreKeeper",
    "rover": "Rover",
    "havocrover": "Rover",
    "yangyang: xuanling": "YangYangSp",
}

CHAR_ZH_CN_NAMES: Dict[str, str] = {
    "Aalto": "秋水",
    "Aemeath": "爱弥斯",
    "Augusta": "奥古斯塔",
    "Baizhi": "白芷",
    "Brant": "布兰特",
    "Calcharo": "卡卡罗",
    "Camellya": "椿",
    "Cantarella": "坎特蕾拉",
    "Carlotta": "珂莱塔",
    "Cartethyia": "卡提希娅",
    "Changli": "长离",
    "Chisa": "千咲",
    "Chixia": "炽霞",
    "Ciaccona": "夏空",
    "Danjin": "丹瑾",
    "Denia": "达妮娅",
    "Douling": "卜灵",
    "Encore": "安可",
    "Galbrena": "嘉贝莉娜",
    "Hiyuki": "绯雪",
    "Hsin": "心",
    "Iuno": "尤诺",
    "Jianxin": "鉴心",
    "JingRan": "景燃",
    "Jinhsi": "今汐",
    "Jiyan": "忌炎",
    "Lily": "莉莉",
    "Lingyang": "凌阳",
    "Linnai": "琳奈",
    "Lucilla": "洛瑟菈",
    "Lucy": "露西",
    "Luhesi": "陆·赫斯",
    "Lumi": "灯灯",
    "Lupa": "露帕",
    "Mornye": "莫宁",
    "Mortefi": "莫特斐",
    "Phoebe": "菲比",
    "Phrolova": "弗洛洛",
    "Qingxiao": "清宵",
    "Qiuyuan": "仇远",
    "Rebecca": "丽贝卡",
    "Roccia": "洛可可",
    "Rover": "漂泊者",
    "Sanhua": "散华",
    "ShoreKeeper": "守岸人",
    "Suisui": "穗穗",
    "Suoming": "锁暝",
    "Taoqi": "桃祈",
    "Verina": "维里奈",
    "Xiangliyao": "相里要",
    "Xigelika": "西格莉卡",
    "Yangyang": "秧秧",
    "YangYangSp": "秧秧·玄翎",
    "Yinlin": "吟霖",
    "Youhu": "釉瑚",
    "Yuanwu": "渊武",
    "Zani": "赞妮",
    "Zhezhi": "折枝",
}


def get_zh_cn_char_name(char_cls_or_name) -> str:
    """获取角色对应的鸣潮官方简体中文名称。"""
    canonical = _to_canonical_class_name(char_cls_or_name)
    return CHAR_ZH_CN_NAMES.get(canonical, canonical)


def format_team_zh_cn(team_classes: Sequence) -> str:
    """将三人队伍格式化为简体中文角色名列表。"""
    return " · ".join(get_zh_cn_char_name(c) for c in team_classes)


def _base_name_of_ast_expr(expr: ast.AST) -> str:
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        return expr.attr
    return ""


def _is_char_base_name(name: str) -> bool:
    if not name:
        return False
    return (
        name in ("BaseChar", "Healer")
        or name.startswith("Builtin")
        or name.startswith("Native")
        or name.endswith("Base")
    )


def _extract_classes_from_ast(code_str: str, filename: str = "<string>") -> List[dict]:
    tree = ast.parse(code_str, filename=filename)
    classes: List[dict] = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        base_names = [_base_name_of_ast_expr(b) for b in node.bases]
        methods = {
            item.name
            for item in node.body
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        has_char_base = any(_is_char_base_name(b) for b in base_names)
        has_do_perform = "do_perform" in methods
        if has_char_base or has_do_perform:
            classes.append(
                {
                    "name": node.name,
                    "bases": base_names,
                    "has_char_base": has_char_base,
                    "has_do_perform": has_do_perform,
                    "methods": sorted(methods),
                }
            )
    return classes


def _infer_char_name(class_name: str, file_stem: str) -> str:
    candidate = class_name or file_stem
    for prefix in ("Custom", "Builtin", "Native"):
        if candidate.startswith(prefix) and len(candidate) > len(prefix):
            candidate = candidate[len(prefix) :]
            break
    if "_" in candidate and file_stem:
        stem_clean = file_stem
        for prefix in ("Custom", "Builtin", "Native"):
            if stem_clean.startswith(prefix) and len(stem_clean) > len(prefix):
                stem_clean = stem_clean[len(prefix) :]
                break
        if stem_clean:
            return stem_clean
    return candidate or file_stem


def _to_canonical_class_name(item) -> str:
    if isinstance(item, type):
        raw = item.__name__
    else:
        raw = str(item or "").strip()
    mapped = _DISPLAY_TO_CLASS.get(raw.casefold())
    return mapped or raw


def normalize_team_classes(team: Sequence) -> Tuple[str, str, str]:
    """将三人队伍规范化为按字母序排列的 3 个角色类名元组。"""
    names = sorted({_to_canonical_class_name(m) for m in team if m is not None}, key=str.casefold)
    if len(names) != 3:
        raise ValueError("Team must contain exactly 3 distinct characters")
    return names[0], names[1], names[2]


def normalize_team_key(team: Sequence) -> str:
    return "__".join(normalize_team_classes(team))


class ExternalCharLoader:
    """外部角色队伍代码管理器：按三人队伍维度扫描、绑定、热重载与异常安全回退。"""

    _instance: Optional["ExternalCharLoader"] = None
    _instance_lock = threading.Lock()

    def __init__(
        self,
        codes_dir: Optional[str] = None,
        bindings_file: Optional[str] = None,
    ):
        self.codes_dir = os.fspath(codes_dir or EXTERNAL_CODES_DIR)
        self.bindings_file = os.fspath(bindings_file or BINDINGS_FILE)
        self._lock = threading.RLock()
        self._class_cache: Dict[str, Tuple[int, int, Type[BaseChar]]] = {}
        self._load_counter = 0
        self._bindings_cache: Optional[dict] = None

    @classmethod
    def instance(cls) -> "ExternalCharLoader":
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        with cls._instance_lock:
            cls._instance = None

    def _default_bindings(self) -> dict:
        return {"enabled": True, "team_bindings": {}}

    def load_bindings(self, force: bool = False) -> dict:
        with self._lock:
            if self._bindings_cache is not None and not force:
                return self._bindings_cache
            path = Path(self.bindings_file)
            if not path.is_file():
                self._bindings_cache = self._default_bindings()
                return self._bindings_cache
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    data = self._default_bindings()
                data.setdefault("enabled", True)
                if not isinstance(data.get("team_bindings"), dict):
                    data["team_bindings"] = {}
                self._bindings_cache = data
            except Exception as e:
                logger.warning(f"Failed to read char_bindings.json ({path}): {e}")
                self._bindings_cache = self._default_bindings()
            return self._bindings_cache

    def save_bindings(self, data: dict) -> None:
        with self._lock:
            path = Path(self.bindings_file)
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "enabled": bool(data.get("enabled", True)),
                "team_bindings": dict(data.get("team_bindings", {})),
            }
            path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self._bindings_cache = payload

    def is_global_enabled(self) -> bool:
        return bool(self.load_bindings().get("enabled", True))

    def set_global_enabled(self, enabled: bool) -> None:
        data = dict(self.load_bindings())
        data["enabled"] = bool(enabled)
        self.save_bindings(data)

    def get_team_binding(self, team_key: str) -> dict:
        bindings = self.load_bindings().get("team_bindings", {})
        return dict(bindings.get(team_key, {}))

    def set_team_binding(self, team_key: str, active_pack: str, enabled: bool = True) -> None:
        data = dict(self.load_bindings())
        team_bindings = dict(data.get("team_bindings", {}))
        team_bindings[team_key] = {
            "enabled": bool(enabled),
            "active_pack": active_pack,
        }
        data["team_bindings"] = team_bindings
        self.save_bindings(data)

    def set_team_binding_enabled(self, team_key: str, enabled: bool) -> None:
        data = dict(self.load_bindings())
        team_bindings = dict(data.get("team_bindings", {}))
        entry = dict(team_bindings.get(team_key, {}))
        entry["enabled"] = bool(enabled)
        team_bindings[team_key] = entry
        data["team_bindings"] = team_bindings
        self.save_bindings(data)

    def _extract_zip_member(self, zip_path: Path, member_name: str, zip_mtime_ns: int, zip_size: int) -> Path:
        safe_zip_dir = _ZIP_EXTRACT_CACHE_ROOT / f"{zip_path.stem}_{zip_mtime_ns}_{zip_size}"
        target_path = safe_zip_dir / member_name
        if target_path.is_file():
            return target_path
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            content = zf.read(member_name)
        target_path.write_bytes(content)
        return target_path

    def discover_team_packs(self) -> List[dict]:
        """扫描 custom_chars/codes/ 下所有三人队伍包（目录形式与 .zip 归档形式）。"""
        codes_path = Path(self.codes_dir)
        if not codes_path.exists():
            return []

        packs: List[dict] = []

        # 1. 本地目录形式的三人队伍包 (custom_chars/codes/<pack_dir>/team.json + 3 *.py)
        for sub in sorted(codes_path.iterdir()):
            if not sub.is_dir() or sub.name.startswith("."):
                continue
            py_files = sorted(
                p for p in sub.glob("*.py")
                if p.name != "__init__.py" and not p.name.startswith(".")
            )
            if len(py_files) != 3:
                continue
            manifest = {}
            manifest_path = sub / "team.json"
            if manifest_path.is_file():
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                except Exception:
                    manifest = {}
            team_items = [
                x.strip()
                for x in str(manifest.get("team", "")).split(",")
                if x.strip()
            ]
            if len(team_items) != 3:
                team_items = [p.stem for p in py_files]
            try:
                team_classes = normalize_team_classes(team_items)
                team_key = "__".join(team_classes)
            except ValueError:
                continue

            members = {}
            for py_path in py_files:
                cls_key = _to_canonical_class_name(py_path.stem)
                members[cls_key] = str(py_path)

            source_zip = str(manifest.get("source_zip") or "").strip()
            packs.append(
                {
                    "pack_id": sub.name,
                    "team_key": team_key,
                    "team_classes": team_classes,
                    "name": manifest.get("name") or sub.name,
                    "author": manifest.get("author") or "local",
                    "version": manifest.get("version") or "1.0.0",
                    "description": manifest.get("description") or "",
                    "source_type": "dir",
                    "source_zip": source_zip,
                    "is_customized": bool(source_zip or sub.name.endswith("_custom")),
                    "pack_path": str(sub),
                    "members": members,
                }
            )

        existing_dir_names = {p["pack_id"] for p in packs if p["source_type"] == "dir"}
        superseded_zips = {
            p["source_zip"] for p in packs if p.get("source_zip")
        }

        # 2. 社区仓库 .zip 归档形式的三人队伍包 (custom_chars/codes/*.zip)
        for zip_path in sorted(codes_path.glob("*.zip")):
            try:
                if zip_path.name in superseded_zips:
                    continue
                stat = zip_path.stat()
                with zipfile.ZipFile(zip_path, "r") as zf:
                    names = zf.namelist()
                    py_members = sorted(
                        n for n in names
                        if n.endswith(".py") and not n.startswith("__") and Path(n).name == n
                    )
                    if len(py_members) != 3:
                        continue
                    manifest = {}
                    if "team.json" in names:
                        try:
                            manifest = json.loads(zf.read("team.json").decode("utf-8"))
                        except Exception:
                            manifest = {}
                    team_items = [
                        x.strip()
                        for x in str(manifest.get("team", "")).split(",")
                        if x.strip()
                    ]
                    if len(team_items) != 3:
                        team_items = [Path(n).stem for n in py_members]
                    team_classes = normalize_team_classes(team_items)
                    team_key = "__".join(team_classes)

                    custom_dir_name = self._safe_custom_dir_name(zip_path.stem, team_key)
                    if custom_dir_name in existing_dir_names:
                        continue

                    members = {}
                    for member_name in py_members:
                        extracted = self._extract_zip_member(
                            zip_path, member_name, stat.st_mtime_ns, stat.st_size
                        )
                        cls_key = _to_canonical_class_name(Path(member_name).stem)
                        members[cls_key] = str(extracted)

                    packs.append(
                        {
                            "pack_id": zip_path.name,
                            "team_key": team_key,
                            "team_classes": team_classes,
                            "name": manifest.get("name") or zip_path.stem,
                            "author": manifest.get("author") or "",
                            "version": manifest.get("version") or "",
                            "description": manifest.get("description") or "",
                            "source_type": "zip",
                            "pack_path": str(zip_path),
                            "members": members,
                        }
                    )
            except Exception as e:
                logger.warning(f"Failed to inspect external team zip {zip_path}: {e}")

        def _version_sort_key(ver_str: str):
            parts = [int(x) for x in re.findall(r"\d+", str(ver_str or ""))]
            return tuple(parts)

        # 按同一 (队伍, 作者, 标题, 版本, 成员代码哈希/文件名) 去重，避免重复项；同队伍不同版本按新到旧排序
        seen_signatures = set()
        deduped_packs: List[dict] = []
        # 先按版本号从高到低排序，保留最新/最完整包（同版本优先本地可编辑 dir）
        packs.sort(
            key=lambda p: (
                format_team_zh_cn(p["team_classes"]),
                str(p.get("author", "")).casefold(),
                tuple(-x for x in _version_sort_key(p.get("version", ""))),
                0 if p.get("source_type") == "dir" else 1,
                p["pack_id"].casefold(),
            )
        )
        for p in packs:
            # 计算三份成员脚本内容摘要以识别完全内容重复的包（忽略 CRLF/LF 换行符差异）
            member_hashes = tuple(
                (cls_k, hash(Path(fp).read_bytes().replace(b"\r\n", b"\n")))
                for cls_k, fp in sorted(p["members"].items())
                if Path(fp).is_file()
            )
            sig = (p["team_key"], p.get("author", ""), p.get("version", ""), member_hashes)
            if sig in seen_signatures:
                continue
            seen_signatures.add(sig)
            p["team_zh"] = format_team_zh_cn(p["team_classes"])
            deduped_packs.append(p)

        return deduped_packs

    def discover_code_files(self) -> List[dict]:
        """扫描 custom_chars/codes/ 下所有角色 .py 文件（包括队伍目录、.zip 归档与散落 .py）。"""
        codes_path = Path(self.codes_dir)
        if not codes_path.exists():
            return []

        results: List[dict] = []
        seen_paths = set()

        for pack in self.discover_team_packs():
            for cls_name, file_path in sorted(pack["members"].items()):
                resolved = str(Path(file_path).resolve())
                seen_paths.add(resolved)
                p = Path(file_path)
                try:
                    cls_infos = _extract_classes_from_ast(p.read_text(encoding="utf-8"), str(p))
                    primary = cls_infos[-1]["name"] if cls_infos else cls_name
                except Exception:
                    cls_infos = []
                    primary = cls_name
                display = f"{pack['pack_id']}/{p.name}"
                results.append(
                    {
                        "file_path": str(p),
                        "rel_path": display,
                        "display_name": display,
                        "file_name": p.name,
                        "class_names": [c["name"] for c in cls_infos],
                        "primary_class": primary,
                        "char_name": cls_name,
                        "team_key": pack["team_key"],
                        "pack_id": pack["pack_id"],
                        "source_type": pack["source_type"],
                        "archive_name": pack["pack_id"] if pack["source_type"] == "zip" else None,
                    }
                )

        # 也保留散落在 codes/ 目录的 .py 扫描（供语法检查/发现），但不用于单人覆盖
        for py_path in sorted(codes_path.rglob("*.py")):
            if py_path.name == "__init__.py" or any(part.startswith(".") for part in py_path.parts):
                continue
            resolved = str(py_path.resolve())
            if resolved in seen_paths:
                continue
            try:
                src = py_path.read_text(encoding="utf-8")
                cls_infos = _extract_classes_from_ast(src, str(py_path))
                primary = cls_infos[-1]["name"] if cls_infos else py_path.stem
                rel_path = py_path.relative_to(codes_path).as_posix()
                results.append(
                    {
                        "file_path": str(py_path),
                        "rel_path": rel_path,
                        "display_name": rel_path,
                        "file_name": py_path.name,
                        "class_names": [c["name"] for c in cls_infos],
                        "primary_class": primary,
                        "char_name": _infer_char_name(primary, py_path.stem),
                        "team_key": None,
                        "pack_id": None,
                        "source_type": "py",
                        "archive_name": None,
                    }
                )
            except Exception as e:
                logger.warning(f"Failed to parse external char file {py_path}: {e}")

        return results

    def load_char_class_from_file(
        self, file_path: str, force_reload: bool = False
    ) -> Optional[Type[BaseChar]]:
        """验证语法并动态加载文件中的 BaseChar 子类（直接编译源码以避免 .pyc 缓存陈旧）。"""
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"External char code file not found: {file_path}")

        stat = path.stat()
        cache_key = str(path.resolve())
        with self._lock:
            if not force_reload:
                cached = self._class_cache.get(cache_key)
                if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
                    return cached[2]

            source = path.read_text(encoding="utf-8")
            code_obj = compile(source, str(path), "exec")

            root_str = str(PROJECT_ROOT)
            if root_str not in sys.path:
                sys.path.insert(0, root_str)

            self._load_counter += 1
            module_name = f"ok_ww_ext_{path.stem}_{stat.st_mtime_ns}_{self._load_counter}"
            module = types.ModuleType(module_name)
            module.__file__ = str(path)
            module.__package__ = ""
            sys.modules[module_name] = module
            try:
                exec(code_obj, module.__dict__)
            except Exception:
                sys.modules.pop(module_name, None)
                raise

            candidates: List[Type[BaseChar]] = []
            for obj in vars(module).values():
                if (
                    isinstance(obj, type)
                    and obj is not BaseChar
                    and issubclass(obj, BaseChar)
                    and getattr(obj, "__module__", None) == module_name
                ):
                    candidates.append(obj)

            if not candidates:
                raise RuntimeError(f"No BaseChar subclass found in {path}")

            selected: Optional[Type[BaseChar]] = None
            stem_lower = path.stem.lower()
            public_candidates = [c for c in candidates if not c.__name__.startswith("_")]
            pool = public_candidates or candidates

            for cls in pool:
                if cls.__name__.lower() == stem_lower:
                    selected = cls
                    break
            if selected is None:
                for cls in pool:
                    if "do_perform" in cls.__dict__:
                        selected = cls
            if selected is None:
                selected = pool[-1]

            setattr(selected, "_is_external_team_override", True)
            self._class_cache[cache_key] = (stat.st_mtime_ns, stat.st_size, selected)
            return selected

    @staticmethod
    def _safe_custom_dir_name(zip_stem: str, team_key: str) -> str:
        base_stem = re.sub(r'[<>:"/\\|?*\s]+', "_", str(zip_stem)).strip("._") or team_key
        return f"{base_stem}_custom"

    @classmethod
    def pack_matches_id(cls, pack: dict, pack_id: str) -> bool:
        if not pack_id:
            return False
        if pack.get("pack_id") == pack_id or pack.get("pack_path") == pack_id:
            return True
        if pack.get("source_zip") and pack.get("source_zip") == pack_id:
            return True
        if str(pack_id).endswith(".zip"):
            expected_custom = cls._safe_custom_dir_name(Path(pack_id).stem, pack.get("team_key", ""))
            if pack.get("pack_id") == expected_custom:
                return True
        return False

    def _find_pack(self, team_key: str, pack_id: str) -> Optional[dict]:
        for pack in self.discover_team_packs():
            if pack["team_key"] == team_key and self.pack_matches_id(pack, pack_id):
                return pack
        return None

    def get_team_override_cls(
        self, default_cls: Type[BaseChar], team: Sequence
    ) -> Type[BaseChar]:
        """仅当三人完整组队且该队伍已启用指定的外部队伍代码包时，返回覆盖类；否则安全回退 default_cls。"""
        if default_cls is None:
            return default_cls
        try:
            config_data = self.load_bindings()
            if not config_data.get("enabled", True):
                return default_cls

            team_classes = normalize_team_classes(team)
            team_key = "__".join(team_classes)
            cls_name = default_cls.__name__
            if cls_name not in team_classes:
                return default_cls

            binding = config_data.get("team_bindings", {}).get(team_key)
            if not isinstance(binding, dict) or not binding.get("enabled", False):
                return default_cls

            active_pack = binding.get("active_pack", "")
            if not active_pack:
                return default_cls

            pack = self._find_pack(team_key, active_pack)
            if pack is None:
                return default_cls

            member_file = pack["members"].get(cls_name)
            if not member_file:
                return default_cls

            loaded_cls = self.load_char_class_from_file(member_file)
            if loaded_cls is not None and issubclass(loaded_cls, BaseChar):
                return loaded_cls
            return default_cls
        except ValueError:
            # 非三人完整队伍不触发任何队伍代码
            return default_cls
        except Exception as e:
            logger.error(f"ExternalCharLoader team fallback to {default_cls.__name__}: {e}")
            return default_cls

    def get_override_cls(
        self, default_cls: Type[BaseChar], char_name: str = "", team: Optional[Sequence] = None
    ) -> Type[BaseChar]:
        """单人模式下不覆盖；仅传入三人队伍时才按队伍绑定加载。"""
        if team is None:
            return default_cls
        return self.get_team_override_cls(default_cls, team)

    def create_team_pack(
        self,
        team: Sequence,
        pack_name: str,
        author: str = "custom",
        version: str = "1.0.0",
        description: str = "",
        templates_by_class: Optional[Dict[str, str]] = None,
    ) -> dict:
        """在 custom_chars/codes/<pack_dir>/ 下创建三人队伍代码目录与 team.json。"""
        team_classes = normalize_team_classes(team)
        team_key = "__".join(team_classes)
        safe_pack = re.sub(r'[<>:"/\\|?*\s]+', "_", (pack_name or team_key).strip()).strip("._") or team_key
        pack_dir = Path(self.codes_dir) / safe_pack
        pack_dir.mkdir(parents=True, exist_ok=True)

        manifest = {
            "name": pack_name.strip() or safe_pack,
            "description": description.strip(),
            "author": author.strip() or "custom",
            "version": version.strip() or "1.0.0",
            "team": ", ".join(team_classes),
        }
        (pack_dir / "team.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        members: Dict[str, str] = {}
        for cls_name in team_classes:
            code = (templates_by_class or {}).get(cls_name)
            if code is None:
                code = (
                    "from src.char.BaseChar import BaseChar\n\n\n"
                    f"class {cls_name}(BaseChar):\n"
                    "    def do_perform(self):\n"
                    "        # 在此编写该角色在此三人队伍中的连招循环\n"
                    "        if self.click_liberation():\n"
                    "            return self.switch_next_char()\n"
                    "        if self.click_resonance()[0]:\n"
                    "            return self.switch_next_char()\n"
                    "        if self.click_echo():\n"
                    "            return self.switch_next_char()\n"
                    "        self.continues_normal_attack(0.5)\n"
                    "        self.switch_next_char()\n"
                )
            py_file = pack_dir / f"{cls_name}.py"
            py_file.write_text(code, encoding="utf-8")
            members[cls_name] = str(py_file)

        self.set_team_binding(team_key, active_pack=pack_dir.name, enabled=True)
        return {
            "pack_id": pack_dir.name,
            "team_key": team_key,
            "team_classes": team_classes,
            "name": manifest["name"],
            "author": manifest["author"],
            "version": manifest["version"],
            "description": manifest["description"],
            "source_type": "dir",
            "pack_path": str(pack_dir),
            "members": members,
        }

    def copy_zip_pack_to_editable_dir(self, pack: dict) -> dict:
        """将只读 .zip 队伍包解包为可编辑的本地队伍目录并自动切换绑定。"""
        if pack.get("source_type") != "zip":
            return pack
        zip_path = Path(pack["pack_path"])
        dest_dir = Path(self.codes_dir) / self._safe_custom_dir_name(zip_path.stem, pack["team_key"])
        dest_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            for name in zf.namelist():
                if Path(name).name == name and (name.endswith(".py") or name == "team.json"):
                    text = zf.read(name).decode("utf-8", errors="replace").replace("\r\n", "\n")
                    (dest_dir / name).write_text(text, encoding="utf-8")
        manifest_path = dest_dir / "team.json"
        manifest = {}
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                manifest = {}
        manifest.setdefault("team", ", ".join(pack.get("team_classes", [])))
        manifest.setdefault("name", pack.get("name", ""))
        manifest.setdefault("author", pack.get("author", ""))
        manifest.setdefault("version", pack.get("version", ""))
        manifest.setdefault("description", pack.get("description", ""))
        manifest["source_zip"] = zip_path.name
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        self.set_team_binding(pack["team_key"], active_pack=dest_dir.name, enabled=True)
        for p in self.discover_team_packs():
            if p["pack_id"] == dest_dir.name and p["team_key"] == pack["team_key"]:
                return p
        return pack

    def delete_team_pack(self, pack: dict) -> bool:
        if pack.get("source_type") != "dir":
            return False
        pack_dir = Path(pack["pack_path"])
        if pack_dir.is_dir():
            shutil.rmtree(pack_dir)
        binding = self.get_team_binding(pack["team_key"])
        if binding.get("active_pack") == pack["pack_id"]:
            self.set_team_binding_enabled(pack["team_key"], False)
        return True

    def reload_all(self) -> None:
        with self._lock:
            self._class_cache.clear()
            self._bindings_cache = None
            self.load_bindings(force=True)

    def reload_file(self, file_path: str) -> Optional[Type[BaseChar]]:
        with self._lock:
            resolved = str(Path(file_path).resolve())
            self._class_cache.pop(resolved, None)
            self._class_cache.pop(str(file_path), None)
            return self.load_char_class_from_file(str(file_path), force_reload=True)

    @staticmethod
    def validate_code_string(
        code_str: str, filename: str = "<editor>"
    ) -> Tuple[bool, str]:
        """校验代码语法与角色类结构 (继承 BaseChar/Healer 等且包含 do_perform)。"""
        if not isinstance(code_str, str) or not code_str.strip():
            return False, "代码内容不能为空"
        try:
            tree = ast.parse(code_str, filename=filename)
        except SyntaxError as e:
            return False, f"语法错误 (第 {e.lineno} 行): {e.msg}"

        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            base_names = [_base_name_of_ast_expr(b) for b in node.bases]
            has_char_base = any(_is_char_base_name(b) for b in base_names)
            methods = {
                item.name
                for item in node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            if has_char_base and "do_perform" in methods:
                return True, "语法与角色类结构校验通过"

        return False, "未找到继承自 BaseChar/Healer 且定义了 do_perform 方法的角色类"
