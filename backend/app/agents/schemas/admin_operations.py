from typing import Literal
from uuid import UUID, uuid4
from pydantic import Field
from app.agents.state import Contract

ActionName = Literal[
    'search_attractions', 'get_attraction', 'collect_attractions', 'update_attraction',
    'locate_attraction', 'reindex_attraction', 'get_index_status', 'get_collection_status',
    'search_local_contents', 'create_local_draft', 'get_statistics', 'list_cities',
    'list_users', 'list_roles', 'delete_attractions',
]


class AdminCommandRequest(Contract):
    request_id: UUID = Field(default_factory=uuid4)
    conversation_id: UUID | None = None
    instruction: str = Field(min_length=1, max_length=4000)
    context: dict[str, str | int | float | None] = Field(default_factory=dict, max_length=15)


class AdminToolCall(Contract):
    name: ActionName
    arguments: dict = Field(default_factory=dict, max_length=12)


class AdminOperationPlan(Contract):
    goal: str = Field(max_length=500)
    actions: list[AdminToolCall] = Field(default_factory=list, max_length=4)
    clarification: str = Field(default='', max_length=1000)


class SearchArgs(Contract):
    keyword: str = Field(default='', max_length=100)
    city: str = Field(default='', max_length=100)
    limit: int = Field(default=10, ge=1, le=20)


class AttractionArgs(Contract):
    attraction_id: int | None = Field(default=None, gt=0)
    target_name: str = Field(default='', max_length=100)


class ScenicSearchArgs(SearchArgs):
    image_status: Literal['any', 'missing', 'present'] = 'any'


class DeleteAttractionsArgs(AttractionArgs):
    city: str = Field(default='', max_length=100)
    missing_images: bool = False


class UpdateAttractionArgs(AttractionArgs):
    changes: dict = Field(min_length=1, max_length=10)


class CollectArgs(Contract):
    instruction: str = Field(min_length=2, max_length=2000)
    max_attractions: int = Field(default=5, ge=1, le=10)


class CollectionStatusArgs(Contract):
    collection_id: int | None = Field(default=None, gt=0)


class LocalDraftArgs(Contract):
    city: str = Field(default='', max_length=100)
    title: str = Field(min_length=1, max_length=150)
    body: str = Field(min_length=1, max_length=10000)
    kind: Literal['recommendation', 'announcement', 'route'] = 'recommendation'


class EmptyArgs(Contract):
    pass
