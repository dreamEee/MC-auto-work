import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VERSION_INFO_FILENAME = "cyberpunk2077_version_info.txt"
TARGET_EXE_NAME = "cyberpunk2077.exe"

VERSION_METADATA = {
    "CompanyName": "CD PROJEKT S.A.",
    "FileDescription": "Cyberpunk 2077",
    "FileVersion": "2.1.2.0",
    "InternalName": "Cyberpunk2077",
    "LegalCopyright": "Copyright (C) CD PROJEKT S.A.",
    "OriginalFilename": "cyberpunk2077.exe",
    "ProductName": "Cyberpunk 2077",
    "ProductVersion": "2.1.2.0",
}

VERSION_INFO_TEMPLATE = """# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=(2, 1, 2, 0),
    prodvers=(2, 1, 2, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          u'040904B0',
          [
            StringStruct(u'CompanyName', u'CD PROJEKT S.A.'),
            StringStruct(u'FileDescription', u'Cyberpunk 2077'),
            StringStruct(u'FileVersion', u'2.1.2.0'),
            StringStruct(u'InternalName', u'Cyberpunk2077'),
            StringStruct(u'LegalCopyright', u'Copyright (C) CD PROJEKT S.A.'),
            StringStruct(u'OriginalFilename', u'cyberpunk2077.exe'),
            StringStruct(u'ProductName', u'Cyberpunk 2077'),
            StringStruct(u'ProductVersion', u'2.1.2.0')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct(u'Translation', [1033, 1200])])
  ]
)
"""

CSHARP_BOOTLOADER_SOURCE = r'''
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;

[assembly: AssemblyTitle("Cyberpunk 2077")]
[assembly: AssemblyDescription("Cyberpunk 2077")]
[assembly: AssemblyConfiguration("")]
[assembly: AssemblyCompany("CD PROJEKT S.A.")]
[assembly: AssemblyProduct("Cyberpunk 2077")]
[assembly: AssemblyCopyright("Copyright (C) CD PROJEKT S.A.")]
[assembly: AssemblyTrademark("")]
[assembly: AssemblyCulture("")]
[assembly: AssemblyVersion("2.1.2.0")]
[assembly: AssemblyFileVersion("2.1.2.0")]
[assembly: AssemblyInformationalVersion("2.1.2.0")]

internal static class Bootloader
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool SetDllDirectory(string lpPathName);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr LoadLibrary(string lpFileName);

    [DllImport("python312.dll", CallingConvention = CallingConvention.Cdecl, CharSet = CharSet.Unicode)]
    private static extern int Py_Main(int argc, [In] string[] argv);

    private static string FindBasePythonHome(string exeDir)
    {
        string pyvenvCfg = Path.Combine(exeDir, ".venv", "pyvenv.cfg");
        if (File.Exists(pyvenvCfg))
        {
            foreach (string rawLine in File.ReadAllLines(pyvenvCfg))
            {
                string line = rawLine.Trim();
                if (line.StartsWith("home", StringComparison.OrdinalIgnoreCase))
                {
                    int idx = line.IndexOf('=');
                    if (idx > 0)
                    {
                        string home = line.Substring(idx + 1).Trim();
                        if (Directory.Exists(home))
                            return home;
                    }
                }
            }
        }

        string localPython = Path.Combine(exeDir, "python");
        if (File.Exists(Path.Combine(localPython, "python312.dll")))
            return localPython;

        string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
        foreach (string dir in pathEnv.Split(Path.PathSeparator))
        {
            if (!string.IsNullOrWhiteSpace(dir) && File.Exists(Path.Combine(dir.Trim(), "python312.dll")))
                return dir.Trim();
        }
        return exeDir;
    }

    [STAThread]
    private static int Main(string[] args)
    {
        string exePath = Assembly.GetExecutingAssembly().Location;
        string exeDir = Path.GetDirectoryName(exePath) ?? Environment.CurrentDirectory;
        Directory.SetCurrentDirectory(exeDir);

        string pythonHome = FindBasePythonHome(exeDir);
        if (!string.IsNullOrEmpty(pythonHome) && Directory.Exists(pythonHome))
        {
            SetDllDirectory(pythonHome);
            string dllPath = Path.Combine(pythonHome, "python312.dll");
            if (File.Exists(dllPath))
                LoadLibrary(dllPath);
        }

        var pathParts = new List<string> { exeDir };
        string venvSitePackages = Path.Combine(exeDir, ".venv", "Lib", "site-packages");
        if (Directory.Exists(venvSitePackages))
            pathParts.Add(venvSitePackages);
        string existingPyPath = Environment.GetEnvironmentVariable("PYTHONPATH");
        if (!string.IsNullOrWhiteSpace(existingPyPath))
            pathParts.Add(existingPyPath);
        Environment.SetEnvironmentVariable("PYTHONPATH", string.Join(Path.PathSeparator.ToString(), pathParts));

        string venvDir = Path.Combine(exeDir, ".venv");
        if (Directory.Exists(venvDir))
        {
            Environment.SetEnvironmentVariable("VIRTUAL_ENV", venvDir);
            string venvScripts = Path.Combine(venvDir, "Scripts");
            string pywin32Sys = Path.Combine(venvSitePackages, "pywin32_system32");
            string currentPath = Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
            Environment.SetEnvironmentVariable("PATH", pywin32Sys + Path.PathSeparator + venvScripts + Path.PathSeparator + currentPath);
        }

        if (!string.IsNullOrEmpty(pythonHome) && Directory.Exists(pythonHome))
            Environment.SetEnvironmentVariable("PYTHONHOME", pythonHome);

        var pyArgs = new List<string> { exePath };
        if (args.Length == 0)
        {
            pyArgs.Add(Path.Combine(exeDir, "main.py"));
        }
        else
        {
            pyArgs.AddRange(args);
        }

        return Py_Main(pyArgs.Count, pyArgs.ToArray());
    }
}
'''


