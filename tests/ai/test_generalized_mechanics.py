"""Unit tests for generalized card mechanics extraction, parsing, and heuristic scoring."""

from __future__ import annotations

from dokkan_eza_link_farmer.ai.combat.card_heuristics import evaluate_kit_power
from dokkan_eza_link_farmer.ai.models.boss_models import BossEnemy, BossPhase, BossStage
from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard
from dokkan_eza_link_farmer.ai.parsers.card_mechanics_parser import parse_active_skill_structured
from dokkan_eza_link_farmer.ai.parsers.mechanics_extractor import extract_generalized_mechanics
from dokkan_eza_link_farmer.ai.solver.gimmicks import build_stage_context, evaluate_boss_gimmicks


def test_survival_split_regular_passive_and_comma_dr() -> None:
    """Regular-mode passives and comma-chained DR clauses must be fully parsed."""
    ginyu_raw = {
        "id": 1034691,
        "name": "Ginyu (Goku)",
        "rarity": 4,
        "element": 10,
        "passive_skill_description": (
            "*Basic effect(s)*\n- Ki +2 and ATK & DEF 250%\n- High chance of evading enemy's attack"
        ),
        "passive_skill_description_regular": (
            "*When facing only 1 enemy, or when there is a Super Class enemy*\n"
            "- Guards all attacks\n"
            "- Chance of evading enemy's attack 20%\n"
            "- Damage reduction rate 40%"
        ),
        "special_descriptions": ["Causes immense damage to enemy"],
    }
    card = DokkanCard.from_dokkandb(ginyu_raw)
    assert card is not None
    assert card.defense_profile.has_guard is True
    assert card.defense_profile.max_dr >= 40

    cell_card = DokkanCard(
        id=4024391,
        name="Cell (2nd Form)",
        element=22,
        card_class="Extreme",
        passive_skill=(
            "*Basic effect(s)*\n"
            "- Guards all attacks\n"
            "- Damage reduction rate, chance of performing a critical hit & "
            "chance of evading enemy's attack 17%"
        ),
    )
    assert cell_card.defense_profile.max_dr == 17
    assert cell_card.defense_profile.has_guard is True
    assert cell_card.defense_profile.mechanics.crit_chance_percent == 17


def test_extract_generalized_mechanics_all_archetypes() -> None:
    """Verifies extraction across defensive, offensive, support, debuff, and decay mechanics."""
    passive = (
        "*Basic effect(s)*\n"
        "- Foresees enemy's Super Attack for 5 turns\n"
        "- Temporarily covers and takes damage for that ally\n"
        "- Counters with tremendous power\n"
        "- Nullifies Ki Blast Super Attack and absorbs it and recovers 20% HP\n"
        "- Survives K.O. attacks\n"
        "- Disables enemy's action once\n"
        "- Turns into Giant Form when conditions are met\n"
        "- Attacks guaranteed to hit and cancels the enemy's evasion\n"
        "- Disables the enemy's guard\n"
        "- Attacks are effective against all Types\n"
        "- Launches 2 additional Super Attacks\n"
        "- Great chance of performing a critical hit\n"
        "- All allies' Ki +3, ATK & DEF +50%, damage reduction rate +10%, and "
        "chance of performing a critical hit +20% for 2 turns\n"
        "*For every attack received*\n"
        "- ATK & DEF +30%\n"
        "*For every turn passed*\n"
        "- ATK & DEF 60% down\n"
    )
    sa = "Raises ATK & DEF, seals Super Attack, stuns the attacked enemy, and lowers DEF"
    m = extract_generalized_mechanics(passive, sa)

    assert m.has_scouter is True
    assert m.scouter_turns == 5
    assert m.has_ally_cover is True
    assert m.has_counter is True
    assert m.has_sa_nullify is True
    assert m.has_ki_blast_absorb is True
    assert m.has_survive_ko is True
    assert m.has_action_break is True
    assert m.has_heal is True
    assert m.heal_hp_pct == 20
    assert m.has_giant_form is True
    assert m.has_guaranteed_hit is True
    assert m.cancels_enemy_evasion is True
    assert m.disables_enemy_guard is True
    assert m.is_effective_all_types is True
    assert m.additional_sa_count == 2
    assert m.crit_chance_percent == 70
    assert m.ally_support_ki == 3
    assert m.ally_support_atk_pct == 50
    assert m.ally_support_def_pct == 50
    assert m.ally_support_dr_pct == 10
    assert m.ally_support_crit_pct == 20
    assert m.ally_support_turns == 2
    assert m.stacks_on_hit is True
    assert m.has_turn_decay is True
    assert m.seals_sa is True
    assert m.stuns_enemy is True
    assert m.lowers_enemy_def is True


