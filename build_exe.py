"""
Build script to compile Dokkan-Scouter into a standalone distribution in dist/.
Produces standalone, zero-dependency distribution with Dokkan-Scouter executable and launchers:
- Windows: dist/Dokkan-Scouter/ (Dokkan-Scouter.exe & Dokkan-Scouter.bat)
- macOS: dist/Dokkan-Scouter/ (Dokkan-Scouter & Dokkan-Scouter.command)
- Linux: dist/Dokkan-Scouter/ (Dokkan-Scouter & Dokkan-Scouter.sh)

Usage:
  python build_exe.py
  python build_exe.py --onefile
"""

import argparse
import contextlib
import io
import os
import shutil
import subprocess
import sys

if sys.platform == "win32":
    with contextlib.suppress(Exception):
        if isinstance(sys.stdout, io.TextIOWrapper):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if isinstance(sys.stderr, io.TextIOWrapper):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def copy_docs(root_dir: str, target_dir: str) -> None:
    """Copies documentation to the target distribution folder."""
    for doc_file in [
        "COMMANDS.md",
        "COMMANDS.it.md",
        "README.md",
    ]:
        candidates = [
            os.path.join(root_dir, doc_file),
            os.path.join(root_dir, "docs", doc_file),
        ]
        dst_doc = os.path.join(target_dir, doc_file)
        for src_doc in candidates:
            if os.path.isfile(src_doc):
                shutil.copy2(src_doc, dst_doc)
                print(f"✓ Copied {doc_file} to: {dst_doc}")
                break


