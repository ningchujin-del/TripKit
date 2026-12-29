"""Build the local, simplified city overview from documented administrative boundaries.

Build-time download only: no map-provider requests are needed in the product.
Run from backend: venv/Scripts/python.exe scripts/build_city_boundaries.py
"""
import hashlib
import json
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT/'.runtime/city-geo-source'
BASE = 'https://geo.datav.aliyun.com/areas_v3/bound/'
# Municipalities and special administrative regions are city-level units here;
# their internal districts must not be presented as separate prefecture cities.
CITY_PROVINCES = {110000,120000,310000,500000,810000,820000}


def get(code):
    path = CACHE/f'{code}_full.json'
    if path.exists():
        return json.loads(path.read_text(encoding='utf-8'))
    response = httpx.get(BASE+path.name,timeout=35)
    response.raise_for_status()
    value = response.json()
    if value.get('type') != 'FeatureCollection':
        raise ValueError(f'Invalid boundary collection: {code}')
    path.write_text(response.text,encoding='utf-8')
    return value


def simplify_ring(ring,tolerance=.006):
    if len(ring)<6:
        return ring
    # Iterative Douglas-Peucker, with a stable split for closed rings. Keep small
    # islands/holes rather than replacing them with invented shapes.
    points = ring[:-1] if ring[0]==ring[-1] else ring
    if len(points)<4:
        return ring
    split = max(range(1,len(points)),key=lambda i:(points[i][0]-points[0][0])**2+(points[i][1]-points[0][1])**2)
    def line(part):
        keep={0,len(part)-1};stack=[(0,len(part)-1)]
        while stack:
            a,b=stack.pop();x,y=part[a][:2];dx,dy=part[b][0]-x,part[b][1]-y;den=dx*dx+dy*dy
            best,distance=None,tolerance*tolerance
            for i in range(a+1,b):
                px,py=part[i][:2];t=max(0,min(1,((px-x)*dx+(py-y)*dy)/den)) if den else 0
                d=(px-x-t*dx)**2+(py-y-t*dy)**2
                if d>distance:best,distance=i,d
            if best is not None:keep.add(best);stack.extend([(a,best),(best,b)])
        return [part[i] for i in sorted(keep)]
    result=line(points[:split+1])[:-1]+line(points[split:]+[points[0]])
    if len(result)<4:
        result=ring
    return [[round(float(p[0]),5),round(float(p[1]),5)] for p in result]


def geometry(value):
    coordinates=value['coordinates']
    if value['type']=='Polygon':
        coordinates=[simplify_ring(ring) for ring in coordinates]
    elif value['type']=='MultiPolygon':
        coordinates=[[simplify_ring(ring) for ring in polygon] for polygon in coordinates]
    return dict(type=value['type'],coordinates=coordinates)


def main():
    CACHE.mkdir(exist_ok=True,parents=True)
    national=get(100000)
    provinces=[f for f in national['features'] if f['properties'].get('name')]
    downloadable=[f for f in provinces if int(f['properties']['adcode']) not in CITY_PROVINCES and f['properties'].get('childrenNum',0)>0]
    with ThreadPoolExecutor(max_workers=6) as pool:
        collections=dict(zip([int(f['properties']['adcode']) for f in downloadable],pool.map(get,[int(f['properties']['adcode']) for f in downloadable])))
    output=[];unavailable=[]
    for province in provinces:
        parent=province['properties'];code=int(parent['adcode'])
        if code in CITY_PROVINCES:
            children=[province]
        elif code in collections:
            children=collections[code]['features']
        else:
            # A province outline is not a substitute for missing city boundaries.
            unavailable.append(parent['name']);continue
        for child in children:
            p=child['properties']
            if not p.get('name'):continue
            center=p.get('centroid') or p.get('center')
            output.append(dict(type='Feature',properties=dict(name=p['name'],adcode=p.get('adcode'),province=parent['name'],provinceCode=code,center=center),geometry=geometry(child['geometry'])))
    result=dict(type='FeatureCollection',features=output)
    path=ROOT/'frontend/public/geo/cities.json'
    raw=json.dumps(result,ensure_ascii=False,separators=(',',':')).encode('utf-8')
    path.write_bytes(raw)
    manifest=dict(source=BASE,generatedAt=datetime.now(UTC).isoformat(),featureCount=len(output),sha256=hashlib.sha256(raw).hexdigest(),unavailableProvinces=unavailable,simplificationDegrees=.006)
    (path.parent/'cities.manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(cities=len(output),bytes=len(raw),unavailable=unavailable),ensure_ascii=False))


if __name__=='__main__':main()