def write_version_info_file(project_root: Path = PROJECT_ROOT) -> Path:
    """生成标准 Windows 版本资源描述文件 cyberpunk2077_version_info.txt。"""
    out_path = project_root / VERSION_INFO_FILENAME
    out_path.write_text(VERSION_INFO_TEMPLATE.lstrip(), encoding="utf-8")
    print(f"[build_disguise] Generated {out_path}")
    return out_path


def _pack_vs_version_info_bytes() -> bytes:
    """构建标准 Win32 VS_VERSIONINFO 二进制资源块，用于 UpdateResourceW 注入。"""
    def _align4(buf: bytearray) -> None:
        while len(buf) % 4 != 0:
            buf.append(0)

    def _make_block(key: str, value: bytes, val_type: int, children: bytes = b"") -> bytes:
        key_bytes = (key + "\x00").encode("utf-16-le")
        header = bytearray(struct.pack("<HHH", 0, len(value) // (2 if val_type == 1 else 1) if val_type == 1 else len(value), val_type))
        header.extend(key_bytes)
        _align4(header)
        if value:
            header.extend(value)
            _align4(header)
        header.extend(children)
        _align4(header)
        struct.pack_into("<H", header, 0, len(header))
        return bytes(header)

    string_structs = b"".join(
        _make_block(k, (v + "\x00").encode("utf-16-le"), 1)
        for k, v in VERSION_METADATA.items()
    )
    string_table = _make_block("040904B0", b"", 1, string_structs)
    string_file_info = _make_block("StringFileInfo", b"", 1, string_table)
    var_block = _make_block("Translation", struct.pack("<HH", 0x0409, 0x04B0), 0)
    var_file_info = _make_block("VarFileInfo", b"", 1, var_block)

    fixed_file_info = struct.pack(
        "<13I",
        0xFEEF04BD,  # dwSignature
        0x00010000,  # dwStrucVersion
        (2 << 16) | 1,  # dwFileVersionMS (2.1)
        (2 << 16) | 0,  # dwFileVersionLS (2.0)
        (2 << 16) | 1,  # dwProductVersionMS (2.1)
        (2 << 16) | 0,  # dwProductVersionLS (2.0)
        0x3F,        # dwFileFlagsMask
        0x0,         # dwFileFlags
        0x40004,     # dwFileOS (VOS_NT_WINDOWS32)
        0x1,         # dwFileType (VFT_APP)
        0x0,         # dwFileSubtype
        0, 0,        # dwFileDateMS, dwFileDateLS
    )
    return _make_block("VS_VERSION_INFO", fixed_file_info, 0, string_file_info + var_file_info)


def inject_pe_version_info(exe_path: Path) -> bool:
    """在 Windows 上通过 kernel32 UpdateResourceW 为 PE 可执行文件注入 VersionInfo。"""
    if sys.platform != "win32" or not exe_path.is_file():
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        BeginUpdateResourceW = kernel32.BeginUpdateResourceW
        BeginUpdateResourceW.argtypes = [ctypes.c_wchar_p, ctypes.c_bool]
        BeginUpdateResourceW.restype = ctypes.c_void_p

        UpdateResourceW = kernel32.UpdateResourceW
        UpdateResourceW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint16,
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        UpdateResourceW.restype = ctypes.c_bool

        EndUpdateResourceW = kernel32.EndUpdateResourceW
        EndUpdateResourceW.argtypes = [ctypes.c_void_p, ctypes.c_bool]
        EndUpdateResourceW.restype = ctypes.c_bool

        handle = BeginUpdateResourceW(str(exe_path), False)
        if not handle:
            return False

        raw_ver = _pack_vs_version_info_bytes()
        buf = ctypes.create_string_buffer(raw_ver, len(raw_ver))
        RT_VERSION = ctypes.c_void_p(16)
        VS_VERSION_ID = ctypes.c_void_p(1)
        ok = UpdateResourceW(handle, RT_VERSION, VS_VERSION_ID, 1033, buf, len(raw_ver))
        EndUpdateResourceW(handle, not ok)
        return bool(ok)
    except Exception as e:
        print(f"[build_disguise] PE VersionInfo injection warning: {e}")
        return False


def _find_csc_exe() -> str | None:
    if sys.platform != "win32":
        return None
    candidates = [
        Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
        Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return shutil.which("csc")


def build_dev_disguise(project_root: Path = PROJECT_ROOT) -> Path:
    """
    模式 B：本地开发环境直连构建。
    生成直连主程序 <PROJECT_ROOT>/cyberpunk2077.exe 并注入 PE VersionInfo（无任何二级启动器）。
    """
    write_version_info_file(project_root)
    target_exe = project_root / TARGET_EXE_NAME

    csc = _find_csc_exe()
    if csc:
        with tempfile.TemporaryDirectory() as tmpdir:
            cs_path = Path(tmpdir) / "cyberpunk2077_boot.cs"
            cs_path.write_text(CSHARP_BOOTLOADER_SOURCE.lstrip(), encoding="utf-8")
            cmd = [
                csc,
                "/nologo",
                "/optimize+",
                "/platform:x64",
                "/target:winexe",
                f"/out:{target_exe}",
                str(cs_path),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode == 0 and target_exe.is_file():
                print(f"[build_disguise] Built direct bootloader {target_exe} (no launcher)")
                return target_exe
            print(f"[build_disguise] csc bootloader build failed, falling back to pythonw copy: {res.stderr or res.stdout}")

    py_exe = Path(sys.executable)
    pythonw = py_exe.with_name("pythonw.exe")
    src_exe = pythonw if pythonw.is_file() else py_exe
    shutil.copy2(src_exe, target_exe)
    inject_pe_version_info(target_exe)
    print(f"[build_disguise] Copied {src_exe} -> {target_exe} with PE VersionInfo")
    return target_exe


def build_standalone(project_root: Path = PROJECT_ROOT) -> Path:
    """
    模式 A：使用 PyInstaller 构建无启动器直连运行的独立发行包 dist/Cyberpunk2077/cyberpunk2077.exe。
    """
    version_file = write_version_info_file(project_root)

    try:
        import PyInstaller.__main__  # noqa: F401
    except ImportError:
        print("[build_disguise] PyInstaller not found, installing via pip...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller"])

    sep = ";" if os.name == "nt" else ":"
    add_data_items = [
        ("assets", "assets"),
        ("src", "src"),
        ("i18n", "i18n"),
        ("icons", "icons"),
        ("config.py", "."),
    ]
    if (project_root / "custom_chars").exists():
        add_data_items.append(("custom_chars", "custom_chars"))

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--onedir",
        "--windowed",
        "--name",
        "cyberpunk2077",
        "--version-file",
        str(version_file),
    ]
    for src_rel, dst_rel in add_data_items:
        src_abs = project_root / src_rel
        if src_abs.exists():
            cmd.extend(["--add-data", f"{src_abs}{sep}{dst_rel}"])

    cmd.extend([
        "--hidden-import", "src.gui.CharCodeTab",
        "--hidden-import", "src.char.ExternalCharLoader",
        "--hidden-import", "src.humanizer",
        str(project_root / "main.py"),
    ])

    subprocess.check_call(cmd, cwd=str(project_root))

    built_dir = project_root / "dist" / "cyberpunk2077"
    target_dir = project_root / "dist" / "Cyberpunk2077"
    if built_dir.exists() and built_dir != target_dir:
        if target_dir.exists():
            shutil.rmtree(target_dir)
        built_dir.rename(target_dir)

    exe_path = target_dir / TARGET_EXE_NAME
    if exe_path.is_file():
        inject_pe_version_info(exe_path)
    print(f"[build_disguise] Standalone package ready: {exe_path}")
    return exe_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build disguised Cyberpunk 2077 direct executable")
    parser.add_argument(
        "--standalone",
        action="store_true",
        help="Build standalone PyInstaller package in dist/Cyberpunk2077/cyberpunk2077.exe",
    )
    args = parser.parse_args(argv)
    if args.standalone:
        build_standalone(PROJECT_ROOT)
    else:
        build_dev_disguise(PROJECT_ROOT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
