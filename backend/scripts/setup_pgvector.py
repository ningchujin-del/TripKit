"""Enable the already-installed pgvector extension in the configured PostgreSQL database."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.db.session import engine


def main():
    if engine.dialect.name != 'postgresql':
        raise SystemExit('DATABASE_URL 必须指向 PostgreSQL')
    with engine.begin() as db:
        if not db.scalar(text("SELECT 1 FROM pg_available_extensions WHERE name='vector'")):
            raise SystemExit('本机 PostgreSQL 尚未安装 pgvector 扩展文件，请先安装与 PostgreSQL 版本匹配的 pgvector 扩展')
        db.execute(text('CREATE EXTENSION IF NOT EXISTS vector'))
        version = db.scalar(text("SELECT extversion FROM pg_extension WHERE extname='vector'"))
        db.execute(text('CREATE TEMP TABLE pgvector_setup_check (id integer, embedding vector(3)) ON COMMIT DROP'))
        db.execute(text("INSERT INTO pgvector_setup_check VALUES (1, '[1,0,0]'), (2, '[0,1,0]')"))
        nearest = db.scalar(text("SELECT id FROM pgvector_setup_check ORDER BY embedding <=> '[1,0,0]'::vector LIMIT 1"))
        assert nearest == 1, '向量相似度排序验证失败'
    print(f'pgvector {version} 已启用；向量写入和余弦 Top-K 查询验证通过。')


if __name__ == '__main__':
    main()
