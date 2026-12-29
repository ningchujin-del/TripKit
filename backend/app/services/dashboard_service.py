"""Database-derived dashboard aggregates; no synthetic observations or demo seeding."""
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
import math
from zoneinfo import ZoneInfo
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only, lazyload
from app.models.access import GuideDocument, UserScope
from app.models.agent_run import AgentRun, AgentExecutionLog
from app.models.audit_log import AuditLog
from app.models.destination import Destination
from app.models.user import User
from app.rbac import as_utc, permissions, region_for
from app.services.geography import city_reference


def percent(value, total):
    return round(value / total * 100, 2) if total else None


def number(value):
    if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value) and 0 <= value <= 1e12:
        return float(value)
    return None


def cost_parts(payload):
    """Only complete, valid cost samples participate; missing is not a zero-cost trip."""
    req = payload.get("requirements")
    days = payload.get("days")
    if not isinstance(req, dict) or not isinstance(days, list) or not days:
        return None
    people = number(req.get("people"))
    if people is None or people <= 0 or not people.is_integer():
        return None
    parts = dict(tickets=0.0, hotel=0.0, food=0.0, transport=0.0)
    for day in days:
        if not isinstance(day, dict) or not isinstance(day.get("stops"), list):
            return None
        for key in ("hotel", "food", "transport"):
            value = number(day.get(key))
            if value is None:
                return None
            parts[key] += value * people
        for stop in day["stops"]:
            value = number(stop.get("cost")) if isinstance(stop, dict) else None
            if value is None:
                return None
            parts["tickets"] += value * people
    return parts


