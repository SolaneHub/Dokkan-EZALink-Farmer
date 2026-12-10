"""DokkanDB character payload parser and factory."""

from __future__ import annotations

import contextlib
import json
import os
from typing import TYPE_CHECKING, Any, cast

from dokkan_eza_link_farmer.ai.models.card_models import (
    CardForm,
    SATags,
    build_defense_profile,
    snap_potential_percentage,
)
from dokkan_eza_link_farmer.ai.parsers._coerce import safe_int, safe_str
from dokkan_eza_link_farmer.ai.parsers.card_mechanics_parser import (
    ParsedActiveSkill,
    ParsedDomain,
    ParsedStandby,
    infer_form_kind_and_turn,
    parse_active_skill_structured,
    parse_domain_structured,
    parse_standby_structured,
    partition_super_attacks,
)
from dokkan_eza_link_farmer.ai.parsers.passive_parser import (
    leader_spec_from_parsed,
    passive_tags_from_snapshot,
    sa_tags_from_parsed,
)
from dokkan_eza_link_farmer.ai.parsers.skill_parser import (
    parse_leader_spec_data,
    parse_passive_snapshot,
    parse_sa_tags_data,
)
from dokkan_eza_link_farmer.core.system_tools import AppPaths
from dokkan_eza_link_farmer.integrations.dokkandb.client import SUPABASE_CHAR_THUMB_URL_TEMPLATE

if TYPE_CHECKING:
    from collections.abc import Callable

    from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard


def infer_eza_seza_flags(data: dict[str, Any]) -> tuple[bool, bool]:
    """Determines (has_eza_data, has_seza_data) from DokkanDB card metadata.

    DokkanDB populates ``*_pre`` fields on regular EZA cards too (``step - 1``);
    Super-EZA is signaled by explicit ``has_seza`` or ``step >= 8`` (UR) / ``step >= 4`` (LR).
    """
    has_eza_data = bool(
        data.get("has_eza")
        or data.get("eza_leader_skill")
        or data.get("passive_skills_rows_eza")
        or data.get("eza_leader_skill_set_id")
        or data.get("eza_passive_skill_description")
    )

    rarity = safe_int(data.get("rarity"), 4) or 4
    step_val = data.get("step")
    step_pre_val = data.get("step_pre")
    has_seza_step = False
    if step_val is not None or step_pre_val is not None:
        step_int = safe_int(step_val, 0) if step_val is not None else 0
        step_pre_int = safe_int(step_pre_val, 0) if step_pre_val is not None else 0
        has_seza_step = (
            (step_int >= 4 or step_pre_int >= 3)
            if rarity == 5
            else (step_int >= 8 or step_pre_int >= 7)
        )

    has_seza_data = bool(data.get("has_seza") or has_seza_step)
    return has_eza_data, has_seza_data


def _safe_int_list(raw: Any) -> list[int]:
    if not isinstance(raw, (list, tuple, set)):
        return []
    out: list[int] = []
    for item in cast("list[Any] | tuple[Any, ...] | set[Any]", raw):
        if item is None:
            continue
        try:
            out.append(int(item))
        except (ValueError, TypeError):
            continue
    return out


def _extract_links(data: dict[str, Any]) -> list[str]:
    links: list[str] = []
    for i in range(1, 8):
        link_name = data.get(f"link_skill_name_{i}")
        if link_name:
            links.append(str(link_name).strip())
    return links


