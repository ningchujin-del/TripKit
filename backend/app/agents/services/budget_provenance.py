"""记录价格证据，只有实际查询提供报价时才记录为报价。"""
from decimal import Decimal, ROUND_HALF_UP, ROUND_FLOOR
from urllib.parse import urlsplit
from app.agents.schemas.budget import BudgetEvidence, BudgetLineItem
from app.agents.services.ticket_evidence import ticket_price

LABELS = {'meituan_hotel': '美团酒店套餐', 'amap': '高德地图', 'amap_mcp': '高德地图', 'amap_metro': '高德地图',
          'rail_mcp': '12306 MCP', 'rail_12306': '12306 MCP', 'pgvector': '文旅资料库（pgvector）',
          'regional_database': '景点数据库', 'web_search': '搜索检索资料', 'douyin_mcp': '抖音内容',
          'travel_food_mcp': '附近餐厅地图资料', 'dining.nearby': '附近餐厅查询',
          'planning_estimate': '程序／智能体估算', 'unknown': '价格来源待核实'}


def evidence(provider, field, *, amount=None, row=None, tool='', record_id='', citation=None, note=''):
    row = row or {}
    url = row.get('source_url') or row.get('url')
    try:
        parsed = urlsplit(url or '')
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query:
            url = None  # 对外输出须剔除 MCP 服务地址以及认证和追踪参数。
    except ValueError:
        url = None
    return BudgetEvidence(provider=provider or 'unknown', label=LABELS.get(provider, str(provider or '来源待核实')),
        field=field, quoted_amount=amount, fetched_at=str(row.get('fetched_at') or row.get('verified_at') or
        row.get('last_updated') or '') or None, url=url, tool=tool, record_id=str(record_id or ''),
        citation_id=citation, note=note)


class BudgetLedger:
    def __init__(self, dates, people):
        self.dates, self.people, self.items, self.raw = dates, people, [], {}

    def add(self, category, day, name, amount, source, formula, refs=(), *, included=True, notice=''):
        ident = f'B{len(self.items)+1}'
        self.items.append(BudgetLineItem(id=ident, category=category, day=day+1, date=self.dates[day],
            item_name=name, amount=round(float(amount), 2) if amount is not None else None,
            source=source, included_in_total=included and amount is not None, formula=formula,
            evidence=list(refs), notice=notice))
        if included and amount is not None:
            self.raw[ident] = Decimal(str(amount))

    def finalize(self, rows):
        # 用确定性规则分配不足一分的尾差。
        # 即使人均份额是循环小数，团队、每日与明细合计也要对账。
        for category in ('hotel', 'food', 'ticket', 'transport', 'other'):
            items = [i for i in self.items if i.category == category and i.included_in_total]
            cents = {i.id: self.raw[i.id]*100 for i in items}
            floors = {k: int(v.to_integral_value(rounding=ROUND_FLOOR)) for k,v in cents.items()}
            target = int(sum(cents.values(), Decimal(0)).to_integral_value(rounding=ROUND_HALF_UP))
            order = sorted(items, key=lambda i: cents[i.id]-floors[i.id], reverse=True)
            for item in order[:target-sum(floors.values())]:
                floors[item.id] += 1
            for item in items:
                new_amount = floors[item.id]/100
                if new_amount != item.amount:
                    item.notice = (item.notice+'；' if item.notice else '')+'含按分分摊的尾差调整'
                item.amount = new_amount
            for day,row in enumerate(rows):
                row[category] = round(sum(i.amount for i in items if i.day == day+1), 2)

    def ids(self, category, day=None):
        return [i.id for i in self.items if i.category == category and (day is None or i.day == day+1)]


def scenic_evidence(attraction, knowledge):
    provider = attraction.get('catalog_source') or 'unknown'
    ids = attraction.get('citation_ids') or []
    amount, status = ticket_price(attraction)
    refs = []
    for citation in ids:
        record = next((r for r in knowledge if r.get('citation') == citation), {})
        facts = record.get('facts') or {}
        price = facts.get('ticket_price')
        if status != 'verified_reference' or price != amount:
            continue
        refs.append(evidence(record.get('provider') or provider, 'facts.ticket_price', amount=price,
            row=record, record_id=record.get('source_id') or attraction.get('attraction_id') or attraction.get('id'),
            citation=citation, note=record.get('filename') or record.get('title') or '本次景点检索快照'))
    if not refs:
        refs.append(evidence(provider, 'candidate_attractions.ticket_cny',
            amount=amount if status == 'verified_reference' else None,
            row=attraction, record_id=attraction.get('attraction_id') or attraction.get('id'),
            note='上游景点记录未提供可定位的引用编号'))
    return refs


def rail_references(ledger, rail, people):
    """未选中的车次和席别仍作为参考证据保留，费用只汇总已选项。"""
    options = rail.get('options') or []
    count = 0
    for index, train in enumerate(options[:12]):
        for seat_index, price in enumerate(train.get('prices') or []):
            amount = price.get('price_cny')
            if not isinstance(amount, (float,int)) or isinstance(amount,bool) or amount <= 0:
                continue
            ref = evidence('rail_12306', f'transport.rail_plan.options[{index}].prices[{seat_index}].price_cny',
                amount=amount, row=rail, tool=train.get('source_tool') or '',
                record_id=f"{train.get('train_code')}:{train.get('date')}:{price.get('seat_name')}",
                note='余票状态：'+str(price.get('availability') or '未知'))
            ledger.add('transport', 0, f"{train.get('train_code')} {price.get('seat_name')} · 城际车票参考",
                amount*people, 'verified_reference', f'{amount:g} 元/人 × {people} 人', [ref], included=False,
                notice='车次和席别尚未选定，未计入预算；仅为查询快照，未购票。')
            count += 1
            if count >= 24:
                return
    if not count:
        ledger.add('transport', 0, '城际车票（报价待确认）', None, 'unknown', '未取得可核对的车次席别价格',
            included=False, notice='往返城际费用未计入总额；不能用市内交通估算代替车票价格。')