def dashboard_stats(db: Session, user: User | None, days=14, timezone="Asia/Shanghai", now=None, selected_cities=None, scope_label=None):
    now = as_utc(now or datetime.now(UTC))
    zone = ZoneInfo(timezone)
    today = now.astimezone(zone).date()
    first = today - timedelta(days=days-1)
    start = datetime.combine(first, datetime.min.time(), tzinfo=zone).astimezone(UTC)
    end = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=zone).astimezone(UTC)
    # Anonymous public snapshots contain aggregates only; operational endpoints still require RBAC.
    all_regions = (user is None or "scope.all" in permissions(user)) and selected_cities is None
    region = region_for(db, user) if user else None
    scope_value = region or "__no_region__"
    scope_cities = selected_cities if selected_cities is not None else [scope_value]

    document_query = select(GuideDocument)
    # Statistics need neither checkpoint input nor full run requirements/pending messages.
    run_query = select(AgentRun).options(load_only(AgentRun.id, AgentRun.user_id,
        AgentRun.region, AgentRun.status, AgentRun.started_at, AgentRun.finished_at)).where(
            AgentRun.started_at >= start, AgentRun.started_at < end)
    if not all_regions:
        document_query = document_query.where(GuideDocument.region.in_(scope_cities))
        run_query = run_query.where(AgentRun.region.in_(scope_cities))
    docs = list(db.scalars(document_query))
    runs = list(db.scalars(run_query))
    foreign = set(db.scalars(select(Destination.city).where(Destination.country != '中国', Destination.country.is_not(None))))
    def in_china(city):
        return city not in foreign and city_reference(city)['country'] in (None, '中国')
    # Unknown historical locations remain counted as unmapped data, never assigned
    # invented Chinese coordinates. Known overseas travel is outside this scope.
    docs = [d for d in docs if in_china(d.region)]
    runs = [r for r in runs if in_china(r.region)]

    # Cohort is lifetime-based so changing trend length cannot change regional user totals.
    if all_regions:
        user_query = select(User)
    else:
        regional_run_users = select(AgentRun.user_id).where(AgentRun.region.in_(scope_cities))
        cohort = {d.owner_id for d in docs}
        cohort.update(db.scalars(regional_run_users))
        cohort.update(db.scalars(select(UserScope.user_id).where(UserScope.region.in_(scope_cities))))
        user_query = select(User).where(User.id.in_(cohort))
    # Avatars can be large data URLs. Do not fetch them or password hashes for aggregates.
    options = [load_only(User.id, User.status, User.created_at)]
    if user is None:
        options.append(lazyload(User.roles))
    users = list(db.scalars(user_query.options(*options).where(User.status != "deleted")))
    user_ids = {u.id for u in users}
    daily = {first+timedelta(days=i): {"date": (first+timedelta(days=i)).isoformat(), "real_runs": 0, "saved_guides": 0, "new_users": 0, "active_users": 0} for i in range(days)}
    active = defaultdict(set)

    def local_date(stamp):
        return as_utc(stamp).astimezone(zone).date() if stamp else None

    def add(stamp, key, user_id=None):
        day = local_date(stamp)
        if day in daily:
            if key:
                daily[day][key] += 1
            if user_id in user_ids:
                active[day].add(user_id)

    for u in users:
        add(u.created_at, "new_users")
    for d in docs:
        add(d.created_at, "saved_guides", d.owner_id)
    for run in runs:
        add(run.started_at, "real_runs", run.user_id)
    for operator_id, stamp in db.execute(select(AuditLog.operator_id, AuditLog.created_at).where(AuditLog.operator_id.in_(user_ids), AuditLog.created_at >= start, AuditLog.created_at < end)):
        add(stamp, None, operator_id)
    for day, ids in active.items():
        daily[day]["active_users"] = len(ids)

    cities = Counter()
    for raw in [d.region for d in docs]:
        cities[city_reference(raw)["name"]] += 1
    total_guides = len(docs)
    city_rows = [{**city_reference(name), "count": count, "share_pct": percent(count, total_guides)} for name, count in sorted(cities.items(), key=lambda pair: (-pair[1], pair[0]))]
    provinces = Counter()
    mapped, domestic, international = 0, 0, 0
    for city in city_rows:
        if city["longitude"] is not None:
            mapped += city["count"]
            if city["country"] == "中国":
                domestic += city["count"]
                provinces[city["province"]] += city["count"]
            else:
                international += city["count"]

    amounts, cost_totals, cost_samples = [], Counter(), 0
    for doc in docs:
        payload = doc.payload if isinstance(doc.payload, dict) else {}
        req = payload.get("requirements")
        amount = number(req.get("budget")) if isinstance(req, dict) else None
        if amount is not None:
            amounts.append(amount)
        parts = cost_parts(payload)
        if parts is not None:
            cost_totals.update(parts)
            cost_samples += 1
    bins = [("under1500", "1,500 以下", 0, 1500), ("1500to3000", "1,500–3,000", 1500, 3000), ("3000to5000", "3,000–5,000", 3000, 5000), ("5000to10000", "5,000–10,000", 5000, 10000), ("over10000", "10,000 及以上", 10000, None)]
    distribution = []
    for key, label, lower, upper in bins:
        count = sum(value >= lower and (upper is None or value < upper) for value in amounts)
        distribution.append({"key": key, "label": label, "lower": lower, "upper": upper, "count": count, "share_pct": percent(count, len(amounts))})
    cost_sum = sum(cost_totals.values())
    breakdown = [{"key": key, "label": label, "amount": round(cost_totals[key], 2), "share_pct": percent(cost_totals[key], cost_sum)} for key, label in [("tickets", "景点门票"), ("hotel", "住宿费用"), ("food", "餐饮费用"), ("transport", "市内交通")]]

    run_counts = Counter(r.status for r in runs)
    durations = [(as_utc(r.finished_at)-as_utc(r.started_at)).total_seconds()*1000 for r in runs if r.status in ("succeeded", "failed") and r.finished_at and as_utc(r.finished_at) >= as_utc(r.started_at)]
    terminal = run_counts["succeeded"] + run_counts["failed"]
    nodes = {}
    logs = [] if user is None else db.scalars(select(AgentExecutionLog).options(load_only(
        AgentExecutionLog.id, AgentExecutionLog.node_name, AgentExecutionLog.status,
        AgentExecutionLog.duration_ms, AgentExecutionLog.created_at)).where(
            AgentExecutionLog.run_id.in_([r.id for r in runs])).order_by(AgentExecutionLog.created_at, AgentExecutionLog.id))
    for log in logs:
        node = nodes.setdefault(log.node_name, {"name": log.node_name, "total": 0, "succeeded": 0, "failed": 0, "running": 0, "pending": 0, "unknown": 0, "durations": [], "last_status": "unknown", "last_seen": None})
        state = log.status if log.status in ("succeeded", "failed", "running", "pending") else "unknown"
        node["total"] += 1
        node[state] += 1
        node["last_status"], node["last_seen"] = state, as_utc(log.created_at).isoformat()
        if log.duration_ms is not None and log.duration_ms >= 0:
            node["durations"].append(log.duration_ms)
    node_rows = []
    for node in nodes.values():
        samples = node.pop("durations")
        node["timed_samples"] = len(samples)
        node["average_duration_ms"] = round(sum(samples)/len(samples), 2) if samples else None
        node_rows.append(node)

    catalog_query = select(Destination.city).where(Destination.city.is_not(None), Destination.country == '中国')
    if not all_regions:
        catalog_query = catalog_query.where(Destination.city.in_(scope_cities))
    available_cities = len(set(db.scalars(catalog_query)))
    roles = Counter((r.code, r.name) for u in users for r in u.roles) if user is not None else Counter()
    unknown_creation = sum(d.created_at is None for d in docs)
    active_in_period = set().union(*active.values()) if active else set()
    return {
        "meta": {"generated_at": now.isoformat(), "timezone": timezone, "days": days, "from": first.isoformat(), "to": today.isoformat(), "scope": {"all_regions": all_regions, "region": region if not all_regions else None, "label": "全域数据" if all_regions else (scope_label or region or "未授权地区")}, "unknown_guide_creation_dates": unknown_creation,
                 "definitions": {"guides": "中国境内攻略：累计统计 guide_documents 的独立记录，编辑不增加数量。已识别的境外记录不计入，未知历史地点计入未定位。", "today_new": "按创建时间统计；历史缺失创建时间的记录不计入每日新增。", "activity": "当日有登录、业务操作或规划任务记录的去重账号；不包含匿名访问和被动在线。地区视图统计该地区业务/授权账号的操作活跃。", "city_heat": "累计已保存攻略的目的地记录数；城市别名合并，未知地点保留在榜单且不伪造坐标。", "budget": "累计完整攻略中的每人需求预算，按攻略等权平均；区间左闭右开，费用构成为有效行程各项预估费用乘出行人数。", "success": "周期内开始的真实任务：成功数 / (成功数 + 失败数)，不含待执行和运行中。", "duration": "真实已结束任务的 finished_at - started_at，仅统计有合法起止时间的记录。"}},
        "core": {"users_total": len(users), "guides_total": total_guides, "published_guides": sum(d.status == "published" for d in docs), "today_new_guides": daily[today]["saved_guides"], "today_new_users": daily[today]["new_users"], "success_rate_pct": percent(run_counts["succeeded"], terminal)},
        "trends": list(daily.values()),
        "users": {"active_accounts": sum(u.status == "active" for u in users), "disabled_accounts": sum(u.status == "disabled" for u in users), "active_in_period": len(active_in_period), "registered_in_period": sum(row["new_users"] for row in daily.values()), "role_distribution": [{"code": code, "name": name, "count": count} for (code, name), count in sorted(roles.items())]},
        "destinations": {"available_cities": available_cities, "cities": city_rows, "city_count": len(city_rows), "provinces": [{"name": name, "count": count} for name, count in provinces.most_common()], "mapped_guides": mapped, "unmapped_guides": total_guides-mapped, "domestic_guides": domestic, "international_guides": international},
        "budget": {"currency": "CNY", "average_per_person": round(sum(amounts)/len(amounts), 2) if amounts else None, "valid_samples": len(amounts), "missing_budget": total_guides-len(amounts), "distribution": distribution, "cost_breakdown": breakdown, "total_estimated_cost": round(cost_sum, 2), "cost_samples": cost_samples, "missing_cost": total_guides-cost_samples},
        "agents": {"total": len(runs), **{state: run_counts[state] for state in ("pending", "running", "succeeded", "failed")}, "unknown": sum(count for state, count in run_counts.items() if state not in ("pending", "running", "succeeded", "failed")), "success_rate_pct": percent(run_counts["succeeded"], terminal), "failure_rate_pct": percent(run_counts["failed"], terminal), "average_duration_ms": round(sum(durations)/len(durations), 2) if durations else None, "timed_samples": len(durations), "nodes": node_rows},
    }