def _select_detail_skill_texts(
    data: dict[str, Any],
    card_is_eza: bool,
    card_is_seza: bool,
    has_eza_data: bool,
    has_seza_data: bool,
) -> tuple[str, str, str]:
    if card_is_seza and has_seza_data:
        leader = data.get("eza_leader_skill") or data.get("leader_skill") or ""
        passive_text = (
            data.get("eza_passive_skill_description") or data.get("passive_skill_description") or ""
        )
        reg_passive = (
            data.get("eza_passive_skill_description_regular")
            or data.get("passive_skill_description_regular")
            or ""
        )
        special_descs: Any = (
            data.get("special_descriptions_eza") or data.get("special_descriptions") or []
        )
    elif card_is_eza and has_eza_data:
        if has_seza_data:
            leader = (
                data.get("eza_leader_skill_pre")
                or data.get("eza_leader_skill")
                or data.get("leader_skill")
                or ""
            )
            passive_text = (
                data.get("eza_passive_skill_description_pre")
                or data.get("eza_passive_skill_description")
                or data.get("passive_skill_description")
                or ""
            )
            reg_passive = (
                data.get("eza_passive_skill_description_pre_regular")
                or data.get("eza_passive_skill_description_regular")
                or data.get("passive_skill_description_regular")
                or ""
            )
        else:
            leader = data.get("eza_leader_skill") or data.get("leader_skill") or ""
            passive_text = (
                data.get("eza_passive_skill_description")
                or data.get("passive_skill_description")
                or ""
            )
            reg_passive = (
                data.get("eza_passive_skill_description_regular")
                or data.get("passive_skill_description_regular")
                or ""
            )
        special_descs = (
            data.get("special_descriptions_eza") or data.get("special_descriptions") or []
        )
    else:
        leader = data.get("leader_skill") or ""
        passive_text = data.get("passive_skill_description") or ""
        reg_passive = data.get("passive_skill_description_regular") or ""
        special_descs = data.get("special_descriptions") or []

    leader_str = leader if isinstance(leader, str) else safe_str(leader, "")
    passive_str = passive_text if isinstance(passive_text, str) else ""
    if (
        isinstance(reg_passive, str)
        and reg_passive.strip()
        and reg_passive.strip() not in passive_str
    ):
        passive_str = (
            f"{passive_str}\n{reg_passive}".strip() if passive_str else reg_passive.strip()
        )
    if not passive_str:
        if card_is_eza:
            p_rows: Any = (
                (
                    data.get("passive_skills_rows_eza_pre")
                    if (card_is_eza and not card_is_seza and has_seza_data)
                    else data.get("passive_skills_rows_eza")
                )
                or data.get("passive_skills_rows")
                or []
            )
        else:
            p_rows = data.get("passive_skills_rows") or []
        p_parts = (
            [
                str(cast("dict[str, Any]", r).get("name", ""))
                for r in cast("list[Any]", p_rows)
                if isinstance(r, dict) and cast("dict[str, Any]", r).get("name")
            ]
            if isinstance(p_rows, list)
            else []
        )
        passive_str = " / ".join(p for p in p_parts if p) or safe_str(
            data.get("passive_skill_name"), ""
        )

    base_sa_descs, _, _ = partition_super_attacks(data, card_is_eza=card_is_eza)
    if base_sa_descs:
        special_text = " | ".join(s for s in base_sa_descs if s)
    else:
        special_list: list[Any] | tuple[Any, ...] = (
            cast("list[Any] | tuple[Any, ...]", special_descs)
            if isinstance(special_descs, (list, tuple))
            else []
        )
        special_text = " | ".join(str(s) for s in special_list if s)
    return leader_str, passive_str, special_text


def _load_default_cached_detail(tid: int) -> dict[str, Any] | None:
    cache_dir = os.path.join(AppPaths.get_cache_dir(), "cards")
    for reg in ("glb", "jp"):
        cp = os.path.join(cache_dir, f"card_{tid}_{reg}.json")
        if os.path.exists(cp):
            with (
                contextlib.suppress(OSError, json.JSONDecodeError, TypeError, ValueError),
                open(cp, encoding="utf-8") as fh,
            ):
                loaded = json.load(fh)
                if isinstance(loaded, dict):
                    return cast("dict[str, Any]", loaded)
    return None