def test_active_skill_new_fields_and_eff_131() -> None:
    """Verifies new Active Skill fields and 2026 Reversible Exchange efficacy_type=131."""
    raw = {
        "active_skill_name": "Ultimate Support",
        "active_skill_turn": 1,
        "active_skill_condition": "Can be activated starting from the 3rd turn",
        "active_skill_effect": (
            "Disables an action of every enemy once; changes all Ki Spheres to TEQ; "
            "all attacks become critical hits; all allies' ATK & DEF +40% for 2 turns"
        ),
        "active_skills_rows": [{"efficacy_type": 131, "calc_option": 0, "eff_val1": 0}],
        "active_skill_causality_rows": [],
    }
    act = parse_active_skill_structured(raw)
    assert act is not None
    assert act.has_action_break is True
    assert act.changes_ki_spheres is True
    assert act.guaranteed_crit is True
    assert act.ally_support_pct == 40
    assert act.ally_support_turns == 2
    assert act.is_reversible_exchange is True


def test_heuristic_solver_rewards_generalized_mechanics_and_penalizes_decay() -> None:
    """Verifies evaluate_boss_gimmicks and evaluate_kit_power use generalized mechanics."""
    long_stage = BossStage(
        stage_id=1,
        event_id=1,
        event_name="Long Red Zone",
        stage_name="Stage 1",
        phases=[
            BossPhase(
                phase_index=i,
                element=12,
                estimated_sa_damage=2_500_000,
                atk=700_000,
                locks_slots=True,
                nullifies_stun_seal=(i > 1),
                damage_reduction_pct=60,
                special_skills=["High chance of evading enemy's attack"] if i == 1 else [],
                bosses=[BossEnemy(card_id=1, name="Boss", element=12)],
            )
            for i in range(1, 5)
        ],
    )
    ctx = build_stage_context(long_stage)
    assert ctx is not None

    utility_card = DokkanCard(
        id=910001,
        name="Utility God",
        element=11,
        card_class="Super",
        passive_skill=(
            "*Basic effect(s)*\n"
            "- ATK & DEF 250%\n"
            "- Guards all attacks\n"
            "- Damage reduction rate 50%\n"
            "- Foresees enemy's Super Attack\n"
            "- Temporarily covers and takes damage for that ally\n"
            "- Attacks guaranteed to hit\n"
            "- All allies' damage reduction rate 10% and ATK & DEF 50% for 2 turns"
        ),
        super_attack="Raises DEF and seals Super Attack",
    )
    decay_card = DokkanCard(
        id=910002,
        name="Decay Unit",
        element=11,
        card_class="Super",
        passive_skill=(
            "*Basic effect(s)*\n"
            "- ATK & DEF 400%\n"
            "- Guards all attacks\n"
            "- Damage reduction rate 50%\n"
            "*For every turn passed*\n"
            "- ATK & DEF 60% down\n"
            "- Damage reduction rate 10% down"
        ),
        super_attack="Raises DEF",
    )

    u_delta, u_counters, _ = evaluate_boss_gimmicks(utility_card, long_stage, stage_ctx=ctx)
    d_delta, _, d_penalties = evaluate_boss_gimmicks(decay_card, long_stage, stage_ctx=ctx)

    assert u_delta > d_delta
    assert any("Scouter" in c for c in u_counters)
    assert any("Ally Cover" in c for c in u_counters)
    assert any("Ally DR Support" in c for c in u_counters)
    assert any("Turn Decay" in p for p in d_penalties)

    u_kit, u_bd = evaluate_kit_power(utility_card)
    d_kit, _ = evaluate_kit_power(decay_card)
    assert u_kit > d_kit
    assert "scouter" in u_bd
    assert "ally_cover" in u_bd