def build(onefile: bool = False) -> None:
    print("=" * 60)
    print("🔨 DOKKAN BATTLE BOT - STANDALONE TERMINAL BUILDER")
    print("=" * 60)
    os_label = (
        "Windows" if sys.platform == "win32" else "macOS" if sys.platform == "darwin" else "Linux"
    )
    mode_label = "Single File (--onefile)" if onefile else "Distribution Folder (--onedir)"
    print(f"Target platform: {sys.platform} ({os_label})")
    print(f"Build mode:      {mode_label}")

    # 1. Verify PyInstaller installation
    try:
        import PyInstaller

        print(f"✓ PyInstaller found: v{PyInstaller.__version__}")
    except ImportError:
        print(
            "✗ PyInstaller not found. Please install dependencies with 'uv sync' or execute via 'uv run python build_exe.py'"
        )
        sys.exit(1)

    # 2. Paths configuration
    root_dir = os.path.abspath(os.path.dirname(__file__))
    main_py = os.path.join(root_dir, "src", "dokkan_scouter", "__main__.py")
    pkg_assets_dir = os.path.join(root_dir, "src", "dokkan_scouter", "assets")

    templates_dir = (
        os.path.join(pkg_assets_dir, "templates")
        if os.path.isdir(os.path.join(pkg_assets_dir, "templates"))
        else os.path.join(root_dir, "templates")
    )
    locales_dir = (
        os.path.join(pkg_assets_dir, "locales")
        if os.path.isdir(os.path.join(pkg_assets_dir, "locales"))
        else os.path.join(root_dir, "locales")
    )
    config_dir = (
        os.path.join(pkg_assets_dir, "config")
        if os.path.isdir(os.path.join(pkg_assets_dir, "config"))
        else os.path.join(root_dir, "config")
    )
    dist_dir = os.path.join(root_dir, "dist")

    sep = ";" if sys.platform == "win32" else ":"
    add_templates = f"{templates_dir}{sep}templates"
    add_locales = f"{locales_dir}{sep}locales"
    add_config = f"{config_dir}{sep}config"
    add_pkg_assets = f"{pkg_assets_dir}{sep}dokkan_scouter/assets"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--name",
        "Dokkan-Scouter",
        "--console",
        "--clean",
        "--noconfirm",
        "--add-data",
        add_templates,
        "--add-data",
        add_locales,
        "--add-data",
        add_config,
        "--add-data",
        add_pkg_assets,
        "--paths",
        os.path.join(root_dir, "src"),
        "--collect-submodules",
        "dokkan_scouter",
        "--hidden-import",
        "cv2",
        "--hidden-import",
        "numpy",
        "--hidden-import",
        "yaml",
        "--hidden-import",
        "rich",
        "--hidden-import",
        "rich.table",
        "--hidden-import",
        "rich.panel",
        "--hidden-import",
        "rich.text",
        "--hidden-import",
        "rich.prompt",
        "--collect-all",
        "rapidocr_onnxruntime",
    ]

    if onefile:
        cmd.append("--onefile")
    else:
        cmd.append("--onedir")

    cmd.append(main_py)

    print("\nExecuting PyInstaller command...")
    print(" ".join(cmd))
    res = subprocess.run(cmd, cwd=root_dir, check=False)
    if res.returncode != 0:
        print(f"\n❌ Build error (Exit code: {res.returncode})")
        sys.exit(res.returncode)

    # 3. Post-build distribution directory setup
    print("\n📦 Setting up distribution package in dist/...")
    target_output_dir = dist_dir if onefile else os.path.join(dist_dir, "Dokkan-Scouter")

    copy_docs(root_dir, target_output_dir)

    # Generate 1-click desktop launcher for the target OS
    if sys.platform == "win32":
        launcher_bat = os.path.join(target_output_dir, "Dokkan-Scouter.bat")
        with open(launcher_bat, "w", encoding="utf-8") as f:
            f.write('@echo off\r\ncd /d "%~dp0"\r\nDokkan-Scouter.exe %*\r\npause\r\n')
        print("✓ Created 1-click launcher: Dokkan-Scouter.bat (Windows)")
    elif sys.platform == "darwin":
        launcher_mac = os.path.join(target_output_dir, "Dokkan-Scouter.command")
        with open(launcher_mac, "w", encoding="utf-8", newline="\n") as f:
            f.write(
                "#!/bin/bash\n"
                'DIR="$(cd "$(dirname "$0")" && pwd)"\n'
                'cd "$DIR"\n'
                'xattr -dr com.apple.quarantine "$DIR" 2>/dev/null || true\n'
                'if [ -f "./Dokkan-Scouter" ]; then\n'
                '    ./Dokkan-Scouter "$@"\n'
                'elif [ -f "./dokkan-scouter" ]; then\n'
                '    ./dokkan-scouter "$@"\n'
                "fi\n"
            )
        with contextlib.suppress(Exception):
            os.chmod(launcher_mac, 0o755)
        print("✓ Created 1-click launcher: Dokkan-Scouter.command (macOS)")
    else:
        launcher_linux = os.path.join(target_output_dir, "Dokkan-Scouter.sh")
        with open(launcher_linux, "w", encoding="utf-8", newline="\n") as f:
            f.write(
                '#!/bin/bash\nDIR="$(cd "$(dirname "$0")" && pwd)"\ncd "$DIR"\n./Dokkan-Scouter\n'
            )
        with contextlib.suppress(Exception):
            os.chmod(launcher_linux, 0o755)
        print("✓ Created 1-click launcher: Dokkan-Scouter.sh (Linux)")

    bin_name = "Dokkan-Scouter.exe" if sys.platform == "win32" else "Dokkan-Scouter"
    bin_path = os.path.join(target_output_dir, bin_name)

    print("\n" + "=" * 60)
    print("🎉 BUILD COMPLETED SUCCESSFULLY!")
    print("=" * 60)
    print(f"Distribution directory: {target_output_dir}")
    print(f"Terminal binary:        {bin_path}")
    print("\nYou can test it now from your terminal:")
    if sys.platform == "win32":
        print(f"  .\\dist\\Dokkan-Scouter\\{bin_name} --doctor")
        print(f"  .\\dist\\Dokkan-Scouter\\{bin_name} --lang it --doctor")
    else:
        print(f"  ./dist/Dokkan-Scouter/{bin_name} --doctor")
        print(f"  ./dist/Dokkan-Scouter/{bin_name} --lang it --doctor")
    print("=" * 60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Standalone terminal builder for Dokkan-Scouter")
    parser.add_argument(
        "--onefile",
        action="store_true",
        help="Compile into a single executable file instead of a directory",
    )
    args = parser.parse_args()
    build(onefile=args.onefile)