def _extract_transform_detail_fields(
    tdetail: dict[str, Any] | None,
    *,
    card_is_eza: bool,
    card_is_seza: bool,
    has_seza_data: bool,
) -> tuple[str, str, list[str], list[int]]:
    """Extracts `(passive_text, sa_text, links, link_ids)` from a cached transformation card dict."""
    if not isinstance(tdetail, dict):
        return "", "", [], []
    if card_is_seza and tdetail.get("eza_passive_skill_description"):
        t_pass = str(tdetail.get("eza_passive_skill_description") or "")
    elif card_is_eza and tdetail.get("eza_passive_skill_description"):
        if has_seza_data:
            t_pass = str(
                tdetail.get("eza_passive_skill_description_pre")
                or tdetail.get("eza_passive_skill_description")
                or ""
            )
        else:
            t_pass = str(tdetail.get("eza_passive_skill_description") or "")
    else:
        t_pass = str(tdetail.get("passive_skill_description") or "")
    base_t_sa, _, _ = partition_super_attacks(tdetail, card_is_eza=card_is_eza)
    if base_t_sa:
        t_sa_text = " | ".join(s for s in base_t_sa if s)
    else:
        sa_list: list[Any] = list(
            (
                tdetail.get("special_descriptions_eza")
                if card_is_eza
                else tdetail.get("special_descriptions")
            )
            or []
        )
        t_sa_text = " | ".join(str(s) for s in sa_list if s)
    return t_pass, t_sa_text, _extract_links(tdetail), _safe_int_list(tdetail.get("link_ids") or [])


def _parse_transformations(
    data: dict[str, Any],
    base_element: int,
    base_links: list[str],
    base_link_ids: list[int],
    active_cond: str,
    active_eff: str,
    card_is_eza: bool,
    card_is_seza: bool,
    has_seza_data: bool,
    cached_detail_loader: Callable[[int], dict[str, Any] | None] | None,
    *,
    parsed_active: ParsedActiveSkill | None = None,
    parsed_domain: ParsedDomain | None = None,
    parsed_standby: ParsedStandby | None = None,
) -> list[CardForm]:
    _ = (active_cond, active_eff)
    base_name = str(data.get("name") or "")
    transformations: list[CardForm] = []
    loader = cached_detail_loader or _load_default_cached_detail
    trans_data = data.get("transformation_data")
    if isinstance(trans_data, list) and trans_data:
        for idx, raw_trans in enumerate(cast("list[Any]", trans_data), start=1):
            if not isinstance(raw_trans, dict):
                continue
            trans = cast("dict[str, Any]", raw_trans)
            fid = safe_int(trans.get("id"), 0)
            fname = str(trans.get("name") or f"Transform_{idx}")
            raw_t_descs: Any = trans.get("special_descriptions") or []
            t_sa_list: list[Any] | tuple[Any, ...] = (
                cast("list[Any] | tuple[Any, ...]", raw_t_descs)
                if isinstance(raw_t_descs, (list, tuple))
                else []
            )
            t_sa_text = " | ".join(str(s) for s in t_sa_list if s)
            t_pass_text = safe_str(trans.get("passive_skill_description"), "")
            t_links = _extract_links(trans)
            t_link_ids = _safe_int_list(trans.get("link_ids") or [])
            if (not t_pass_text or not t_links) and fid > 0:
                d_pass, d_sa, d_links, d_lids = _extract_transform_detail_fields(
                    loader(fid),
                    card_is_eza=card_is_eza,
                    card_is_seza=card_is_seza,
                    has_seza_data=has_seza_data,
                )
                t_pass_text = t_pass_text or d_pass
                t_sa_text = t_sa_text or d_sa
                t_links = t_links or d_links
                t_link_ids = t_link_ids or d_lids
            t_sa_parsed = parse_sa_tags_data(t_sa_text)
            t_sa_tags = sa_tags_from_parsed(t_sa_parsed)
            t_pass_tags = passive_tags_from_snapshot(parse_passive_snapshot(t_pass_text, t_sa_text))
            _kind, inferred_turn = infer_form_kind_and_turn(
                form_id=fid,
                form_index=idx,
                form_name=fname,
                base_card_name=base_name,
                active=parsed_active,
                domain=parsed_domain,
                standby=parsed_standby,
            )
            transformations.append(
                CardForm(
                    form_id=fid,
                    form_index=idx,
                    form_name=fname,
                    element=safe_int(trans.get("element"), base_element),
                    links=t_links,
                    link_ids=t_link_ids,
                    passive_skill_text=t_pass_text,
                    super_attack_text=t_sa_text,
                    passive_tags=t_pass_tags,
                    sa_tags=t_sa_tags,
                    min_turn=safe_int(trans.get("min_turn"), inferred_turn),
                )
            )
        return transformations

    if not (data.get("transformation_names") or data.get("transformation_ids")):
        return transformations

    t_names: list[Any] = list(data.get("transformation_names") or [])
    t_ids: list[Any] = list(data.get("transformation_ids") or [])
    t_elems: list[Any] = list(data.get("transformation_elements") or [])
    count = max(len(t_names), len(t_ids))

    for idx in range(count):
        tid = safe_int(t_ids[idx], 0) if idx < len(t_ids) else 0
        tname = str(t_names[idx]) if idx < len(t_names) else f"Transform_{idx + 1}"
        telem = safe_int(t_elems[idx], base_element) if idx < len(t_elems) else base_element

        t_pass, t_sa_text, t_links, t_link_ids = _extract_transform_detail_fields(
            loader(tid) if tid else None,
            card_is_eza=card_is_eza,
            card_is_seza=card_is_seza,
            has_seza_data=has_seza_data,
        )

        t_sa_tags = sa_tags_from_parsed(parse_sa_tags_data(t_sa_text))
        t_pass_tags = passive_tags_from_snapshot(parse_passive_snapshot(t_pass, t_sa_text))
        _kind, min_t = infer_form_kind_and_turn(
            form_id=tid,
            form_index=idx + 1,
            form_name=tname,
            base_card_name=base_name,
            active=parsed_active,
            domain=parsed_domain,
            standby=parsed_standby,
        )

        transformations.append(
            CardForm(
                form_id=tid,
                form_index=idx + 1,
                form_name=tname,
                element=telem,
                links=t_links or list(base_links),
                link_ids=t_link_ids or list(base_link_ids),
                passive_skill_text=t_pass,
                super_attack_text=t_sa_text,
                passive_tags=t_pass_tags,
                sa_tags=t_sa_tags,
                min_turn=min_t,
            )
        )

    return transformations


