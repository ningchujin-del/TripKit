import json
from app.core.media_security import bitmap_data_url
from urllib.parse import urlparse
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AVATAR_MAX_BYTES = 5 * 1024 * 1024
# Data URLs include base64 expansion and a MIME header.
AVATAR_MAX_DATA_URL_LENGTH = ((AVATAR_MAX_BYTES + 2) // 3) * 4 + 64


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Login(Input):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=128)


class Register(Input):
    username: str = Field(min_length=2, max_length=50, pattern=r"^[\w.@-]+$")
    email: str = Field(min_length=3, max_length=120, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=10, max_length=128)
    province: str = Field(min_length=1, max_length=50)
    city: str = Field(min_length=1, max_length=50)


class AccountInput(Input):
    username: str = Field(min_length=2, max_length=50, pattern=r'^[\w.@-]+$')
    email: str = Field(min_length=3, max_length=120, pattern=r'^[^\s@]+@[^\s@]+\.[^\s@]+$')
    province: str = Field(min_length=1, max_length=50)
    city: str = Field(min_length=1, max_length=50)
    avatar: str = Field(default='', max_length=AVATAR_MAX_DATA_URL_LENGTH)
    signature: str = Field(default='', max_length=200)

    @field_validator('avatar')
    @classmethod
    def valid_avatar(cls, value):
        if not value:
            return value
        if value.startswith('data:'):
            return bitmap_data_url(value, AVATAR_MAX_BYTES)
        else:
            parsed = urlparse(value)
            if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('头像地址必须使用 HTTPS，或上传图片')
        return value


class PasswordInput(Input):
    current_password: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=6, max_length=128)


class AdminAccountInput(AccountInput):
    password: str = Field(default='', max_length=128)

    @field_validator('password')
    @classmethod
    def password_length(cls, value):
        if value and len(value) < 6:
            raise ValueError('新密码至少 6 位')
        return value


class CityInput(Input):
    province: str = Field(min_length=1, max_length=50)
    city: str = Field(min_length=1, max_length=50, pattern=r'^[\u4e00-\u9fffA-Za-z·]+$')
    plate_prefix: str = Field(min_length=2, max_length=10)


