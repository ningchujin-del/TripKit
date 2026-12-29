"""Start the local API using the database explicitly configured in backend/.env."""
import os
from pathlib import Path
import sys

from dotenv import dotenv_values

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
database_url = dotenv_values(root / '.env').get('DATABASE_URL')
if not database_url:
    raise SystemExit('Set DATABASE_URL in backend/.env before starting the backend.')
os.environ['DATABASE_URL'] = database_url

if __name__ == '__main__':
    import uvicorn
    # SSE connections may last ten minutes. Bound graceful shutdown so an open
    # dashboard cannot hold the local reload indefinitely; clients reconnect.
    uvicorn.run('app.main:app', host='127.0.0.1', port=8000, reload=True,
                reload_dirs=[str(root / 'app')], timeout_graceful_shutdown=3)
