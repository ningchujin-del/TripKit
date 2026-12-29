from pydantic import Field, model_validator
from app.schemas.access import Input, GuideInput


class SearchInput(Input):
    query: str = Field(min_length=1, max_length=100)


class LikeInput(Input):
    liked: bool


class CommentInput(Input):
    body: str = Field(min_length=2, max_length=1000)


class UploadInput(Input):
    title: str = Field(min_length=2, max_length=150)
    city: str = Field(min_length=1, max_length=100)
    body: str = Field(default='', max_length=50000)
    filename: str = Field(default='', max_length=150)
    payload: dict | None = None
    attraction_ids: list[int] = Field(default_factory=list, max_length=200)

    @model_validator(mode='after')
    def content(self):
        if self.payload is not None:
            GuideInput(payload=self.payload)
            for day in self.payload['days']:
                stops = day.get('stops', [])
                if not isinstance(stops, list) or len(stops) > 50 or any(not isinstance(stop, dict) for stop in stops):
                    raise ValueError('每日活动需为对象数组，最多 50 项')
                if 'title' in day and not isinstance(day['title'], str):
                    raise ValueError('每日标题需为文字')
                if any(not isinstance(stop[field], str) for stop in stops for field in ('name', 'time', 'description') if field in stop):
                    raise ValueError('活动名称、时间和说明需为文字')
        if (self.payload is None or self.payload.get('format') == 'article') and len(self.body) < 20:
            raise ValueError('请填写至少 20 字的攻略，或导入结构化行程 JSON')
        return self
