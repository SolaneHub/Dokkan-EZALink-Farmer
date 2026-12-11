<p align="center">
  <img src="docs/github/official_banner.png" alt="Dokkan-Scouter — Dragon Ball Z Dokkan Battle Automation" width="100%">
</p>

<h1 align="center">Dokkan-Scouter — DBZ Dokkan Battle Automation</h1>

<p align="center">
  <strong>An autonomous, high-performance companion bringing computer-vision farming, character box scanning, and deterministic AI team building to <em>Dragon Ball Z: Dokkan Battle</em>.</strong>
</p>

<p align="center">
  <a href="https://github.com/SolaneHub/Dokkan-Scouter/releases"><img src="https://img.shields.io/badge/release-v3.8.0-blue.svg" alt="Release"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.12%2B-blue.svg" alt="Python"></a>
  <a href="https://github.com/SolaneHub/Dokkan-Scouter/releases"><img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg" alt="Platform"></a>
  <a href="https://github.com/astral-sh/ruff"><img src="https://img.shields.io/badge/code%20style-ruff-000000.svg" alt="Code Style: Ruff"></a>
  <a href="https://github.com/microsoft/pyright"><img src="https://img.shields.io/badge/type%20checked-pyright-green.svg" alt="Type Checked: Pyright"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT%20with%20Attribution-yellow.svg" alt="License: MIT with Attribution"></a>
  <a href="#security"><img src="https://img.shields.io/badge/VirusTotal-Transparent%20Audit-blue.svg?logo=virustotal" alt="VirusTotal: Transparent Audit"></a>
</p>

<p align="center">
  <a href="https://github.com/SolaneHub/Dokkan-Scouter/releases/latest">
    <img src="https://img.shields.io/badge/Download-Latest%20Release-5865F2?style=for-the-badge&logo=github&logoColor=white" alt="Download Latest Release">
  </a>
</p>

<p align="center">
  <a href="#quick-start">Quick Start</a> •
  <a href="#cli-controls">CLI Controls</a> •
  <a href="#automation-matrix">Automation Matrix</a> •
  <a href="#development">Development</a> •
  <a href="#security">Security</a> •
  <a href="#license">License</a>
</p>

---

<h2 id="quick-start">🚀 Quick Start</h2>

