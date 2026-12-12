"""Generator and validator script for Dokkan-Scouter architecture SVG diagrams.

Produces lightweight, infinite-resolution vector SVGs with CSS-animated dashed
flow lines, native font stacks, and accessible metadata.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

DOCS_DIR = Path(__file__).resolve().parents[1] / "docs"

PIPELINE_SVG_CONTENT = r"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 430" role="img" aria-label="Dokkan-Scouter 5-Layer Architecture Pipeline: ui/ dispatches through core/BotEngine to stateless automation/tasks/ and automation/endgame/, which pair Vision/StateDetector over ADB with the pure ai/solver/ backed by integrations/dokkandb/.">
  <style>
    .flow { fill: none; stroke-width: 2.2; stroke-linecap: round; stroke-dasharray: 7 7; animation: dokkanflow .7s linear infinite; }
    @keyframes dokkanflow { to { stroke-dashoffset: -14; } }
    @media (prefers-reduced-motion: reduce) { .flow { animation: none; } }
    .node { fill: #0e1322; stroke-width: 1.6; }
    .main { font: 600 13.5px ui-sans-serif, -apple-system, 'Segoe UI', Roboto, sans-serif; fill: #f8fafc; text-anchor: middle; }
    .sub { font: 400 11px ui-sans-serif, -apple-system, 'Segoe UI', Roboto, sans-serif; fill: #94a3b8; text-anchor: middle; }
    .edgelabel { font: 600 11px ui-sans-serif, -apple-system, 'Segoe UI', Roboto, sans-serif; }
    .tag { font: 700 11px ui-sans-serif, -apple-system, 'Segoe UI', Roboto, sans-serif; letter-spacing: 2.2px; fill: #38bdf8; }
    .caption { font: 400 11.5px ui-sans-serif, -apple-system, 'Segoe UI', Roboto, sans-serif; fill: #94a3b8; text-anchor: middle; }
  </style>
  <defs>
    <linearGradient id="edge" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#f59e0b"/>
      <stop offset=".45" stop-color="#38bdf8"/>
      <stop offset="1" stop-color="#34d399"/>
    </linearGradient>
    <marker id="headCyan" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M0,0 L10,5 L0,10 z" fill="#38bdf8"/>
    </marker>
    <marker id="headEmerald" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M0,0 L10,5 L0,10 z" fill="#34d399"/>
    </marker>
    <marker id="headAmber" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M0,0 L10,5 L0,10 z" fill="#fbbf24"/>
    </marker>
    <marker id="headBlurple" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M0,0 L10,5 L0,10 z" fill="#818cf8"/>
    </marker>
  </defs>

  <!-- Card Canvas -->
  <rect x="4" y="4" width="872" height="422" rx="16" fill="#080c16" stroke="url(#edge)" stroke-width="1.6"/>

  <!-- Brand Header -->
  <rect x="34" y="24" width="32" height="32" rx="8" fill="#131b2e" stroke="url(#edge)" stroke-width="1.4"/>
  <text x="50" y="46" font-family="ui-sans-serif, -apple-system, 'Segoe UI', Roboto, sans-serif" font-size="14" font-weight="900" fill="#f59e0b" text-anchor="middle">DK</text>
  <text x="78" y="47" font-family="ui-sans-serif, -apple-system, 'Segoe UI', Roboto, sans-serif" font-size="18" font-weight="800" letter-spacing="1.2" fill="url(#edge)">DOKKAN-SCOUTER</text>
  <text class="tag" x="352" y="45">&#183; 5-LAYER ARCHITECTURE PIPELINE</text>

  <!-- Row 1: UI -> Core -> Automation -> Vision -> ADB -->
  <rect class="node" x="28" y="88" width="136" height="58" rx="11" stroke="#38bdf8"/>
  <text class="main" x="96" y="112">ui/</text>
  <text class="sub" x="96" y="130">CLI &#183; wizards &#183; Panels</text>

  <rect class="node" x="196" y="88" width="144" height="58" rx="11" stroke="#38bdf8"/>
  <text class="main" x="268" y="112">core/</text>
  <text class="sub" x="268" y="130">BotEngine &#183; Catalogs &#183; Storage</text>

  <rect class="node" x="372" y="88" width="164" height="58" rx="11" stroke="#34d399"/>
  <text class="main" x="454" y="112">automation/tasks/</text>
  <text class="sub" x="454" y="130">EZA &#183; Link &#183; Stage &#183; Box</text>

  <rect class="node" x="568" y="88" width="148" height="58" rx="11" stroke="#34d399"/>
  <text class="main" x="642" y="112">automation/vision/</text>
  <text class="sub" x="642" y="130">Vision &#183; StateDetector</text>

  <rect class="node" x="748" y="88" width="104" height="58" rx="11" stroke="#818cf8"/>
  <text class="main" x="800" y="112">ADB</text>
  <text class="sub" x="800" y="130">client &#183; discovery</text>

  <!-- Row 1 Connectors -->
  <path class="flow" d="M164,117 L190,117" stroke="#38bdf8" marker-end="url(#headCyan)"/>
  <path class="flow" d="M340,117 L366,117" stroke="#38bdf8" marker-end="url(#headCyan)"/>
  <path class="flow" d="M536,117 L562,117" stroke="#34d399" marker-end="url(#headEmerald)"/>
  <path class="flow" d="M716,117 L742,117" stroke="#818cf8" marker-end="url(#headBlurple)"/>

  <!-- Row 2: Endgame & Pure AI Solver -->
  <rect class="node" x="230" y="250" width="196" height="58" rx="11" stroke="#34d399"/>
  <text class="main" x="328" y="274">automation/endgame/</text>
  <text class="sub" x="328" y="292">Runner &#183; nav &#183; telemetry</text>

  <rect class="node" x="466" y="250" width="184" height="58" rx="11" stroke="#fbbf24"/>
  <text class="main" x="558" y="274">ai/</text>
  <text class="sub" x="558" y="292">Solver &#183; Combat &#183; Telemetry</text>

  <rect class="node" x="690" y="250" width="162" height="58" rx="11" stroke="#818cf8"/>
  <text class="main" x="771" y="274">integrations/</text>
  <text class="sub" x="771" y="292">DokkanDB &#183; DokkanInfo</text>

  <!-- Cross-row Connectors -->
  <path class="flow" d="M268,146 L268,244" stroke="#38bdf8" marker-end="url(#headCyan)"/>
  <path class="flow" d="M426,279 L460,279" stroke="#fbbf24" marker-end="url(#headAmber)"/>
  <path class="flow" d="M650,279 L684,279" stroke="#818cf8" marker-end="url(#headBlurple)"/>
  <path class="flow" d="M410,250 C460,200 580,200 626,152" stroke="#34d399" marker-end="url(#headEmerald)"/>

  <!-- Footer Caption -->
  <text class="caption" x="440" y="380">Strict 5-Layer Architecture &#183; Pure ai/ Solver &#183; Stateless Tick Tasks &#183; Automated AST &amp; Matrix Gates</text>
</svg>
"""


def generate_diagrams() -> None:
    """Write and validate architecture SVG diagrams under docs/."""
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    target = DOCS_DIR / "architecture_pipeline.svg"
    ET.fromstring(PIPELINE_SVG_CONTENT)  # noqa: S314
    target.write_text(PIPELINE_SVG_CONTENT.strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    generate_diagrams()
