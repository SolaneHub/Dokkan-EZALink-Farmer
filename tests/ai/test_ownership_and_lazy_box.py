from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

from rich.console import Console

from dokkan_eza_link_farmer.ai.catalogs.ownership_store import OwnershipStore
from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard
from dokkan_eza_link_farmer.ui.wizards import ai_build_team_for_stage

if TYPE_CHECKING:
    from pathlib import Path


def _make_card(card_id: int, name: str) -> DokkanCard:
    return DokkanCard.from_dokkandb(
        {
            "id": card_id,
            "name": name,
            "title": f"Title {card_id}",
            "rarity": "LR",
            "element": 10,
            "categories": [1],
            "leader_skill": {"description": "All Types Ki +3 and HP, ATK & DEF +150%"},
            "passive_skill_set": {"description": "ATK & DEF +150%"},
        }
    )


def test_ownership_store_atomic_persistence_and_mutual_exclusion(tmp_path: Path) -> None:
    store_path = tmp_path / "nested" / "ownership.json"
    store = OwnershipStore(store_path)

    store.mark_owned([101, 102])
    store.mark_missing([102, 103])
    store.save()

    import json

    raw_saved = json.loads(store_path.read_text(encoding="utf-8"))
    assert raw_saved["schema_version"] == 3
    assert "version" not in raw_saved

    reloaded = OwnershipStore(store_path)
    assert reloaded.is_owned(101)
    assert not reloaded.is_owned(102)
    assert reloaded.is_missing(102)
    assert reloaded.is_missing(103)
    assert reloaded.excluded_ids == {102, 103}

    reloaded.mark_owned([103])
    reloaded.save()
    reloaded2 = OwnershipStore(store_path)
    assert reloaded2.is_owned(103)
    assert not reloaded2.is_missing(103)

    reloaded2.reset_missing()
    assert reloaded2.excluded_ids == set()
    assert reloaded2.is_owned(101)

    reloaded2.reset_all()
    assert reloaded2.owned_ids == set()
    assert reloaded2.excluded_ids == set()


def test_lazy_box_iterative_exclusion_without_user_box(tmp_path: Path) -> None:
    cards = [_make_card(1000 + i, f"Unit {i}") for i in range(8)]
    card_by_id = {c.card_id: c for c in cards}

    def _fake_select_best_team_for_boss(
        candidate_pool: list[DokkanCard],
        **_kwargs: Any,
    ) -> tuple[Any, list[Any]]:
        team = candidate_pool[:6]
        rec = SimpleNamespace(team_cards=team, leader=team[0])
        return rec, []

    engine = MagicMock()
    engine.dokkandb = MagicMock()
    engine.team_builder = MagicMock()
    engine.team_builder.load_user_box.side_effect = FileNotFoundError("no user_box.json")

    def _fake_load_catalog_pool(
        _db: Any, excluded_ids: set[int] | None = None, **_kw: Any
    ) -> list[DokkanCard]:
        return [c for c in cards if c.card_id not in (excluded_ids or set())]

    engine.team_builder.load_catalog_pool.side_effect = _fake_load_catalog_pool
    engine.team_builder.select_best_team_for_boss.side_effect = _fake_select_best_team_for_boss

    stage = SimpleNamespace(stage_name="Test Stage", event_id=1738, stage_id=17380143)
    store_path = tmp_path / "ownership.json"

    # Round 1: [1000..1005], user unchecks 1000 (Leader) -> marks 1000 missing, 1001..1005 owned.
    # Round 2: [1001..1006], only 1006 is unconfirmed -> user confirms 1006 -> done.
    checkbox_responses = [
        [1001, 1002, 1003, 1004, 1005],
        [1006],
    ]

    with (
        patch(
            "dokkan_eza_link_farmer.ai.catalogs.ownership_store.AppPaths.get_base_dir",
            return_value=str(tmp_path),
        ),
        patch(
            "dokkan_eza_link_farmer.core.system_tools.AppPaths.get_user_box_path",
            return_value=str(tmp_path / "missing_user_box.json"),
        ),
        patch("questionary.checkbox") as mock_checkbox,
    ):
        mock_checkbox.return_value.ask.side_effect = checkbox_responses
        rendered: list[Any] = []

        def _capture_render(rec: Any, **_kw: Any) -> None:
            rendered.append(rec)

        ai_build_team_for_stage(
            engine=engine,
            console=Console(quiet=True),
            stage=stage,
            on_render=_capture_render,
            prompt_missions=False,
            pool_mode="lazy",
        )

        assert len(rendered) == 1
        assert [c.card_id for c in rendered[0].team_cards] == [1001, 1002, 1003, 1004, 1005, 1006]
        assert mock_checkbox.call_count == 2

        # Round 3: all 6 are already owned -> zero checkbox prompts
        rendered.clear()
        ai_build_team_for_stage(
            engine=engine,
            console=Console(quiet=True),
            stage=stage,
            on_render=_capture_render,
            prompt_missions=False,
            pool_mode="lazy",
        )
        assert len(rendered) == 1
        assert mock_checkbox.call_count == 2

    final_store = OwnershipStore(store_path)
    assert final_store.is_missing(1000)
    assert all(final_store.is_owned(cid) for cid in [1001, 1002, 1003, 1004, 1005, 1006])
    assert set(card_by_id.keys()) >= final_store.owned_ids