def parse_card_from_dokkandb(
    cls: Any,
    data: dict[str, Any],
    is_rainbow: bool = False,
    is_eza: bool | None = None,
    is_seza: bool | None = None,
    categories_catalog: list[dict[str, Any]] | None = None,
    cached_detail_loader: Callable[[int], dict[str, Any] | None] | None = None,
    potential_percent: int = 0,
    swipe_page: int = 0,
    grid_slot: int = 0,
) -> DokkanCard:
    """Builds a fully parsed DokkanCard in a single deterministic pass."""
    has_eza_data, has_seza_data = infer_eza_seza_flags(data)
    if is_seza is not None:
        card_is_seza = bool(is_seza)
    elif is_eza is not None:
        card_is_seza = False
    else:
        card_is_seza = has_seza_data
    card_is_eza = (
        (bool(is_eza) or card_is_seza) if is_eza is not None else (has_eza_data or card_is_seza)
    )

    leader, passive_text, special_text = _select_detail_skill_texts(
        data, card_is_eza, card_is_seza, has_eza_data, has_seza_data
    )
    raw_cats: Any = data.get("category_names") or []
    categories = (
        [str(c) for c in cast("list[Any] | tuple[Any, ...]", raw_cats)]
        if isinstance(raw_cats, (list, tuple))
        else []
    )
    category_ids = _safe_int_list(data.get("category_ids") or [])
    links = _extract_links(data)
    parsed_link_ids = _safe_int_list(data.get("link_ids") or [])

    cid = safe_int(data.get("id") or data.get("real_id"), 0)
    thumb_id = str(cid)[:-1] + "0" if cid else "0"
    thumb_url = SUPABASE_CHAR_THUMB_URL_TEMPLATE.format(thumb_id=thumb_id)
    rarity = safe_int(data.get("rarity"), 4) or 4
    element = safe_int(data.get("element"), 0)
    name = str(data.get("name") or "Unknown")

    active_name = str(data.get("active_skill_name") or "")
    active_cond = str(data.get("active_skill_condition") or "")
    active_eff = str(data.get("active_skill_effect") or "")
    standby_name = str(data.get("standby_skill_name") or "")
    standby_cond = str(data.get("standby_skill_condition") or "")
    standby_eff = str(data.get("standby_skill_effect") or "")

    snap = parse_passive_snapshot(passive_text, special_text, active_eff)
    sa_tags = SATags(
        stacks_def=snap.stacks_def,
        stacks_atk=snap.stacks_atk,
        raise_def_turns=snap.raise_def_turns,
        raise_atk_turns=snap.raise_atk_turns,
        is_aoe=snap.is_aoe,
    )
    passive_tags = passive_tags_from_snapshot(snap)
    base_form = CardForm(
        form_id=cid,
        form_index=0,
        form_name=name,
        element=element,
        links=list(links),
        link_ids=list(parsed_link_ids),
        passive_skill_text=passive_text,
        super_attack_text=special_text,
        passive_tags=passive_tags,
        sa_tags=sa_tags,
        min_turn=1,
    )
    profile = build_defense_profile(snap, base_form, has_passive_text=bool(passive_text.strip()))
    leader_spec = (
        leader_spec_from_parsed(
            parse_leader_spec_data(leader, categories_catalog=categories_catalog)
        )
        if categories_catalog is not None
        else None
    )
    _, unit_sas, ex_sa = partition_super_attacks(data, card_is_eza=card_is_eza)
    parsed_active = parse_active_skill_structured(data)
    parsed_domain = parse_domain_structured(data)
    raw_tids = _safe_int_list(data.get("transformation_ids") or [])
    eff_loader = cached_detail_loader or _load_default_cached_detail
    standby_form_detail = (
        eff_loader(raw_tids[0]) if (raw_tids and (standby_name or standby_eff)) else None
    )
    parsed_standby = parse_standby_structured(data, raw_tids, standby_form_data=standby_form_detail)
    transformations = _parse_transformations(
        data,
        element,
        links,
        parsed_link_ids,
        active_cond,
        active_eff,
        card_is_eza,
        card_is_seza,
        has_seza_data,
        cached_detail_loader,
        parsed_active=parsed_active,
        parsed_domain=parsed_domain,
        parsed_standby=parsed_standby,
    )

    eff_pot = snap_potential_percentage(
        potential_percent if potential_percent > 0 else (100 if is_rainbow else 0)
    )
    common_kwargs: dict[str, Any] = {
        "id": cid,
        "name": name,
        "subname": str(data.get("subname") or ""),
        "rarity": rarity,
        "element": element,
        "leader_skill": leader,
        "leader_spec": leader_spec,
        "passive_skill": passive_text,
        "super_attack": special_text,
        "categories": categories,
        "category_ids": category_ids,
        "links": links,
        "link_ids": parsed_link_ids,
        "defense": safe_int(data.get("def_max") or data.get("defense"), 0),
        "thumb_url": thumb_url,
        "has_eza": bool(card_is_eza),
        "is_eza": bool(card_is_eza),
        "is_seza": bool(card_is_seza),
        "is_rainbow": bool(is_rainbow or eff_pot >= 100),
        "potential_percent": eff_pot,
        "swipe_page": swipe_page,
        "grid_slot": grid_slot,
        "active_skill_name": active_name,
        "active_skill_condition": active_cond,
        "active_skill_effect": active_eff,
        "standby_skill_name": standby_name,
        "standby_skill_condition": standby_cond,
        "standby_skill_effect": standby_eff,
        "unit_super_attacks": unit_sas,
        "ex_super_attack": ex_sa,
        "base_form": base_form,
        "transformations": transformations,
    }
    try:
        return cls(**common_kwargs, precomputed_profile=profile)
    except TypeError:
        return cls(**common_kwargs)


