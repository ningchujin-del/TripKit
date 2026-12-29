"""数据库初始化：建表 + 种子数据。"""
from sqlalchemy.orm import Session

from app.db.session import Base, engine, SessionLocal
import app.db.base  # noqa: F401  导入全部模型，注册到 Base.metadata


def init_db(drop_first: bool = False) -> None:
    """创建全部表；drop_first=True 时先删后建（开发期重置用）。"""
    if drop_first:
        Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    from app.db.upgrades import upgrade_identity_schema
    upgrade_identity_schema(engine)


def seed_roles(db: Session | None = None) -> None:
    """写入默认角色（幂等：已有数据则跳过）。"""
    from app.seed import seed

    own = db is None
    if own:
        db = SessionLocal()
    try:
        seed(db)
    finally:
        if own:
            db.close()


if __name__ == "__main__":
    init_db()
    seed_roles()
    print("数据库初始化完成")