def test_get_playable_catalog_real_compact_schema(tmp_path: Path) -> None:
    from dokkan_eza_link_farmer.integrations.dokkandb.client import DokkanDBClient

    sample_catalog = [
        {
            "id": 1013391,
            "name": "Great Saiyaman 1 & 2",
            "rarity": 5,
            "element": 14,
            "category_ids": [9, 91],
            "leader_skill_set_id": 1234,
            "link_ids": [1, 2],
            "transformation_ids": [],
        },
        {
            "id": 4013391,
            "name": "Transformed Form",
            "rarity": 5,
            "element": 14,
            "category_ids": [9, 91],
        },
        {
            "id": 1000001,
            "name": "Fodder N",
            "rarity": 1,
            "element": 10,
            "category_ids": [91],
        },
    ]
    client = DokkanDBClient(cache_dir=str(tmp_path))
    with patch.object(client, "get_cards_catalog", return_value=sample_catalog):
        playable = client.get_playable_catalog(category_ids=[91])
    assert [c["id"] for c in playable] == [1013391]


def test_load_catalog_pool_prefilters_and_hydrates_only_matching_stubs(tmp_path: Path) -> None:
    from dokkan_eza_link_farmer.ai.solver.team_builder import TeamBuilder
    from dokkan_eza_link_farmer.integrations.dokkandb.client import DokkanDBClient

    stubs = [
        {
            "id": 1030001,
            "name": "Tournament Unit",
            "rarity": 5,
            "element": 13,
            "category_ids": [91],
            "leader_skill_set_id": 100,
            "link_ids": [1, 2],
            "transformation_ids": [],
        },
        {
            "id": 1030002,
            "name": "Other Category Unit",
            "rarity": 5,
            "element": 10,
            "category_ids": [17],
            "leader_skill_set_id": 101,
            "link_ids": [1],
            "transformation_ids": [],
        },
    ]
    client = DokkanDBClient(cache_dir=str(tmp_path))
    hydrated_calls: list[int] = []

    def _fake_get_card(cid: int, **_kw: Any) -> dict[str, Any]:
        hydrated_calls.append(cid)
        return {
            "id": cid,
            "name": "Tournament Unit",
            "rarity": 5,
            "element": 13,
            "categories": [{"id": 91, "name": "Tournament Participants"}],
            "leader_skill": {
                "description": "Tournament Participants Ki +3 and HP, ATK & DEF +200%"
            },
            "passive_skill_set": {"description": "ATK & DEF +200%"},
        }

    with (
        patch.object(client, "get_playable_catalog", return_value=stubs),
        patch.object(
            client,
            "get_categories",
            return_value=[{"id": 91, "name": "Tournament Participants"}],
        ),
        patch.object(client, "get_card", side_effect=_fake_get_card),
        patch.object(client, "get_card_stats_with_hp", return_value=None),
        patch.object(client, "get_card_calculator_passive", return_value=None),
        patch.object(client, "get_link_skills_lv10", return_value={}),
    ):
        pool = TeamBuilder.load_catalog_pool(
            client, required_category_names=["Tournament Participants"]
        )

    assert hydrated_calls == [1030001]
    assert len(pool) == 1
    assert pool[0].card_id == 1030001
