"""重置数据库：清空 public schema 全部旧表，再按新模型建表并写入种子数据。

用法：python scripts/reset_db.py
"""
from sqlalchemy import text

from app.core.config import settings
from app.db.session import engine
from app.db.init_db import init_db, seed_roles


def main():
    with engine.begin() as conn:
        count = conn.execute(
            text("SELECT count(*) FROM pg_tables WHERE schemaname='public'")
        ).scalar()
        if count:
            print(f"[1/3] 清空 public schema 的 {count} 张旧表 ...")
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
        else:
            print("[1/3] public schema 已为空，跳过清空")

    print("[2/3] 按新模型建表 ...")
    init_db()

    print("[3/3] 写入默认角色种子数据 ...")
    seed_roles()

    # 校验结果
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
        ).fetchall()
    print(f"完成，共 {len(rows)} 张表：")
    for r in rows:
        print("  -", r[0])


if __name__ == "__main__":
    main()
