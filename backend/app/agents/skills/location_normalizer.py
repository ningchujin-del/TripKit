"""把景点位置规范化为坐标、地标和纯城市名候选。"""
import re


def strip_district_prefix(address: str) -> str:
    """去掉行政区前缀，例如“深圳市南山区滨海大道”变为“滨海大道”。"""
    cleaned = (address or '').strip()
    cleaned = re.sub(r'^[^市区县]+?(?:市|自治州|地区|盟)[^市区县]+?(?:市辖区|区|县|旗)', '', cleaned)
    cleaned = re.sub(r'^[^市]+?市', '', cleaned).strip()
    return re.sub(r'^[^区县旗]+?(?:区|县|旗)', '', cleaned).strip()


class LocationNormalizer:
    def __init__(self, city: str):
        self.city = city.strip().removesuffix('市')
        if not self.city:
            raise ValueError('位置规范化需要明确的目的地城市')

    def candidates(self, *, longitude=None, latitude=None,
                   address: str = '', area: str = '', name: str = '') -> list[str]:
        results = []
        try:
            lon, lat = float(longitude), float(latitude)
            if not isinstance(longitude, bool) and not isinstance(latitude, bool) and -180 <= lon <= 180 and -90 <= lat <= 90:
                results.append(f'{lon:.4f},{lat:.4f}')
        except (TypeError, ValueError, OverflowError):
            pass
        landmark = strip_district_prefix(address) or (name or '').strip() or strip_district_prefix(area)
        if (landmark and landmark not in (self.city, self.city+'市')
                and not re.fullmatch(r'.+(?:市辖区|区|县|旗)', landmark)):
            results.append(f'{self.city} {landmark}')
        results.append(self.city)
        return list(dict.fromkeys(results))