1. **Download**: Grab the latest release archive (`dokkan-scouter-windows.zip`, `dokkan-scouter-macos.zip`, or `dokkan-scouter-linux-x64.zip`) from [Releases](https://github.com/SolaneHub/Dokkan-Scouter/releases/latest) and extract it.
2. **Launch**: Run `Dokkan-Scouter` (or `uv run python -m dokkan_scouter` from source).
3. **Connect & Farm**: Start your Android emulator (BlueStacks, LDPlayer, MuMu 12) or connect a phone via USB/Wireless ADB. The bot auto-detects your device and opens the interactive terminal menu.

---

<h2 id="cli-controls">🎛️ CLI & Interactive Controls</h2>

Run interactively with no flags or invoke any mode directly from the command line:

| Option / Flag | Default / Argument | Functionality & Action |
| :--- | :--- | :--- |
| **`--eza [LVL]`** | `999` | Continuously climbs Extreme Z-Battles up to the target level for infinite Platinum Hercule Statues |
| **`--link [N]`** | Unlimited | Runs Link Level farming for `N` runs (or until stamina is depleted) with automatic deck rotation |
| **`--ur` / `--lr`** | Both active | Filters box units by UR and/or LR rarity during Link Level deck rotation |
| **`--stage [N]` / `--farm`** | Unlimited | Repeatedly clears the currently selected stage for `N` runs or until stamina runs out |
| **`--scan-box [N]`** | Full Box | Scrolls the character box, extracts cards via RapidOCR, and enriches `user_box.json` with DokkanDB metadata |
| **`--challenge [EVT]`** | Interactive | Synthesizes deterministic endgame teams and solves multi-mission constraints from your scanned box |
| **`--boost` / `--no-boost`** | Config | Toggles Boost energy multiplier on or off for Link Level runs |
| **`--scrcpy`** | *(Action)* | Launches a low-latency desktop screen mirroring window for your connected Android device |
| **`--doctor` / `--devices`** | *(Diagnostics)* | Verifies ADB, `scrcpy`, OS paths, and lists all detected USB/emulator/wireless devices |
| **`--check-updates`** | *(Action)* | Checks GitHub Releases API for newer verified versions |
| **`--lang {en,it}` / `--config`** | Auto / `settings.yaml` | Overrides interface language (`en`/`it`) or selects a custom YAML configuration file |

> [!TIP]
> For the complete flag reference and workflow examples, see [docs/COMMANDS.md](docs/COMMANDS.md) (English) or [docs/COMMANDS.it.md](docs/COMMANDS.it.md) (Italiano).

---

<h2 id="automation-matrix">🎮 Automation Matrix</h2>

Each mode runs stateless per tick over ADB + OpenCV/RapidOCR with automatic crash recovery (`auto_restart_app`):

| Mode | Target Stage / Event | In-Game Action | Stamina | Deck & Recovery Behavior |
| :--- | :--- | :--- | :---: | :--- |
| **EZA 999 (Zeni Farm)** | Selected Z-Battle (< Lv. 999) | Auto-climbs consecutive Z-Battle levels | **0 STA** | Preserves current team, selects friend leaders, recovers on crash |
| **Link Leveling (Quest 39-3 / 35-1)** | Story Area 39-3 (5 fights) / 35-1 (4 fights) | Rapid *Attempt Again* looping + Incredible Gems | 25–40 STA | Cumulative `--ur`/`--lr` filters, swaps maxed units, optional Aged Meat refill |
| **Link Leveling (Chamber)** | *Chamber of Spirit and Time* (SUPER) | Clears daily *1. Saiyan Training* event | 40 STA | Applies *Released* + *Level Up Possible* filters on Run 1 |
| **Character Box Scanner** | Character List (Box) | Calibrated grid scrolling, RapidOCR & rainbow detection | **0 STA** | Syncs DokkanDB passives, categories & links into `user_box.json` |
| **AI Team & Mission Solver** | Red Zone / Supreme Battle Spectacle / EZA | Deterministic team synthesis + optional live `EndgameRunner` | **0 STA** | Slot 1 tank validation, rotation optimization, episodic post-defeat retry |

> [!NOTE]
> Both **English** and **Italian** interfaces are supported (`assets/locales/en.yaml`, `it.yaml`), with zero-latency phone mirroring available via `--scrcpy`.

---

<h2 id="development">🛠️ Development Guide</h2>

This project uses [`uv`](https://github.com/astral-sh/uv) for dependency management and execution.

```bash
# Sync virtual environment
uv sync

# Fast verification (ruff lint/format, pyright strict, AST/version/persistence gates, fast tests)
uv run python tools/run_matrix.py --tier fast

# Full release verification (fast + solver/vision benchmarks, CI invariants, slow E2E tests)
uv run python tools/run_matrix.py --tier release

# Build standalone distribution
uv run python build_exe.py
```

Detailed architectural blueprints and system contracts are documented in [ARCHITECTURE.md](ARCHITECTURE.md). For contributor guidelines and agent directives, refer to [AGENTS.md](AGENTS.md).

---

<h2 id="security">🔒 Security & Verification</h2>

Release archives are built in clean, isolated virtual machines via GitHub Actions ([.github/workflows/release.yml](.github/workflows/release.yml)) and ship with cryptographic `SHA256SUMS.txt`, GitHub Build Provenance Attestations, and VirusTotal scan links in every release note:

| Artifact | Platform | Verification |
| :--- | :--- | :--- |
| **`dokkan-scouter-windows.zip`** | Windows (x64) | SHA-256 + Build Attestation + VirusTotal |
| **`dokkan-scouter-macos.zip`** | macOS | SHA-256 + Build Attestation + VirusTotal |
| **`dokkan-scouter-linux-x64.zip`** | Linux (x64) | SHA-256 + Build Attestation + VirusTotal |

Verify a downloaded archive locally against the release `SHA256SUMS.txt`:

```powershell
# Windows (PowerShell)
Get-FileHash .\dokkan-scouter-windows.zip -Algorithm SHA256
```

```bash
# macOS / Linux
shasum -a 256 dokkan-scouter-*.zip
```

> [!NOTE]
> Unsigned PyInstaller binaries can occasionally trigger generic cloud ML heuristics on Windows Defender (e.g. `!ml`). The project is 100% open-source, strictly local, and collects zero telemetry—see [SECURITY.md](SECURITY.md) and [PRIVACY.md](PRIVACY.md).

---

<h2 id="license">📜 License</h2>

Licensed under the **[MIT License (with Attribution)](LICENSE)**. See [LICENSE](LICENSE), [PRIVACY.md](PRIVACY.md), and [TERMS.md](TERMS.md) for complete details.

*Dragon Ball Z: Dokkan Battle* is a trademark of BIRD STUDIO / SHUEISHA, TOEI ANIMATION, BANDAI NAMCO Entertainment Inc., and Akatsuki Inc. This project is an unofficial community tool.