def test_ki_gain_ki_thresholds_and_category_ally_conditionals() -> None:
    """Verifies Ki gain, Ki threshold requirements, and Category/Name ally conditionals."""
    from dokkan_eza_link_farmer.ai.parsers.skill_tag_parser import parse_team_conditional_buff_data

    passive_ki = (
        "*Basic effect(s)*\n"
        "- Ki +4 and ATK & DEF 250%\n"
        "- Receives an additional Ki +2 per Ki Sphere obtained\n"
        "- Receives an additional Ki +3 per Rainbow Ki Sphere obtained\n"
        "*When attacking with 24 Ki*\n"
        "- ATK 150% and performs a critical hit\n"
        "*When receiving an attack with 12 or more Ki*\n"
        "- DEF 200%\n"
        "*5 or more Ki Spheres obtained*\n"
        "- Damage reduction rate 20%"
    )
    m = extract_generalized_mechanics(passive_ki)
    assert m.ki_sot == 4
    assert m.ki_per_sphere == 2
    assert m.ki_per_rainbow_sphere == 3
    assert m.max_ki_requirement == 24
    assert m.receive_ki_requirement == 12
    assert m.min_spheres_required == 5
    assert m.is_ki_self_sufficient is True

    passive_cats = (
        '*When there is an ally whose name includes "Piccolo" attacking in the same turn*\n'
        "- Guards all attacks\n"
        "- ATK & DEF 150%\n"
        '*Per "Planet Namek Saga" Category ally on the team*\n'
        "- ATK & DEF 100% (up to 300%)\n"
        '*Activates the Entrance Animation when there is another "Demonic Power" Category ally on the team upon the character\'s entry*\n'
        "- {passiveImg:once}{passiveImg:forever}ATK & DEF 200%"
    )
    buffs = parse_team_conditional_buff_data(passive_cats)
    assert len(buffs) == 3
    assert buffs[0].name_substr == "Piccolo"
    assert buffs[0].has_guard is True
    assert buffs[0].same_turn is True
    assert buffs[1].req_categories == ("Planet Namek Saga",)
    assert buffs[1].def_percent == 100
    assert buffs[2].req_categories == ("Demonic Power",)
    assert buffs[2].def_percent == 200

    # Verify audit-discovered variants: Interrupts attacked enemy, countering with, nullifying it, sweet treats
    variants_passive = (
        "*When receiving a Ki Blast Super Attack*\n"
        "- Great chance of nullifying it and countering with tremendous power\n"
        "*When attacking with 12 or more Ki*\n"
        "- Interrupts the attacked enemy\n"
        "- Recovers HP with sweet treats\n"
        "- High chance of stunning all enemies"
    )
    mv = extract_generalized_mechanics(variants_passive)
    assert mv.has_sa_nullify is True
    assert mv.has_counter is True
    assert mv.has_action_break is True
    assert mv.has_heal is True
    assert mv.stuns_enemy is True


