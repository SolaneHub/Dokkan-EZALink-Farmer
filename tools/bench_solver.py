#!/usr/bin/env python3
"""Micro-benchmark standalone CLI tool for DokkanConstraintSolver latency & throughput.

Measures:
1. Synthetic 100-card box solve latency (target: < 15.0 ms).
2. Realistic 100-card box with full passive/SA texts derived from
   ``tests/fixtures/sample_user_box.json`` against a multi-phase endgame boss (target: < 35.0 ms).
3. Damage calculation throughput using calculate_damage_taken (target: > 100,000 calcs/sec).

Exits with code 0 if all performance targets are met, 1 otherwise.
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from dokkan_eza_link_farmer.ai.models.boss_models import BossEnemy, BossPhase, BossStage
from dokkan_eza_link_farmer.ai.models.card_models import (
    CardForm,
    DokkanCard,
    LeaderSkillSpec,
    PassiveTags,
)
from dokkan_eza_link_farmer.ai.solver.engine import DokkanConstraintSolver, calculate_damage_taken

_IS_CI = bool(os.environ.get("CI"))
TARGET_SOLVE_MS = 30.0 if _IS_CI else 15.0
TARGET_RICH_SOLVE_MS = 200.0 if _IS_CI else 35.0
TARGET_THROUGHPUT_CALCS_PER_SEC = 100_000.0

_RICH_PASSIVE_TEMPLATES: tuple[tuple[str, str], ...] = (
    (
        (
            "*Basic effect(s)*\n"
            "- Ki +4 and ATK & DEF +300%\n"
            "- Guards all attacks\n"
            "- Damage reduction rate 50%\n"
            "*When attacking with 18 or more Ki*\n"
            "- Launches an additional Super Attack; medium chance of evading enemy's attack\n"
            "*For every attack received*\n"
            "- ATK & DEF +20% (up to 100%)"
        ),
        "Greatly raises ATK & DEF and causes mega-colossal damage to enemy",
    ),
    (
        (
            "*Activates the Entrance Animation upon the character's entry*\n"
            "- {passiveImg:once}Guards all attacks and damage reduction rate 40% for 4 turns\n"
            "*Basic effect(s)*\n"
            "- ATK & DEF +250%; high chance of evading enemy's attack\n"
            "*As the 2nd or 3rd attacker in a turn*\n"
            "- Launches an additional Super Attack"
        ),
        "Greatly raises DEF for 1 turn and causes colossal damage",
    ),
    (
        (
            "*Basic effect(s)*\n"
            "- ATK & DEF +220%; damage reduction rate 30%\n"
            "*When 5 or more Extreme Class allies are on the team*\n"
            "- Damage reduction rate +40% and guards all attacks\n"
            "*With 6 or more Ki Spheres obtained*\n"
            "- High chance of performing a critical hit"
        ),
        "Massively raises ATK & DEF for 1 turn and lowers enemy ATK",
    ),
    (
        (
            "*Basic effect(s)*\n"
            "- ATK & DEF +200%; great chance of evading enemy's attack\n"
            "- All allies' Ki +3 and ATK & DEF +50%\n"
            "*When receiving an attack*\n"
            "- DEF +100% and launches an additional Super Attack"
        ),
        "Raises DEF for 3 turns and causes supreme damage",
    ),
    (
        (
            "*Basic effect(s)*\n"
            "- ATK & DEF +280%; damage reduction rate 60%; guards all attacks\n"
            "*As the 1st attacker in a turn*\n"
            "- Damage reduction rate +20%\n"
            '*When facing a "Pure Saiyans" Category enemy*\n'
            "- Launches an additional Super Attack"
        ),
        "Raises ATK & DEF and causes mega-colossal damage",
    ),
)


def generate_benchmark_box(size: int = 100, seed: int = 42) -> list[DokkanCard]:
    """Generates a synthetic, deterministic box of Dokkan cards with structured tags."""
    del seed
    categories_pool = [
        ("Pure Saiyans", 1),
        ("Hybrid Saiyans", 2),
        ("Realm of Gods", 8),
        ("Majin Buu Saga", 9),
        ("Movie Heroes", 29),
        ("Future Saga", 19),
        ("Universal Survival Saga", 15),
        ("Androids/Cell Saga", 38),
        ("Movie Bosses", 30),
        ("Time Travelers", 17),
    ]
    element_classes = [
        (10, "Super"),
        (11, "Super"),
        (12, "Super"),
        (13, "Super"),
        (14, "Super"),
        (20, "Extreme"),
        (21, "Extreme"),
        (22, "Extreme"),
        (23, "Extreme"),
        (24, "Extreme"),
    ]

    cards: list[DokkanCard] = []
    for i in range(size):
        card_id = 1000 + i
        elem, c_class = element_classes[i % len(element_classes)]
        primary_cat = categories_pool[i % len(categories_pool)]
        secondary_cat = categories_pool[(i * 3 + 1) % len(categories_pool)]

        cat_names = [primary_cat[0]]
        cat_ids = [primary_cat[1]]
        if secondary_cat[1] != primary_cat[1]:
            cat_names.append(secondary_cat[0])
            cat_ids.append(secondary_cat[1])

        is_leader = i < 10
        leader_spec = (
            LeaderSkillSpec(
                main_category_ids=[primary_cat[1]],
                extra_category_ids=[],
                base_boost_pct=200.0,
                extra_boost_pct=0.0,
            )
            if is_leader
            else None
        )
        leader_skill_str = (
            f"{primary_cat[0]} Category Ki +3, HP, ATK & DEF +200%" if is_leader else ""
        )

        has_guard = (i % 3 == 0) or is_leader
        dr_base = 50 if (i % 4 == 0) else (30 if i % 2 == 0 else 0)
        dodge_chance = 50 if (i % 5 == 0) else 0

        cards.append(
            DokkanCard(
                id=card_id,
                name=f"Bench Warrior #{card_id}",
                element=elem,
                card_class=c_class,
                categories=cat_names,
                category_ids=cat_ids,
                leader_skill=leader_skill_str,
                leader_spec=leader_spec,
                passive_skill="",
                base_form=CardForm(
                    form_id=card_id,
                    form_index=0,
                    form_name=f"Bench Warrior #{card_id}",
                    element=elem,
                    passive_tags=PassiveTags(
                        slot1_viable=has_guard and dr_base >= 30,
                        has_guard=has_guard,
                        pre_hit_guard=has_guard,
                        dr_base_percent=dr_base,
                        pre_hit_dr_percent=dr_base,
                        dodge_chance_percent=dodge_chance,
                        team_conditional_buffs=[],
                    ),
                ),
            )
        )
    return cards


def generate_realistic_benchmark_box(size: int = 100) -> tuple[list[DokkanCard], BossStage, float]:
    """Builds a 100-card box with full passive/SA texts seeded from tests/fixtures/sample_user_box.json.

    Returns `(cards, boss_stage, build_time_ms)`.
    """
    fixture_path = (
        Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "sample_user_box.json"
    )
    raw_cards: list[dict[str, Any]] = []
    if fixture_path.exists():
        data = json.loads(fixture_path.read_text(encoding="utf-8"))
        raw_cards = [c for c in data.get("cards", []) if isinstance(c, dict)]

    t_build_start = time.perf_counter()
    cards: list[DokkanCard] = []
    shared_cats = [
        "Pure Saiyans",
        "Super Saiyans",
        "Realm of Gods",
        "Movie Heroes",
        "Fused Fighters",
    ]
    shared_cat_ids = [17, 18, 10, 14, 85]

    for i in range(size):
        tpl = raw_cards[i % len(raw_cards)] if raw_cards else {}
        base_passive = str(tpl.get("passive_skill") or "")
        rich_passive, rich_sa = _RICH_PASSIVE_TEMPLATES[i % len(_RICH_PASSIVE_TEMPLATES)]
        passive_text = f"{base_passive}\n{rich_passive}" if base_passive else rich_passive
        sa_text = str(tpl.get("super_attack") or rich_sa)
        elem = int(tpl.get("element") or (10 + (i % 5) if i % 2 == 0 else 20 + (i % 5)))
        cats = list(tpl.get("categories") or []) or shared_cats[:3]
        cat_ids = list(tpl.get("category_ids") or []) or shared_cat_ids[:3]
        if 17 not in cat_ids:
            cat_ids.append(17)
            cats.append("Pure Saiyans")

        is_lead = i < 8
        lead_spec = (
            LeaderSkillSpec(
                main_category_ids=[17, 18],
                extra_category_ids=[10, 14],
                base_boost_pct=170.0,
                extra_boost_pct=30.0,
            )
            if is_lead
            else None
        )
        lead_str = (
            str(
                tpl.get("leader_skill")
                or '"Pure Saiyans" or "Super Saiyans" Category Ki +3 and HP, ATK & DEF +170%, '
                'plus an additional +30% for "Realm of Gods"'
            )
            if is_lead
            else str(tpl.get("leader_skill") or "")
        )
        cards.append(
            DokkanCard(
                id=20_000 + i,
                name=f"{tpl.get('name', 'Warrior')} Bench-{i}",
                subname=f"Variant {i}",
                rarity=int(tpl.get("rarity") or (5 if i % 2 == 0 else 4)),
                element=elem,
                leader_skill=lead_str,
                leader_spec=lead_spec,
                passive_skill=passive_text,
                super_attack=sa_text,
                categories=cats,
                category_ids=cat_ids,
                links=list(
                    tpl.get("links")
                    or ["Super Saiyan", "Prepared for Battle", "Fierce Battle", "Legendary Power"]
                ),
                is_rainbow=True,
                potential_percent=100,
                has_eza=(i % 3 == 0),
                is_eza=(i % 3 == 0),
                active_skill_effect="Performs Active Skill" if i % 4 == 0 else "",
            )
        )
    build_ms = (time.perf_counter() - t_build_start) * 1000.0

    stage = BossStage(
        stage_id=9001,
        event_id=900,
        stage_name="Endgame Benchmark Gauntlet",
        event_name="Red Zone",
        difficulty=10,
        phases=[
            BossPhase(
                phase_index=1,
                element=22,
                element_name="Extreme INT",
                atk=450_000,
                estimated_sa_damage=1_350_000,
                has_aoe=True,
                bosses=[
                    BossEnemy(
                        card_id=901, name="Super Buu", element=22, categories=["Majin Buu Saga"]
                    )
                ],
            ),
            BossPhase(
                phase_index=2,
                element=21,
                element_name="Extreme TEQ",
                atk=650_000,
                estimated_sa_damage=1_950_000,
                locks_slots=True,
                bosses=[
                    BossEnemy(
                        card_id=902,
                        name="Broly",
                        element=21,
                        categories=["Movie Bosses", "Pure Saiyans"],
                    )
                ],
            ),
            BossPhase(
                phase_index=3,
                element=23,
                element_name="Extreme STR",
                atk=900_000,
                estimated_sa_damage=2_700_000,
                cancels_dodge=True,
                bosses=[
                    BossEnemy(
                        card_id=903, name="Beast Enemy", element=23, categories=["Pure Saiyans"]
                    )
                ],
            ),
        ],
    )
    return cards, stage, build_ms


def _measure_solve(
    solver: DokkanConstraintSolver,
    box: list[DokkanCard],
    boss_stage: BossStage | None = None,
    iterations: int = 40,
) -> tuple[float, float, float, Any]:
    res = solver.solve(box, boss_stage=boss_stage)
    for _ in range(5):
        solver.solve(box, boss_stage=boss_stage)

    solve_times: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        res = solver.solve(box, boss_stage=boss_stage)
        solve_times.append(time.perf_counter() - t0)

    median_ms = statistics.median(solve_times) * 1000.0
    return median_ms, min(solve_times) * 1000.0, max(solve_times) * 1000.0, res


def run_benchmark() -> int:
    """Executes both solver micro-benchmarks and damage throughput benchmark."""
    console = Console()
    console.print(
        Panel.fit(
            "[bold cyan]Dokkan Battle AI Constraint Solver Micro-Benchmark[/bold cyan]\n"
            "[dim]Measures synthetic & realistic passive solve latency and damage throughput[/dim]",
            border_style="cyan",
        )
    )

    solver = DokkanConstraintSolver()

    # Scenario 1: Synthetic 100-card box (baseline)
    box_synth = generate_benchmark_box(size=100, seed=42)
    median1_ms, min1_ms, max1_ms, res1 = _measure_solve(solver, box_synth, boss_stage=None)

    # Scenario 2: Realistic 100-card box with full passive texts & multi-phase boss
    box_real, boss_real, build_real_ms = generate_realistic_benchmark_box(size=100)
    median2_ms, min2_ms, max2_ms, res2 = _measure_solve(solver, box_real, boss_stage=boss_real)

    # Scenario 3: Damage simulation throughput
    sim_iterations = 250_000
    for _ in range(2_000):
        calculate_damage_taken(
            2_500_000,
            type_matchup=0,
            dr_pct=50,
            def_stat=300_000,
            has_passive_guard=True,
        )

    t0_sim = time.perf_counter()
    for _ in range(sim_iterations):
        calculate_damage_taken(
            2_500_000,
            type_matchup=0,
            dr_pct=50,
            def_stat=300_000,
            has_passive_guard=True,
        )
    sim_elapsed = time.perf_counter() - t0_sim
    throughput = sim_iterations / sim_elapsed if sim_elapsed > 0 else 0.0

    solve1_passed = median1_ms < TARGET_SOLVE_MS
    solve2_passed = median2_ms < TARGET_RICH_SOLVE_MS
    throughput_passed = throughput > TARGET_THROUGHPUT_CALCS_PER_SEC
    teams_valid = len(res1.team_cards) == 6 and len(res2.team_cards) == 6
    all_passed = solve1_passed and solve2_passed and throughput_passed and teams_valid

    table = Table(title="Micro-Benchmark Performance Metrics", border_style="blue")
    table.add_column("Benchmark Metric", style="bold white")
    table.add_column("Target Spec", justify="right")
    table.add_column("Measured Value", justify="right")
    table.add_column("Status", justify="center")

    table.add_row(
        "Scenario 1: Synthetic Box Solve (Median)",
        f"< {TARGET_SOLVE_MS:.1f} ms",
        f"{median1_ms:.2f} ms [dim](min: {min1_ms:.2f}ms, max: {max1_ms:.2f}ms)[/dim]",
        "[bold green]PASS[/bold green]" if solve1_passed else "[bold red]FAIL[/bold red]",
    )
    table.add_row(
        "Scenario 2: Rich Passive + Boss Solve (Median)",
        f"< {TARGET_RICH_SOLVE_MS:.1f} ms",
        f"{median2_ms:.2f} ms [dim](min: {min2_ms:.2f}ms, max: {max2_ms:.2f}ms; pre-parse: {build_real_ms:.1f}ms/100c)[/dim]",
        "[bold green]PASS[/bold green]" if solve2_passed else "[bold red]FAIL[/bold red]",
    )
    table.add_row(
        "Damage Engine Throughput",
        f"> {TARGET_THROUGHPUT_CALCS_PER_SEC:,.0f} calcs/s",
        f"{throughput:,.0f} calcs/s",
        "[bold green]PASS[/bold green]" if throughput_passed else "[bold red]FAIL[/bold red]",
    )
    table.add_row(
        "Synthesized Teams Validity",
        "6 + 6 unique units",
        f"{len(res1.team_cards)} + {len(res2.team_cards)} units",
        "[bold green]PASS[/bold green]" if teams_valid else "[bold red]FAIL[/bold red]",
    )

    console.print(table)

    if all_passed:
        console.print(
            "\n[bold green][PASS] All mathematical solver performance targets satisfied successfully.[/bold green]\n"
        )
        return 0
    console.print(
        "\n[bold red][FAIL] Performance targets breached. Micro-benchmark failed.[/bold red]\n"
    )
    return 1


def main() -> None:
    sys.exit(run_benchmark())


if __name__ == "__main__":
    main()
