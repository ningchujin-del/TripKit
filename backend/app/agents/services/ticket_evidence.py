"""在规划、记账和渲染环节按同一规则解释门票金额。"""
from math import isfinite


def ticket_price(row):
    """返回金额与核验状态。缺少来源标记时，保留门票是否免费的未知状态。"""
    amount = row.get('ticket_cny', row.get('ticket_price', row.get('cost')))
    if (not isinstance(amount, (int, float)) or isinstance(amount, bool)
            or not isfinite(amount) or amount < 0):
        return None, 'unknown'
    status = row.get('ticket_price_status', row.get('costStatus'))
    if status in ('estimate', 'planning_estimate'):
        return amount, 'estimate'
    if status == 'unknown' or row.get('ticket_price_known', row.get('costKnown')) is False:
        return None, 'unknown'
    source = row.get('catalog_source') or row.get('costSource') or row.get('citation_ids')
    if source and source != 'unknown' and (
            status == 'verified_reference' or row.get('ticket_price_known', row.get('costKnown')) is True):
        return amount, 'verified_reference'
    return None, 'unknown'


def ticket_label(amount, status):
    if amount is None or status == 'unknown':
        return '待核实'
    if status == 'estimate':
        return f'估算 ¥{amount:g}'
    return '免费（资料参考）' if amount == 0 else f'参考 ¥{amount:g}'
