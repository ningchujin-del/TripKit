"""按需加载公开导出，使地图服务可以独立使用相关适配器。"""
from importlib import import_module

_EXPORTS = {
    'ProjectTourismSearchTools':'tourism_research', 'TourismSearchTools':'tourism_research',
    'HotelTools':'hotel_tools', 'ProjectHotelTools':'hotel_tools',
}
__all__ = list(_EXPORTS)


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(name)
    value = getattr(import_module('.'+_EXPORTS[name], __name__), name)
    globals()[name] = value
    return value
