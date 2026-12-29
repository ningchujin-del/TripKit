"""选点、修复和最终审核共用基于证据的排除条件。"""
import re


_NEGATIVE = re.compile(r'不想|不愿|不打算|不准备|不要|不能|不去|禁止|避免|别去|不考虑|不安排')
_TOPICS = {
    'seaside': re.compile(r'海边|海滨|滨海|海滩|沙滩|海岸|海水浴场'),
    'climbing': re.compile(r'爬山|登山|登顶|山地徒步'),
}
_EVIDENCE = {
    'seaside': _TOPICS['seaside'],
    'climbing': re.compile(r'爬山|登山|登顶|山地徒步|山岳|山峰'),
}


def exclusion_requirements(text):
    categories = set()
    unresolved = False
    for clause in re.split(r'[，,。；;！!？?\n]|但是|不过|而是|但', text or ''):
        negative = _NEGATIVE.search(clause)
        if negative is None:
            unresolved |= bool(re.search(r'必须|务必|只去|仅去|一定要', clause))
            continue
        if re.search(r'不是|并非|没说', clause[:negative.start()]):
            unresolved = True
            continue
        topics = {key for key, pattern in _TOPICS.items() if pattern.search(clause[negative.end():])}
        soft = bool(re.search(r'尽量|最好|如果|可以考虑', clause))
        if topics and not soft:
            categories.update(topics)
        else:
            unresolved = True
        unresolved |= bool(re.search(r'必须|务必|只去|仅去|一定要', clause))
    return categories, unresolved


def excluded_attraction(row, text):
    categories, _ = exclusion_requirements(text)
    labels = ' '.join(str(row.get(key) or '') for key in ('name', 'attraction_name', 'category'))
    description = str(row.get('description') or '')
    for key in categories:
        if _EVIDENCE[key].search(labels):
            return True
        for match in _EVIDENCE[key].finditer(description):
            if not re.search(r'(无需|不用|不必|不需要|不是|并非|远离).{0,3}$',
                             description[max(0, match.start()-10):match.start()]):
                return True
    return False


def exclusion_uncertain(row, text):
    categories, _ = exclusion_requirements(text)
    if not categories or excluded_attraction(row, text):
        return False
    description = str(row.get('description') or '').strip()
    category = str(row.get('category') or '').strip()
    missing_description = not description or description in ('未知', '暂无景点简介', '景点简介暂无已验证资料。')
    return missing_description and category in ('', '景点', '旅游景点', '风景名胜', '公园')


def requires_semantic_review(text):
    return exclusion_requirements(text)[1]


def user_exclusion_text(state):
    """按同一规则为选点、修复和审核提取用户约束。"""
    requirements = state.get('requirements') or {}
    change = state.get('itinerary_change') or {}
    values = [requirements.get('notes', ''), state.get('user_input', ''), change.get('instruction', '')]
    values.extend(requirements.get('special_requirements') or [])
    return '。'.join(str(value) for value in values if value)
