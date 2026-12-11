"""Shared test helpers and fixtures for EndgameRunner test modules."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dokkan_scouter.ai.models.boss_models import BossEnemy, BossPhase, BossStage
from dokkan_scouter.ai.models.card_models import CardForm, DokkanCard
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec, PassiveTags, SATags

if TYPE_CHECKING:
    from pathlib import Path


def make_card(
    card_id: int,
    name: str,
    element: int = 0,
    links: list[str] | None = None,
    category_ids: list[int] | None = None,
    leader_spec: LeaderSkillSpec | None = None,
    slot1_viable: bool = False,
    dr_pct: int = 0,
    has_guard: bool = False,
    stacks_def: bool = False,
    is_rainbow: bool = False,
) -> DokkanCard:
    """Helper to synthesize fully valid DokkanCard fixtures."""
    links_list = links or [
        "Super Saiyan",
        "Prepared for Battle",
        "Fierce Battle",
        "Kamehameha",
    ]
    cats = category_ids or [10, 20]
    base_form = CardForm(
        form_id=card_id,
        form_index=0,
        form_name=name,
        element=element,
        links=list(links_list),
        passive_tags=PassiveTags(
            slot1_viable=slot1_viable,
            dr_base_percent=dr_pct,
            has_guard=has_guard,
        ),
        sa_tags=SATags(stacks_def=stacks_def),
    )
    return DokkanCard(
        id=card_id,
        name=name,
        element=element,
        category_ids=cats,
        links=list(links_list),
        leader_spec=leader_spec,
        base_form=base_form,
        is_rainbow=is_rainbow,
    )


def build_box_and_stage(
    tmp_path: Path,
) -> tuple[list[DokkanCard], BossStage, Path, Path]:
    """Fixture providing user box cards, a 3-phase challenge stage, and file paths."""
    box_path = tmp_path / "user_box.json"
    memory_path = tmp_path / "ai_memory.json"

    lead_spec = LeaderSkillSpec(
        base_boost_pct=170,
        extra_boost_pct=30,
        main_category_ids=[10],
        extra_category_ids=[20],
    )
    c1_lead = make_card(
        101, "LR AGL Goku Lead", element=0, leader_spec=lead_spec, slot1_viable=True, dr_pct=50
    )
    c2_tank = make_card(
        102, "LR TEQ Vegeta Tank", element=1, slot1_viable=True, has_guard=True, dr_pct=40
    )
    c3_dps = make_card(103, "UR PHY Trunks DPS", element=4, slot1_viable=False, dr_pct=20)
    c4_sup = make_card(104, "UR INT Gohan Support", element=2, slot1_viable=False, dr_pct=30)
    c5_weak = make_card(105, "UR STR Yamcha Floater", element=3, slot1_viable=False, dr_pct=0)
    c6_fill = make_card(106, "UR AGL Krillin", element=0, slot1_viable=False, dr_pct=20)

    c7_sub = make_card(
        107, "LR STR Piccolo Tank", element=3, slot1_viable=True, has_guard=True, dr_pct=60
    )
    c8_sub2 = make_card(108, "UR TEQ Tien", element=1, slot1_viable=False, dr_pct=40)

    cards = [c1_lead, c2_tank, c3_dps, c4_sup, c5_weak, c6_fill, c7_sub, c8_sub2]

    box_data = {"cards": [c.to_dict() for c in cards]}
    box_path.write_text(json.dumps(box_data, indent=2), encoding="utf-8")

    stage = BossStage(
        stage_id=9901,
        event_id=99,
        stage_name="Stage 1: Test Challenge Boss",
        event_name="Ultimate Red Zone: Test Edition",
        difficulty=1,
        phases=[
            BossPhase(
                phase_index=1,
                element=24,
                element_name="Extreme PHY",
                hp=15000000,
                atk=300000,
                bosses=[BossEnemy(card_id=901, name="Phase 1 Boss", element=24)],
            ),
            BossPhase(
                phase_index=2,
                element=22,
                element_name="Extreme INT",
                hp=25000000,
                atk=500000,
                bosses=[BossEnemy(card_id=902, name="Phase 2 Boss", element=22)],
            ),
            BossPhase(
                phase_index=3,
                element=21,
                element_name="Extreme TEQ",
                hp=45000000,
                atk=800000,
                cancels_dodge=True,
                bosses=[BossEnemy(card_id=903, name="Phase 3 Final Boss", element=21)],
            ),
        ],
    )

    return cards, stage, box_path, memory_path
