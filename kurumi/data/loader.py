from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

DEFAULT_DATA_DIR = Path(__file__).resolve().parent


class ItemDef(BaseModel):
    item_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = ""
    category: Literal["upgrade", "consumable", "cosmetic", "collectible", "tool", "material"] = (
        "collectible"
    )
    price: int = Field(ge=0)
    in_shop: bool = True
    usable: bool = False
    effect: Literal["none", "expand_bank", "coin_box", "equip_title"] = "none"
    effect_value: int | str | None = None


class AchievementDef(BaseModel):
    achievement_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = ""
    trigger_event: str = Field(min_length=1)
    metric: str = Field(min_length=1)
    threshold: int = Field(ge=1)
    reward_coins: int = Field(default=0, ge=0)


class JobDef(BaseModel):
    job_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = ""
    base_pay: int = Field(ge=1)
    xp_per_shift: int = Field(ge=1)
    min_level: int = Field(default=0, ge=0)


class ZoneDropDef(BaseModel):
    item_id: str = Field(min_length=1)
    weight: int = Field(ge=1)
    min_qty: int = Field(default=1, ge=1)
    max_qty: int = Field(default=1, ge=1)


class ZoneDef(BaseModel):
    zone_id: str = Field(min_length=1)
    activity: Literal["mine", "fish", "forage"]
    name: str = Field(min_length=1)
    required_tool: str = Field(min_length=1)
    drops: list[ZoneDropDef] = Field(min_length=1)


class RecipeDef(BaseModel):
    recipe_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = ""
    coin_cost: int = Field(default=0, ge=0)
    ingredients: dict[str, int]
    output_item_id: str = Field(min_length=1)
    output_qty: int = Field(default=1, ge=1)


class QuestDef(BaseModel):
    quest_id: str = Field(min_length=1)
    period_type: Literal["daily", "weekly"]
    name: str = Field(min_length=1)
    description: str = ""
    trigger_event: str = Field(min_length=1)
    target: int = Field(ge=1)
    reward_coins: int = Field(default=0, ge=0)
    reward_xp: int = Field(default=0, ge=0)


class PetSpeciesDef(BaseModel):
    species_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    emoji: str = "🐾"
    rarity: Literal["common", "uncommon", "rare", "epic", "legendary"]
    egg_pool: Literal["basic", "mystic", "both"]
    base_atk: int = Field(ge=1)
    base_def: int = Field(ge=1)
    base_hunt: int = Field(ge=1)
    base_end: int = Field(ge=1)


class TriviaQuestionDef(BaseModel):
    question_id: str = Field(min_length=1)
    category: Literal["anime", "games", "geral", "ciencia"]
    question: str = Field(min_length=1)
    options: list[str] = Field(min_length=4, max_length=4)
    correct_idx: int = Field(ge=0, le=3)


class CatalogRegistry:
    """Validated in-memory registry of static items, achievements, jobs, zones, recipes, quests, pets, and trivia."""

    def __init__(
        self,
        *,
        items: dict[str, ItemDef],
        achievements: dict[str, AchievementDef],
        jobs: dict[str, JobDef],
        zones: dict[str, ZoneDef],
        recipes: dict[str, RecipeDef],
        quests: dict[str, QuestDef],
        pets: dict[str, PetSpeciesDef],
        trivia: list[TriviaQuestionDef],
    ) -> None:
        self.items = items
        self.achievements = achievements
        self.jobs = jobs
        self.zones = zones
        self.recipes = recipes
        self.quests = quests
        self.pets = pets
        self.trivia = trivia

    @classmethod
    def load(cls, data_dir: Path = DEFAULT_DATA_DIR) -> CatalogRegistry:
        items = _load_map(data_dir / "items.json", ItemDef, "item_id")
        achievements = _load_map(data_dir / "achievements.json", AchievementDef, "achievement_id")
        jobs = _load_map(data_dir / "jobs.json", JobDef, "job_id")
        zones = _load_map(data_dir / "zones.json", ZoneDef, "zone_id")
        recipes = _load_map(data_dir / "recipes.json", RecipeDef, "recipe_id")
        quests = _load_map(data_dir / "quests.json", QuestDef, "quest_id")
        pets = _load_map(data_dir / "pets.json", PetSpeciesDef, "species_id")
        trivia_map = _load_map(data_dir / "trivia.json", TriviaQuestionDef, "question_id")
        return cls(
            items=items,
            achievements=achievements,
            jobs=jobs,
            zones=zones,
            recipes=recipes,
            quests=quests,
            pets=pets,
            trivia=list(trivia_map.values()),
        )

    def achievements_for_event(self, event_type: str) -> list[AchievementDef]:
        return [a for a in self.achievements.values() if a.trigger_event == event_type]

    def zones_for_activity(self, activity: str) -> list[ZoneDef]:
        return [z for z in self.zones.values() if z.activity == activity]

    def quests_by_period(self, period_type: str) -> list[QuestDef]:
        return [q for q in self.quests.values() if q.period_type == period_type]

    def trivia_by_category(self, category: str | None = None) -> list[TriviaQuestionDef]:
        if category is None:
            return list(self.trivia)
        return [q for q in self.trivia if q.category == category]


def _load_map[T: BaseModel](path: Path, model_cls: type[T], key_attr: str) -> dict[str, T]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    result: dict[str, T] = {}
    for entry in raw:
        obj = model_cls.model_validate(entry)
        key = str(getattr(obj, key_attr))
        if key in result:
            raise ValueError(f"Duplicate {key_attr} in {path.name}: {key}")
        result[key] = obj
    return result
