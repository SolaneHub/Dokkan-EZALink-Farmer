"""Offline CI Golden Corpus & Metamorphic Invariants test suite.

Runs 100% offline against ``tests/fixtures/mechanics_golden_corpus.json`` using an
in-memory DokkanDBStatsProtocol client — never touches the network or user cache.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from dokkan_scouter.ai.combat.card_heuristics import (
    get_defense_profile,
    resolve_phase_timed_defenses,
)
from dokkan_scouter.ai.combat.stats_engine import compute_defense_profile
from dokkan_scouter.ai.models.boss_models import BossPhase, BossStage
from dokkan_scouter.ai.models.card_models import DokkanCard
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec
from dokkan_scouter.ai.solver.gimmicks import build_stage_context
from dokkan_scouter.ai.solver.scoring import evaluate_card

_FIXTURE_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "mechanics_golden_corpus.json"
_AUDIT_PATH = Path(__file__).resolve().parents[3] / "tools" / "audit_dokkandb_mechanics.py"

_SPEC = importlib.util.spec_from_file_location("audit_dokkandb_mechanics", _AUDIT_PATH)
assert _SPEC is not None
assert _SPEC.loader is not None
_audit: Any = importlib.util.module_from_spec(_SPEC)
sys.modules["audit_dokkandb_mechanics"] = _audit
_SPEC.loader.exec_module(_audit)

ALL_21_ARCHETYPES: frozenset[str] = frozenset(
    {
        "Standard",
        "Transformation",
        "Reversible Exchange",
        "Domain",
        "Standby",
        "Revive",
        "Taunt",
        "Team-Conditional",
        "Enemy-Conditional",
        "Orb-Conditional",
        "Timed/Entrance",
        "On-Hit",
        "Slot-Restricted",
        "HP-Threshold Defense",
        "SA Nullification / Counter",
        "Active Delay (Usher)",
        "Giant / Rage",
        "Scouter / Foresight",
        "Defensive Rotation Support",
        "One-Way Exchange",
        "Pre-Attack-Only / First-Hit DR",
    }
)


class _InMemoryStatsClient:
    """Offline DokkanDBStatsProtocol backed strictly by the frozen golden corpus."""

    def __init__(self, entries: list[dict[str, Any]]) -> None:
        self._by_id: dict[int, dict[str, Any]] = {int(e["id"]): e for e in entries}

    def get_card(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        _ = (region, force_refresh, cache_only)
        entry = self._by_id.get(card_id)
        if not entry:
            return None
        c = entry["card"]
        return {"id": c["id"], "rarity": c.get("rarity", 5), "element": c.get("element", -1)}

    def get_card_stats_with_hp(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        _ = (region, force_refresh, cache_only)
        entry = self._by_id.get(card_id)
        return entry.get("stats_with_hp") if entry else None

    def get_card_calculator_passive(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        _ = (region, force_refresh, cache_only)
        entry = self._by_id.get(card_id)
        return entry.get("calculator_passive") if entry else None

    def get_link_skills_lv10(
        self,
        link_ids: list[int],
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[int, dict[str, Any]]:
        _ = (link_ids, region, force_refresh, cache_only)
        return {}


@pytest.fixture(scope="module")
def corpus_data() -> tuple[list[tuple[DokkanCard, dict[str, Any]]], _InMemoryStatsClient]:
    raw = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
    entries: list[dict[str, Any]] = raw["cards"]
    pairs = [(DokkanCard.from_dict(e["card"]), e["calculator_passive"]) for e in entries]
    return pairs, _InMemoryStatsClient(entries)


def _make_universal_lead(boost_pct: float, cat_ids: list[int]) -> DokkanCard:
    cid_list = cat_ids or [1]
    return DokkanCard(
        id=991000 + int(boost_pct),
        name=f"Corpus Lead {int(boost_pct)}%",
        element=10,
        card_class="Super",
        categories=["Realm of Gods", "Battle of Fate"],
        category_ids=cid_list,
        leader_spec=LeaderSkillSpec(
            main_category_ids=cid_list,
            base_boost_pct=int(boost_pct),
            hp_stat_pct=boost_pct,
            atk_stat_pct=boost_pct,
            def_stat_pct=boost_pct,
        ),
    )


def _build_endgame_stage() -> BossStage:
    return BossStage(
        stage_id=999901,
        event_id=9999,
        stage_name="Corpus Endgame 4-Phase",
        event_name="Red Zone",
        phases=[
            BossPhase(phase_index=1, element=3, estimated_sa_damage=1_400_000),
            BossPhase(phase_index=2, element=1, estimated_sa_damage=2_000_000, locks_slots=True),
            BossPhase(phase_index=3, element=4, estimated_sa_damage=2_500_000, cancels_dodge=True),
            BossPhase(phase_index=4, element=3, estimated_sa_damage=3_000_000),
        ],
    )


def test_golden_corpus_covers_all_21_archetypes(
    corpus_data: tuple[list[tuple[DokkanCard, dict[str, Any]]], _InMemoryStatsClient],
) -> None:
    pairs, _ = corpus_data
    covered: set[str] = set()
    for card, calc_passive in pairs:
        prof = get_defense_profile(card)
        covered.update(_audit.classify_card_archetypes(card, prof, calc_passive))
    missing = sorted(ALL_21_ARCHETYPES - covered)
    assert missing == [], f"Missing archetypes in golden corpus: {missing}"


def test_golden_corpus_structured_profile_invariants(
    corpus_data: tuple[list[tuple[DokkanCard, dict[str, Any]]], _InMemoryStatsClient],
) -> None:
    _, client = corpus_data

    p_ssbe = compute_defense_profile(1020341, lead_pct=200.0, client=client)
    assert p_ssbe.post_attack_dr == 50.0

    p_ui_ssbe = compute_defense_profile(1032921, lead_pct=200.0, client=client)
    assert p_ui_ssbe.post_attack_def > p_ui_ssbe.pre_attack_def

    p_str_ssbe = compute_defense_profile(1030571, lead_pct=200.0, client=client)
    assert p_str_ssbe.temp_pre_hit_dr > 0.0
    assert p_str_ssbe.pre_hit_dr == 0.0

    # timing=6 unconditional DEF (+50% when receiving an attack)
    p_a18 = compute_defense_profile(1013871, lead_pct=200.0, client=client)
    assert p_a18.post_attack_def > p_a18.pre_attack_def

    # timing=11 Slot 2/3 DR (causality_type=19, cau_val1 in {1, 2}) does not leak into pre_hit_dr
    p_jiren = compute_defense_profile(1029091, lead_pct=200.0, client=client)
    assert p_jiren.post_attack_dr > p_jiren.pre_hit_dr


def test_golden_corpus_metamorphic_invariants(
    corpus_data: tuple[list[tuple[DokkanCard, dict[str, Any]]], _InMemoryStatsClient],
) -> None:
    pairs, _ = corpus_data
    stage = _build_endgame_stage()
    stage_ctx = build_stage_context(stage)
    cancels_dodge_phase = stage.phases[2]

    by_id = {c.id: c for c, _ in pairs}

    for card, _ in pairs:
        cat_ids = card.category_ids or [1]
        eval_card = card
        if not card.category_ids:
            eval_card = DokkanCard(
                id=card.id,
                name=card.name,
                rarity=card.rarity,
                element=card.element,
                card_class=card.card_class,
                passive_skill=card.passive_skill,
                super_attack=card.super_attack,
                categories=card.categories or ["Battle of Fate"],
                category_ids=[1],
                defense=card.defense,
                base_form=card.base_form,
                transformations=card.transformations,
            )

        lead_170 = _make_universal_lead(170.0, cat_ids)
        lead_200 = _make_universal_lead(200.0, cat_ids)
        lead_220 = _make_universal_lead(220.0, cat_ids)

        ev_170 = evaluate_card(eval_card, lead_170, stage, stage_ctx=stage_ctx)
        ev_200 = evaluate_card(eval_card, lead_200, stage, stage_ctx=stage_ctx)
        ev_220 = evaluate_card(eval_card, lead_220, stage, stage_ctx=stage_ctx)

        assert ev_170.estimated_damage_taken is not None
        assert ev_200.estimated_damage_taken is not None
        assert ev_220.estimated_damage_taken is not None
        assert (
            ev_220.estimated_damage_taken
            <= ev_200.estimated_damage_taken
            <= ev_170.estimated_damage_taken
        ), f"Lead boost monotonicity failed for {card.id} ({card.name})"

        if ev_200.base_slot1_viable:
            assert ev_200.estimated_damage_taken < 800_000, (
                f"Slot 1 lethality invariant failed for {card.id} ({card.name}): {ev_200.estimated_damage_taken}"
            )

        # cancels_dodge_zeroing: non-domain-negating units receive 0 dodge in cancels_dodge phase
        prof = get_defense_profile(eval_card)
        if not prof.has_domain:
            _, _, p_dodge = resolve_phase_timed_defenses(
                card=eval_card,
                def_mech_or_profile=prof,
                phase=cancels_dodge_phase,
                p_idx=2,
                num_phases=4,
                base_dr=prof.pre_hit_dr,
                base_guard=prof.pre_hit_guard,
                base_dodge=prof.dodge_chance_percent,
                has_enemy_cond=prof.has_enemy_conditional_defense,
            )
            assert p_dodge == 0, f"cancels_dodge_zeroing failed for {card.id} ({card.name})"

    # reversible_exchange_dominance: 1032921 with Realm of Gods ally takes <= damage vs teamless
    rev_card = by_id[1032921]
    rog_lead = _make_universal_lead(200.0, rev_card.category_ids or [8])
    ev_teamless = evaluate_card(rev_card, rog_lead, stage, selected_team=[], stage_ctx=stage_ctx)
    ev_with_rog = evaluate_card(
        rev_card, rog_lead, stage, selected_team=[rog_lead, rev_card], stage_ctx=stage_ctx
    )
    assert ev_teamless.estimated_damage_taken is not None
    assert ev_with_rog.estimated_damage_taken is not None
    assert ev_with_rog.estimated_damage_taken <= ev_teamless.estimated_damage_taken
