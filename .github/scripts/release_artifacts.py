"""Release artifact utilities: SHA-256 checksums and release notes generation."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

DEFAULT_CHECKSUM_FILES: tuple[Path, ...] = (
    Path("dokkan-eza-link-windows.zip"),
    Path("dokkan-eza-link-macos.zip"),
    Path("dokkan-eza-link-linux-x64.zip"),
)
DEFAULT_CHECKSUMS_OUTPUT = Path("SHA256SUMS.txt")
DEFAULT_CHANGELOG_PATH = Path("CHANGELOG.md")
DEFAULT_RELEASE_NOTES_OUTPUT = Path("RELEASE_NOTES.md")
DEFAULT_PYPROJECT_PATH = Path("pyproject.toml")
DEFAULT_VERSION_PATH = Path("src/dokkan_eza_link_farmer/_version.py")


def _sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def generate_checksums(
    files: Sequence[Path] = DEFAULT_CHECKSUM_FILES,
    output_path: Path = DEFAULT_CHECKSUMS_OUTPUT,
) -> list[str]:
    """Compute SHA-256 digests for existing files and write them to ``output_path``."""
    lines: list[str] = []
    for path in files:
        if path.exists():
            digest = _sha256_file(path)
            line = f"{digest}  {path.name}"
            lines.append(line)
            print(line)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return lines


def _normalize_tag(version: str) -> str:
    return version if version.startswith("v") else f"v{version}"


def _read_pyproject_version(pyproject_path: Path) -> str:
    with open(pyproject_path, "rb") as f:
        data = tomllib.load(f)
    project = data.get("project", {})
    if isinstance(project, dict):
        return str(project.get("version", "")).strip()
    return ""


def resolve_release_tag(
    input_tag: str = "",
    ref_name: str = "",
    ref_type: str = "",
    pyproject_path: Path = DEFAULT_PYPROJECT_PATH,
    version_path: Path = DEFAULT_VERSION_PATH,
) -> str:
    """Resolve the release tag from workflow inputs, git ref, pyproject.toml, or _version.py."""
    input_clean = input_tag.strip()
    if input_clean:
        return input_clean

    ref_clean = ref_name.strip()
    if ref_type.strip() == "tag" and ref_clean:
        return ref_clean

    if pyproject_path.exists():
        try:
            ver = _read_pyproject_version(pyproject_path)
            if ver:
                return _normalize_tag(ver)
        except Exception as exc:
            print(
                f"Warning: Failed to parse {pyproject_path}: {exc}",
                file=sys.stderr,
            )

    if version_path.exists():
        try:
            with open(version_path, encoding="utf-8") as f:
                for line in f:
                    line_clean = line.strip()
                    if line_clean.startswith("__version__"):
                        ver = line_clean.split("=", 1)[1].strip().strip('"').strip("'")
                        if ver:
                            return _normalize_tag(ver)
        except Exception as exc:
            print(f"[Warning] Failed reading {version_path}: {exc}", file=sys.stderr)

    raise ValueError(
        "Unable to resolve release version. Neither input tag/ref, pyproject.toml, "
        "nor src/dokkan_eza_link_farmer/_version.py provided a valid version string."
    )


def extract_changelog_section(changelog_content: str, tag: str) -> str:
    """Extract the changelog section matching ``tag`` (or the first section as fallback)."""
    clean_num = tag.lstrip("v")
    for candidate in (tag, clean_num):
        pattern = rf"## \[{re.escape(candidate)}\][^\n]*\n(.*?)(?=\n## \[|\Z)"
        match = re.search(pattern, changelog_content, re.DOTALL)
        if match:
            return match.group(1).strip()

    fallback = re.search(r"## \[[^\]]+\][^\n]*\n(.*?)(?=\n## \[|\Z)", changelog_content, re.DOTALL)
    return fallback.group(1).strip() if fallback else changelog_content


def build_release_notes(
    changelog_content: str,
    tag: str,
    checksums_path: Path | None = DEFAULT_CHECKSUMS_OUTPUT,
    vt_analysis: str = "",
) -> str:
    """Build full release notes with Verification & Security checksums and VirusTotal links."""
    release_notes = extract_changelog_section(changelog_content, tag)

    sec_lines = ["\n\n## Verification & Security\n\n"]
    if checksums_path is not None and checksums_path.exists():
        checksums = checksums_path.read_text(encoding="utf-8").strip()
        sec_lines.append(f"### SHA-256 Checksums\n```text\n{checksums}\n```\n\n")

    vt_clean = vt_analysis.strip()
    if vt_clean:
        sec_lines.append("### VirusTotal Analysis Reports\n")
        for raw_item in vt_clean.split(","):
            item = raw_item.strip()
            if "=" not in item:
                continue
            fname, url = item.split("=", 1)
            clean_fname = os.path.basename(fname.strip())
            ratio = ""
            if "|" in url:
                url, ratio = url.split("|", 1)
            link_text = f"VirusTotal Report ({ratio})" if ratio else "VirusTotal Report"
            sec_lines.append(f"- **{clean_fname}**: [{link_text}]({url.strip()})\n")

    return release_notes + "".join(sec_lines)


def _cmd_checksums(args: argparse.Namespace) -> int:
    files = [Path(p) for p in args.files] if args.files else list(DEFAULT_CHECKSUM_FILES)
    generate_checksums(files=files, output_path=Path(args.output))
    return 0


def _cmd_release_notes(args: argparse.Namespace) -> int:
    try:
        tag = resolve_release_tag(
            input_tag=args.input_tag,
            ref_name=args.ref_name,
            ref_type=args.ref_type,
            pyproject_path=Path(args.pyproject),
            version_path=Path(args.version_file),
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    changelog_content = Path(args.changelog).read_text(encoding="utf-8")
    notes = build_release_notes(
        changelog_content=changelog_content,
        tag=tag,
        checksums_path=Path(args.checksums),
        vt_analysis=args.vt_analysis,
    )
    Path(args.output).write_text(notes, encoding="utf-8")

    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as out:
            out.write(f"version={tag}\n")

    return 0


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for release artifact helpers."""
    parser = argparse.ArgumentParser(description="Generate release checksums and release notes.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    cs_parser = subparsers.add_parser("checksums", help="Generate SHA256SUMS.txt")
    cs_parser.add_argument("files", nargs="*", help="Files to hash")
    cs_parser.add_argument("--output", default=str(DEFAULT_CHECKSUMS_OUTPUT))
    cs_parser.set_defaults(func=_cmd_checksums)

    rn_parser = subparsers.add_parser("release-notes", help="Generate RELEASE_NOTES.md")
    rn_parser.add_argument("--input-tag", default=os.environ.get("INPUT_TAG_NAME", ""))
    rn_parser.add_argument("--ref-name", default=os.environ.get("REF_NAME", ""))
    rn_parser.add_argument("--ref-type", default=os.environ.get("REF_TYPE", ""))
    rn_parser.add_argument("--vt-analysis", default=os.environ.get("VT_ANALYSIS", ""))
    rn_parser.add_argument("--changelog", default=str(DEFAULT_CHANGELOG_PATH))
    rn_parser.add_argument("--checksums", default=str(DEFAULT_CHECKSUMS_OUTPUT))
    rn_parser.add_argument("--pyproject", default=str(DEFAULT_PYPROJECT_PATH))
    rn_parser.add_argument("--version-file", default=str(DEFAULT_VERSION_PATH))
    rn_parser.add_argument("--output", default=str(DEFAULT_RELEASE_NOTES_OUTPUT))
    rn_parser.add_argument("--github-output", default=os.environ.get("GITHUB_OUTPUT", ""))
    rn_parser.set_defaults(func=_cmd_release_notes)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
