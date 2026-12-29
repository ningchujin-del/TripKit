"""Reference city centroids only. Popularity always comes from persisted travel records."""
# name, longitude, latitude, province/region, country, English aliases
_CITIES = [
    ("北京",116.4074,39.9042,"北京市","中国","beijing"),
    ("上海",121.4737,31.2304,"上海市","中国","shanghai"),
    ("杭州",120.1551,30.2741,"浙江省","中国","hangzhou"),
    ("成都",104.0665,30.5723,"四川省","中国","chengdu"),
    ("重庆",106.5516,29.5630,"重庆市","中国","chongqing"),
    ("广州",113.2644,23.1291,"广东省","中国","guangzhou"),
    ("深圳",114.0579,22.5431,"广东省","中国","shenzhen"),
    ("西安",108.9398,34.3416,"陕西省","中国","xian|xi'an"),
    ("南京",118.7969,32.0603,"江苏省","中国","nanjing"),
    ("苏州",120.5853,31.2989,"江苏省","中国","suzhou"),
    ("武汉",114.3054,30.5931,"湖北省","中国","wuhan"),
    ("长沙",112.9388,28.2282,"湖南省","中国","changsha"),
    ("厦门",118.0894,24.4798,"福建省","中国","xiamen"),
    ("福州",119.2965,26.0745,"福建省","中国","fuzhou"),
    ("三亚",109.5119,18.2528,"海南省","中国","sanya"),
    ("海口",110.1983,20.0440,"海南省","中国","haikou"),
    ("昆明",102.8329,24.8801,"云南省","中国","kunming"),
    ("大理",100.2676,25.6065,"云南省","中国","dali"),
    ("丽江",100.2278,26.8550,"云南省","中国","lijiang"),
    ("桂林",110.2902,25.2736,"广西壮族自治区","中国","guilin"),
    ("南宁",108.3669,22.8170,"广西壮族自治区","中国","nanning"),
    ("贵阳",106.6302,26.6470,"贵州省","中国","guiyang"),
    ("天津",117.2000,39.1333,"天津市","中国","tianjin"),
    ("青岛",120.3826,36.0671,"山东省","中国","qingdao"),
    ("济南",117.1201,36.6512,"山东省","中国","jinan"),
    ("郑州",113.6254,34.7466,"河南省","中国","zhengzhou"),
    ("洛阳",112.4540,34.6197,"河南省","中国","luoyang"),
    ("太原",112.5492,37.8570,"山西省","中国","taiyuan"),
    ("石家庄",114.5149,38.0428,"河北省","中国","shijiazhuang"),
    ("哈尔滨",126.5349,45.8038,"黑龙江省","中国","harbin"),
    ("沈阳",123.4315,41.8057,"辽宁省","中国","shenyang"),
    ("大连",121.6147,38.9140,"辽宁省","中国","dalian"),
    ("长春",125.3235,43.8171,"吉林省","中国","changchun"),
    ("合肥",117.2272,31.8206,"安徽省","中国","hefei"),
    ("黄山",118.3375,29.7147,"安徽省","中国","huangshan"),
    ("南昌",115.8582,28.6829,"江西省","中国","nanchang"),
    ("宁波",121.5440,29.8683,"浙江省","中国","ningbo"),
    ("拉萨",91.1409,29.6456,"西藏自治区","中国","lhasa"),
    ("乌鲁木齐",87.6168,43.8256,"新疆维吾尔自治区","中国","urumqi"),
    ("兰州",103.8343,36.0611,"甘肃省","中国","lanzhou"),
    ("西宁",101.7782,36.6171,"青海省","中国","xining"),
    ("银川",106.2309,38.4872,"宁夏回族自治区","中国","yinchuan"),
    ("呼和浩特",111.7492,40.8426,"内蒙古自治区","中国","hohhot"),
    ("香港",114.1694,22.3193,"香港特别行政区","中国","hong kong"),
    ("澳门",113.5439,22.1987,"澳门特别行政区","中国","macau"),
    ("台北",121.5654,25.0330,"台湾省","中国","taipei"),
    ("伦敦",-0.1276,51.5072,"欧洲","英国","london"),
    ("罗马",12.4964,41.9028,"欧洲","意大利","rome|roma"),
    ("巴黎",2.3522,48.8566,"欧洲","法国","paris"),
    ("东京",139.6917,35.6895,"亚洲","日本","tokyo"),
    ("大阪",135.5023,34.6937,"亚洲","日本","osaka"),
    ("首尔",126.9780,37.5665,"亚洲","韩国","seoul"),
    ("曼谷",100.5018,13.7563,"亚洲","泰国","bangkok"),
    ("新加坡",103.8198,1.3521,"亚洲","新加坡","singapore"),
    ("纽约",-74.0060,40.7128,"北美洲","美国","new york"),
    ("悉尼",151.2093,-33.8688,"大洋洲","澳大利亚","sydney"),
    ("波尔图",-8.6291,41.1579,"欧洲","葡萄牙","porto"),
    ("魁北克",-71.2080,46.8139,"北美洲","加拿大","quebec"),
    ("会安",108.3380,15.8801,"亚洲","越南","hoi an"),
]
CATALOG = {}
for name, lon, lat, province, country, aliases in _CITIES:
    value = {"name": name, "longitude": lon, "latitude": lat, "province": province, "country": country}
    for alias in [name, name + "市", *aliases.split("|")]:
        CATALOG[alias.casefold()] = value


def city_reference(value):
    text = (value or "").strip()
    return CATALOG.get(text.casefold(), {"name": text or "未填写目的地", "longitude": None, "latitude": None, "province": None, "country": None})


def domestic_city(value, db=None):
    """Canonical supported Chinese city, shared by API validation and catalogues."""
    ref = city_reference(value)
    if ref['country']:
        return ref['name'] if ref['country'] == '中国' else None
    if db is not None:
        from sqlalchemy import select
        from app.models.region import CityRegion
        from app.models.destination import Destination
        name = (value or '').strip().removesuffix('市')
        region = db.scalar(select(CityRegion).where(CityRegion.city.in_([name, name + '市'])))
        if region:
            return region.city
        row = db.scalar(select(Destination).where(Destination.country == '中国', Destination.city.in_([name, name + '市'])))
        return row.city if row else None
    return None


def domestic_regions(db):
    from sqlalchemy import select
    from app.models.destination import Destination
    from app.models.region import CityRegion
    return ({v['name'] for v in CATALOG.values() if v['country'] == '中国'}
            | set(db.scalars(select(CityRegion.city)))
            | set(db.scalars(select(Destination.city).where(Destination.country == '中国'))))