def test_offensive_damage_and_stage_clear_simulation() -> None:
    """Verifies multiplicative offensive damage estimation and stage clear simulation."""
    from dokkan_eza_link_farmer.ai.combat.damage_engine import (
        estimate_unit_turn_damage,
        simulate_team_vs_stage,
    )

    lr_nuker = DokkanCard(
        id=910010,
        name="LR Striker",
        rarity=5,
        element=13,
        card_class="Super",
        potential_percent=55,
        passive_skill=(
            "*Basic effect(s)*\n"
            "- ATK & DEF 250%\n"
            "- Launches 2 additional Super Attacks\n"
            "- Performs a critical hit\n"
            "*When attacking with 18 or more Ki*\n"
            "- ATK 200%"
        ),
    )
    est = estimate_unit_turn_damage(lr_nuker, boss_dr_pct=60, boss_element=24)
    assert est.attack_stat > 2_000_000
    assert est.expected_turn_damage > 30_000_000
    assert est.expected_turn_damage > est.expected_sa_damage * 2

    stage = BossStage(
        stage_id=99,
        event_id=99,
        event_name="Test Red Zone",
        stage_name="Stage 1",
        phases=[
            BossPhase(
                phase_index=1,
                element=24,
                hp=200_000_000,
                damage_reduction_pct=60,
                estimated_sa_damage=3_000_000,
                atk=1_000_000,
                bosses=[BossEnemy(card_id=1, name="Boss", element=24)],
            )
        ],
    )
    sims = simulate_team_vs_stage(
        [lr_nuker] * 7,
        stage,
        worst_sa_by_member={lr_nuker.id: 350_000},
        worst_norm_by_member={lr_nuker.id: 50_000},
    )
    assert len(sims) == 1
    assert sims[0].survivable is True
    assert sims[0].estimated_turns >= 1
    assert sims[0].team_dps_per_turn > 20_000_000


def test_slot1_buff_and_on_hit_crit_tank_prefers_slot1_over_slot2_tank() -> None:
    """Units with Slot-1 DR/buff + on-hit DEF/Crit (like SS4 Goku DAIMA) must anchor Slot 1."""
    from dokkan_eza_link_farmer.ai.combat.rotations import evaluate_rotation_pair

    goku_daima = DokkanCard(
        id=910020,
        name="SS4 Goku (DAIMA)",
        rarity=5,
        element=13,
        card_class="Super",
        links=["Fierce Battle", "Legendary Power", "Saiyan Roar", "Shocking Speed"],
        passive_skill=(
            "*Basic effect(s)*\n"
            "- ATK & DEF 400%\n"
            "- Damage reduction rate 40%\n"
            "- Guards all attacks\n"
            "*When receiving an attack*\n"
            "- DEF 200%\n"
            "- Chance of performing a critical hit 20%\n"
            "*As the 1st attacker in a turn*\n"
            "- Damage reduction rate 10% before attacking\n"
            "- All allies' ATK 40% (self excluded)"
        ),
    )
    gogeta_ss4 = DokkanCard(
        id=910021,
        name="SS4 Gogeta",
        rarity=5,
        element=10,
        card_class="Super",
        links=["Fierce Battle", "Legendary Power", "Saiyan Roar", "Shocking Speed"],
        passive_skill=(
            "*Basic effect(s)*\n"
            "- ATK & DEF 300%\n"
            "- Damage reduction rate 50%\n"
            "- Guards all attacks\n"
            "*When receiving an attack*\n"
            "- DEF 200%"
        ),
    )
    pair = evaluate_rotation_pair(gogeta_ss4, goku_daima)
    assert pair.slot1.id == goku_daima.id
    assert pair.slot2.id == gogeta_ss4.id

    # Verify generalized positional & trigger flags
    assert goku_daima.defense_profile.mechanics.has_on_hit_offensive_or_support is True
    slot23_changer = DokkanCard(
        id=910022,
        name="Slot 2/3 Orb Changer",
        rarity=4,
        element=12,
        card_class="Super",
        passive_skill=(
            "*Basic effect(s)*\n"
            "- ATK & DEF 200%\n"
            "- Guards all attacks\n"
            "*As the 2nd or 3rd attacker in a turn at the start of turn*\n"
            "- Changes Ki Spheres: PHY to INT\n"
            "*After evading 3 or more attacks in battle*\n"
            "- All allies' ATK 50%"
        ),
    )
    assert slot23_changer.defense_profile.mechanics.has_slot_2_3_orb_or_support is True
    assert slot23_changer.defense_profile.mechanics.has_on_evade_buildup is True
