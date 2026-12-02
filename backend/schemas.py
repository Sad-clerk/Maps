"""Модели входных данных API (проверяются автоматически)."""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from .config import CATEGORIES, PACES, STATUSES, in_city
from .routing.planner import LIMIT_MAX

USERNAME_PATTERN = r"^[A-Za-zА-Яа-яЁё0-9_.\-]{3,30}$"


class Credentials(BaseModel):
    username: str = Field(pattern=USERNAME_PATTERN)
    password: str = Field(min_length=6, max_length=128)


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=30)
    password: str = Field(min_length=1, max_length=128)


class PointBody(BaseModel):
    lat: float
    lon: float
    name: str = Field(default="", max_length=200)

    @field_validator("lon")
    @classmethod
    def _inside_city(cls, lon: float, info):
        lat = info.data.get("lat")
        if lat is not None and not in_city(lat, lon):
            raise ValueError("Точка находится за пределами Москвы — первая версия сервиса работает только в Москве.")
        return lon


class LimitBody(BaseModel):
    mode: str = Field(pattern="^(time|distance)$")
    value: float = Field(gt=0)
    approx: bool = False

    @field_validator("value")
    @classmethod
    def _range(cls, value: float, info):
        mode = info.data.get("mode")
        if mode == "time" and not 15 <= value <= LIMIT_MAX["time"]:
            raise ValueError("Время прогулки — от 15 минут до 8 часов.")
        if mode == "distance" and not 0.5 <= value <= LIMIT_MAX["distance"]:
            raise ValueError("Длина прогулки — от 0,5 до 30 км.")
        return value


class BuildBody(BaseModel):
    start: PointBody
    end: Optional[PointBody] = None
    # Где закончить: loop — вернуться в А, point — в точке Б, metro — у любого метро,
    # any — без разницы (у последней остановки). Не указано: point, если есть Б, иначе loop.
    finish: Optional[str] = Field(default=None, pattern="^(loop|point|metro|any)$")
    limit: LimitBody
    pace: str = "normal"
    must_place_ids: List[int] = Field(default_factory=list, max_length=10)
    optional_place_ids: List[int] = Field(default_factory=list, max_length=20)
    interests: List[str] = Field(default_factory=list, max_length=10)
    force_place_ids: List[int] = Field(default_factory=list, max_length=30)

    @field_validator("pace")
    @classmethod
    def _pace(cls, pace: str):
        if pace not in PACES:
            raise ValueError("Неизвестный темп ходьбы.")
        return pace

    @model_validator(mode="after")
    def _finish(self):
        if self.finish is None:
            self.finish = "point" if self.end is not None else "loop"
        if self.finish == "point" and self.end is None:
            raise ValueError("Укажите точку Б или выберите другой вариант финиша.")
        return self

    @field_validator("interests")
    @classmethod
    def _interests(cls, interests: List[str]):
        unknown = [i for i in interests if i not in CATEGORIES]
        if unknown:
            raise ValueError("Неизвестная категория интересов: " + ", ".join(unknown))
        return interests


class StartWalkBody(BaseModel):
    kind: str = Field(pattern="^(short|optimal|max)$")


class FinishWalkBody(BaseModel):
    rating: str = Field(pattern="^(fit|unfit)$")
    actual_minutes: Optional[int] = Field(default=None, ge=1, le=1440)


class ComplaintBody(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class ReviewBody(BaseModel):
    action: str = Field(pattern="^(approve|reject)$")
    reason: str = Field(default="", max_length=300)
    block_author: bool = False


class ResolveBody(BaseModel):
    action: str = Field(pattern="^(remove|keep)$")
    block_author: bool = False


class PlaceStatusBody(BaseModel):
    status: str
    comment: str = Field(default="", max_length=500)

    @field_validator("status")
    @classmethod
    def _status(cls, status: str):
        if status not in STATUSES:
            raise ValueError("Неизвестный статус места.")
        return status


class BlockBody(BaseModel):
    blocked: bool
    reason: str = Field(default="", max_length=300)


class RoleBody(BaseModel):
    role: str = Field(pattern="^(user|moderator|admin)$")


class PlaceBody(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    category: str
    lat: float
    lon: float
    visit_minutes: int = Field(ge=0, le=240)
    description: str = Field(default="", max_length=600)
    address: str = Field(default="", max_length=200)
    popularity: int = Field(default=2, ge=1, le=3)
    partner_note: str = Field(default="", max_length=200)

    @field_validator("category")
    @classmethod
    def _category(cls, category: str):
        if category not in CATEGORIES:
            raise ValueError("Неизвестная категория места.")
        return category

    @field_validator("lon")
    @classmethod
    def _inside_city(cls, lon: float, info):
        lat = info.data.get("lat")
        if lat is not None and not in_city(lat, lon):
            raise ValueError("Координаты находятся за пределами Москвы.")
        return lon
