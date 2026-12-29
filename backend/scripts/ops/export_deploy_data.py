"""Export business content, images and vectors while excluding credentials and sessions.

Preconditions: run from backend with the intended production-like database configured,
and ensure the output path has enough protected storage before exporting.
"""
import argparse
import json
from pathlib import Path
import sys
root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
from app.core.config import settings  # noqa: E402
from app.db.session import engine  # noqa: E402
from app.db.deployment_data import write_snapshot  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=root.parent/'deploy/data/business-data.json.gz')
    args = parser.parse_args()
    # Scan actual secret values without printing them or embedding .env in the package.
    secrets = [value.get_secret_value() for value in vars(settings).values() if hasattr(value, 'get_secret_value')]
    if engine.url.password:
        secrets.append(engine.url.password)
    manifest = write_snapshot(engine, args.output, secret_values=secrets)
    print(json.dumps(manifest, ensure_ascii=True))


if __name__ == '__main__':
    main()
