"""Moji IDs from user-supplied V1--城市信息列表_20210705.xlsx (Sheet1).

Do not substitute administrative area codes, pinyin, or guessed identifiers.
"""
import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def city_rows():
    return json.loads((Path(__file__).resolve().parents[1] / 'data' / 'moji_cities.json').read_text(encoding='utf-8'))


def moji_city_id(name):
    target = str(name or '').strip().removesuffix('市')
    matches = [row for row in city_rows() if row['kind'] == 0
               and str(row['name']).removesuffix('市') == target]
    return matches[0]['id'] if len(matches) == 1 else None
