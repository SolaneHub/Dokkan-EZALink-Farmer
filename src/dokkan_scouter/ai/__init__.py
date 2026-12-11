from __future__ import annotations

from dokkan_scouter.ai.combat.damage_engine import calculate_damage_taken
from dokkan_scouter.ai.endgame.telemetry import FailureReport
from dokkan_scouter.ai.models.boss_models import (
    TYPE_NAMES,
    BossEnemy,
    BossMechanic,
    BossPhase,
    BossStage,
    ChallengeStageInfo,
    infer_boss_categories_from_name,
)
from dokkan_scouter.ai.models.card_models import (
    CardForm,
    DokkanCard,
    parse_dodge_percentage_from_text,
)
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec, PassiveTags, SATags
from dokkan_scouter.ai.models.team_models import RotationPair, TeamRecommendation
from dokkan_scouter.ai.parsers.passive_parser import (
    parse_leader_spec,
    parse_passive_tags,
    parse_sa_tags,
)
from dokkan_scouter.ai.solver.engine import (
    CandidateEvaluation,
    ConstraintSolverResult,
    DokkanConstraintSolver,
)
from dokkan_scouter.ai.solver.mission_solver import (
    ChallengeMission,
    MissionBatch,
    MissionBundler,
    MissionParser,
)
from dokkan_scouter.ai.solver.team_builder import TeamBuilder

__all__ = [
    "TYPE_NAMES",
    "BossEnemy",
    "BossMechanic",
    "BossPhase",
    "BossStage",
    "CandidateEvaluation",
    "CardForm",
    "ChallengeMission",
    "ChallengeStageInfo",
    "ConstraintSolverResult",
    "DokkanCard",
    "DokkanConstraintSolver",
    "FailureReport",
    "LeaderSkillSpec",
    "MissionBatch",
    "MissionBundler",
    "MissionParser",
    "PassiveTags",
    "RotationPair",
    "SATags",
    "TeamBuilder",
    "TeamRecommendation",
    "calculate_damage_taken",
    "infer_boss_categories_from_name",
    "parse_dodge_percentage_from_text",
    "parse_leader_spec",
    "parse_passive_tags",
    "parse_sa_tags",
]