def parse_category_leader(item: dict[str, Any], category_id: int) -> dict[str, Any]:
    """Parses leader skill efficacy and stat boosts for a specific category from a category leader item."""
    card_id = int(item.get("id", 0))
    name = str(item.get("name", ""))

    base_boost = 0.0
    extra_boost = 0.0
    hp_stat = 0.0
    ki = 0
    is_main = False
    is_extra = False

    leader_skills: list[Any] = list(item.get("leader_skills", []) or [])
    for raw_ls in leader_skills:
        if not isinstance(raw_ls, dict):
            continue
        ls = cast("dict[str, Any]", raw_ls)
        sub_targets: list[Any] = list(ls.get("sub_target_types", []) or [])
        cat_match = any(
            isinstance(st, dict)
            and int(cast("dict[str, Any]", st).get("target_value", -1)) == int(category_id)
            for st in sub_targets
        )
        if not cat_match:
            continue

        eff_type = ls.get("efficacy_type")
        eff_vals_raw = ls.get("efficacy_values")
        parsed: list[Any] = []
        if isinstance(eff_vals_raw, str):
            try:
                parsed = json.loads(eff_vals_raw)
                if isinstance(parsed, str):
                    parsed = json.loads(parsed)
            except (json.JSONDecodeError, TypeError, ValueError):
                parsed = []
        elif isinstance(eff_vals_raw, list):
            parsed = cast("list[Any]", eff_vals_raw)

        parsed_vals: Any = parsed
        if not isinstance(parsed_vals, list) or not parsed_vals:
            continue
        parsed = cast("list[Any]", parsed_vals)

        try:
            if eff_type == 82:
                if len(parsed) >= 2:
                    flag = int(parsed[0])
                    val = float(parsed[1])
                    if flag == 31:
                        base_boost = max(base_boost, val)
                        hp_stat = max(hp_stat, val)
                        is_main = True
                    elif flag == 64:
                        extra_boost = max(extra_boost, val)
                        is_extra = True
            elif eff_type == 104:
                if len(parsed) >= 2:
                    hp_val = float(parsed[0])
                    atk_def_val = float(parsed[1])
                    base_boost = max(base_boost, atk_def_val)
                    hp_stat = max(hp_stat, hp_val)
                    is_main = True
            elif eff_type in (5, 83):
                if eff_type == 5 and len(parsed) >= 1:
                    ki = max(ki, int(parsed[0]))
                elif eff_type == 83 and len(parsed) >= 2:
                    ki = max(ki, int(parsed[1]))
        except (ValueError, TypeError):
            continue

    return {
        "card_id": card_id,
        "name": name,
        "base_boost_pct": float(base_boost),
        "extra_boost_pct": float(extra_boost),
        "total_boost_pct": float(base_boost + extra_boost),
        "hp_stat_pct": float(hp_stat),
        "ki": int(ki),
        "is_main_leader": bool(is_main),
        "is_extra_leader": bool(is_extra),
    }


def build_category_leaders_map(
    raw_leaders: list[Any], category_id: int
) -> dict[int, dict[str, Any]]:
    """Builds a card_id-indexed dictionary of parsed leader stats for a category."""
    result: dict[int, dict[str, Any]] = {}
    for item in raw_leaders:
        if isinstance(item, dict) and "id" in item:
            parsed = parse_category_leader(cast("dict[str, Any]", item), category_id)
            cid = parsed["card_id"]
            if cid > 0:
                result[cid] = parsed
    return result


__all__ = [
    "build_category_leaders_map",
    "infer_eza_seza_flags",
    "parse_card_from_dokkandb",
    "parse_category_leader",
]
