from sqlalchemy import Integer
from sqlalchemy.orm import Mapped, mapped_column


class IdMixin:
    """自增整型主键，供各模型复用。"""

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