class ProfileInput(Input):
    email: str = Field(min_length=3, max_length=120, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    display_name: str = Field(default="", max_length=50)
    interests: list[str] = Field(default_factory=list, max_length=12)
    pace: Literal["relaxed", "balanced", "packed"] = "balanced"
    budget: int = Field(default=5000, ge=100, le=1000000)

    @field_validator("interests")
    @classmethod
    def valid_interests(cls, values):
        allowed = {"历史文化", "城市漫步", "自然风光", "当地美食", "亲子旅行", "艺术展览"}
        if not set(values) <= allowed:
            raise ValueError("包含无效旅行偏好")
        return list(dict.fromkeys(values))


class AttractionLocationInput(Input):
    name: str = Field(default='', max_length=100)
    address: str = Field(default='', max_length=255)


class AttractionInput(Input):
    poi_id: str | None = Field(default=None, max_length=100)
    category: Literal['自然风光', '历史人文', '主题乐园', '城市地标', '休闲度假', '其他'] = '其他'
    level: Literal['', '1A', '2A', '3A', '4A', '5A'] = ''
    coordinate_system: Literal['GCJ02', 'WGS84'] = 'GCJ02'
    destination_id: int | None = Field(default=None, gt=0)
    name: str = Field(min_length=1, max_length=100)
    address: str = Field(default="", max_length=255)
    latitude: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    ticket_price: float | None = Field(default=0, ge=0, le=1000000, allow_inf_nan=False)
    description: str = Field(default='', max_length=5000)
    opening_hours: str = Field(default='', max_length=300)
    contact_phone: str = Field(default='', max_length=50)
    cover_image: str = Field(default='', max_length=((5 * 1024 * 1024 + 2) // 3) * 4 + 64)

    @field_validator('name')
    @classmethod
    def meaningful_name(cls, value):
        from app.services.attraction_identity import normalize
        if not normalize(value):
            raise ValueError('景点名称不能只包含空白或标点')
        return value

    @field_validator('cover_image')
    @classmethod
    def valid_cover(cls, value):
        value = value.strip()
        if not value:
            return value
        if value.startswith('data:'):
            return bitmap_data_url(value, 5 * 1024 * 1024)
        else:
            parsed = urlparse(value)
            if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('封面地址必须使用 HTTPS，或上传图片')
            if len(value) > 2048:
                raise ValueError('封面图片地址不能超过 2048 个字符')
        return value

    @model_validator(mode='after')
    def coordinate_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError('经度和纬度需同时填写，或同时留空')
        if self.longitude is not None and self.coordinate_system == 'WGS84':
            from app.services.coordinates import wgs84_to_gcj02
            self.longitude, self.latitude = wgs84_to_gcj02(self.longitude, self.latitude)
            self.coordinate_system = 'GCJ02'
        return self


class LocalContentInput(Input):
    region: str = Field(min_length=1, max_length=100)
    kind: Literal["recommendation", "announcement", "route"]
    title: str = Field(min_length=1, max_length=150)
    body: str = Field(min_length=1, max_length=10000)
    published: bool = False


class UserCreate(Input):
    username: str = Field(min_length=2, max_length=50, pattern=r"^[\w.@-]+$")
    email: str = Field(min_length=3, max_length=120, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=10, max_length=128)
    role_ids: list[int] = Field(min_length=1, max_length=20)
    region: str = Field(default="", max_length=100)
    province: str = Field(min_length=1, max_length=50)
    city: str = Field(min_length=1, max_length=50)


class UserEdit(Input):
    status: Literal["active", "disabled"]
    role_ids: list[int] = Field(min_length=1, max_length=20)
    region: str = Field(default="", max_length=100)


class RoleInput(Input):
    name: str = Field(min_length=2, max_length=50)
    code: str = Field(min_length=2, max_length=30, pattern=r"^[a-z][a-z0-9_]+$")
    description: str = Field(max_length=200)
    permissions: list[str] = Field(max_length=50)


class GuideInput(Input):
    payload: dict

    @field_validator("payload")
    @classmethod
    def validate_plan(cls, value):
        # Measure actual UTF-8 payload, not six-character escaped Chinese text.
        # Multi-day sourced guides legitimately include facts, citations and media.
        if len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')) > 2_000_000:
            raise ValueError("攻略内容过大")
        req = value.get("requirements", {})
        if not isinstance(req, dict) or not isinstance(req.get("destination"), str) or not 1 <= len(req["destination"].strip()) <= 100:
            raise ValueError("缺少目的地")
        if not isinstance(value.get("title"), str) or not 1 <= len(value["title"]) <= 150:
            raise ValueError("攻略标题无效")
        days = value.get("days")
        if not isinstance(days, list) or not 1 <= len(days) <= 14 or any(not isinstance(d, dict) for d in days):
            raise ValueError("行程天数需为 1 到 14 天")
        return value


class ReviewInput(Input):
    decision: Literal["published", "rejected"]
    note: str = Field(default='', max_length=1000)


class DestinationInput(Input):
    name: str = Field(min_length=1, max_length=100)
    country: str = Field(min_length=1, max_length=50)
    province: str = Field(max_length=50)
    city: str = Field(min_length=1, max_length=50)
    description: str = Field(max_length=3000)


class ConfigInput(Input):
    site_name: str = Field(min_length=1, max_length=60)
    generation_enabled: bool
    max_days: int = Field(ge=1, le=14)
    review_required: Literal[True] = True
    agent_model: str = Field(default="", max_length=100, pattern=r"^[\w./:-]*$")
    agent_max_revisions: int = Field(default=2, ge=0, le=12)
    agent_itinerary_max_replans: int = Field(default=2, ge=0, le=10)
    agent_timeout_seconds: int = Field(default=600, ge=30, le=1800)
    agent_node_timeout_seconds: int = Field(default=150, ge=5, le=180)
    weather_enabled: bool = True


class PersonalInput(Input):
    favorites: list[str] = Field(max_length=100)
    recent: list[str] = Field(max_length=20)

    @field_validator("favorites", "recent")
    @classmethod
    def valid_ids(cls, ids):
        if any(len(i) > 80 for i in ids):
            raise ValueError("无效的目的地编号")
        return list(dict.fromkeys(ids))


class PersonalAction(Input):
    key: str = Field(min_length=1, max_length=80)
    action: Literal["favorite", "unfavorite", "view", "remove_recent", "clear_recent"]


class CityAssignment(Input):
    city: str = Field(min_length=1, max_length=100)


