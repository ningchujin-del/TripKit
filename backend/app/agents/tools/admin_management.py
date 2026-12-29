"""仅提供允许使用的后台工具，写操作复用现有业务接口。"""
from dataclasses import dataclass
import re
from uuid import UUID, uuid5

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from app.agents.schemas.admin_operations import (
    AttractionArgs, CollectArgs, CollectionStatusArgs, EmptyArgs, LocalDraftArgs,
    SearchArgs, ScenicSearchArgs, DeleteAttractionsArgs, UpdateAttractionArgs,
)
from app.models.access import GuideDocument, LocalContent
from app.models.attraction import Attraction
from app.models.destination import Destination
from app.models.knowledge import KnowledgeImage, KnowledgeSource
from app.models.region import CityRegion
from app.models.role import Role
from app.models.user import User
from app.rbac import check_region, permissions, region_for
from app.services.attraction_identity import name_identity, normalize
from app.services.destination_catalog import require_regional_operator


@dataclass(frozen=True)
class ToolSpec:
    label: str
    permission: str
    schema: type
    description: str
    writes: bool = False
    local_only: bool = False


TOOLS = {
    'search_attractions': ToolSpec('查询景点', 'attraction.manage', ScenicSearchArgs, '按名称或地址检索景点；image_status=missing/present 筛选缺图/有图；空 keyword 查看列表。'),
    'get_attraction': ToolSpec('查看景点详情', 'attraction.manage', AttractionArgs, '按景点编号或精确名称读取资料。'),
    'collect_attractions': ToolSpec('采集并新增景点', 'attraction.manage', CollectArgs, '提交真实来源采集任务；后台去重、导入景点并向量化。', True, True),
    'update_attraction': ToolSpec('修改景点', 'attraction.manage', UpdateAttractionArgs, '修改明确选定景点的用户给定字段，不新增记录。', True, True),
    'delete_attractions': ToolSpec('删除景点', 'attraction.manage', DeleteAttractionsArgs, '按明确名称/编号删除，或 missing_images=true 删除指定城市所有缺图景点；同时清理关联向量。地方管理员默认本市，系统管理员按条件删除须明确城市。不支持其他批量条件。', True),
    'locate_attraction': ToolSpec('更新地图位置', 'attraction.manage', AttractionArgs, '为已有景点查询真实同城位置并保存；多结果时需要确认。', True, True),
    'reindex_attraction': ToolSpec('重新向量入库', 'attraction.manage', AttractionArgs, '为已有景点重新排队文字及图片向量索引。', True, True),
    'get_index_status': ToolSpec('查询入库状态', 'attraction.manage', AttractionArgs, '查询指定景点或本市景点的向量索引状态。'),
    'get_collection_status': ToolSpec('查询采集进度', 'attraction.manage', CollectionStatusArgs, '查看本人最新或指定采集任务的实际进度。', False, True),
    'search_local_contents': ToolSpec('查询推荐与公告', 'local_content.manage', SearchArgs, '读取当前授权范围的推荐、公告和路线文案。'),
    'create_local_draft': ToolSpec('保存文案草稿', 'local_content.manage', LocalDraftArgs, '按指令保存未发布文案；不执行发布。', True),
    'get_statistics': ToolSpec('查询运营概况', 'stats.read', EmptyArgs, '读取景点、向量入库和攻略状态数量。'),
    'list_cities': ToolSpec('查询城市目录', 'region.manage', SearchArgs, '查询已配置城市及城市编号。'),
    'list_users': ToolSpec('查询管理账号', 'user.manage', SearchArgs, '读取账号编号、名称、角色和状态；不返回凭据。'),
    'list_roles': ToolSpec('查询角色', 'role.manage', SearchArgs, '读取当前可管理角色和权限代码。'),
}


def available_tools(user):
    codes = permissions(user)
    local = 'tourism_admin' in user.role_codes and 'scope.all' not in codes
    can_delete = local or ('super_admin' in user.role_codes and {'scope.all','deletion.approve'} <= codes)
    return {name:spec for name,spec in TOOLS.items() if spec.permission in codes and (not spec.local_only or local)
            and (name != 'delete_attractions' or can_delete)}


def tool_catalog(user):
    return [dict(name=name, label=spec.label, description=spec.description, writes=spec.writes,
                 input_schema=spec.schema.model_json_schema()) for name,spec in available_tools(user).items()]


class ToolClarification(Exception):
    def __init__(self, message, items=None):
        super().__init__(message)
        self.items = items or []


def result(summary, items=None, **extra):
    return dict(summary=summary, items=items or [], **extra)


def attraction_has_image():
    # 待生成向量的记录仍可能关联真实图片。
    # 图片可用性与视觉语言索引状态分别判断。
    cover = func.trim(func.replace(func.replace(func.replace(func.coalesce(Attraction.cover_image,''),'\t',''),'\n',''),'\r',''))
    indexed_image = select(KnowledgeImage.id).join(KnowledgeSource).where(
        or_(KnowledgeSource.attraction_id == Attraction.id,
            (KnowledgeSource.kind=='tourist_photo')&(KnowledgeSource.facts['attraction_id'].as_integer()==Attraction.id)), KnowledgeSource.active.is_(True),
        func.length(KnowledgeImage.data) > 0).exists()
    return or_(cover != '', indexed_image)


def scenic_item(row, city, has_image=None):
    return dict(id=row.id, name=row.name, city=city, address=row.address or '',
                ticket_price=float(row.ticket_price) if row.ticket_price is not None else None,
                opening_hours=row.opening_hours or '', has_image=bool((row.cover_image or '').strip()) if has_image is None else bool(has_image),
                has_location=row.longitude is not None and row.latitude is not None)


class AdminManagementTools:
    def __init__(self, factory, user_id, config, request_id, instruction):
        self.factory, self.user_id, self.config = factory, user_id, config
        self.request_id, self.instruction = str(request_id), instruction

    def actor(self, db, action):
        user = db.get(User, self.user_id)
        if not user or user.status != 'active' or action not in available_tools(user):
            raise HTTPException(403, '当前账号没有执行此管理操作的权限')
        if ('scope.all' not in permissions(user) and not region_for(db,user)
                and TOOLS[action].permission in {'attraction.manage','local_content.manage','stats.read','user.manage'}):
            raise HTTPException(403, '当前账号尚未分配管理地区')
        spec = TOOLS[action]
        if spec.local_only:
            require_regional_operator(db, user, region_for(db, user))
        return user

    @staticmethod
    def city(db, user, requested=''):
        from app.services.geography import domestic_city
        city = domestic_city(requested, db) if requested else region_for(db, user)
        if requested and not city:
            raise ToolClarification('请提供城市目录中已配置的城市名称。')
        if city:
            check_region(db, user, city)
        return city

    def scenic_query(self, db, user):
        query = select(Attraction, Destination).join(Destination)
        if 'scope.all' not in permissions(user):
            query = query.where(Destination.city == (region_for(db, user) or '__none__'))
        return query

    def resolve(self, db, user, args):
        query = self.scenic_query(db, user)
        if args.attraction_id:
            pair = db.execute(query.where(Attraction.id == args.attraction_id)).first()
            if not pair:
                raise HTTPException(404, '未找到该景点，或该景点不在你的管理范围')
            return pair
        if not args.target_name:
            raise ToolClarification('请说明要操作的景点名称或编号。')
        pairs = [(a,d) for a,d in db.execute(query) if name_identity(d.city,a.name) == name_identity(d.city,args.target_name)]
        if len(pairs) != 1:
            raise ToolClarification('没有找到唯一匹配的景点，请提供准确名称或编号。',
                                    [scenic_item(a,d.city) for a,d in pairs[:10]])
        return pairs[0]

    def require_write_intent(self, action):
        patterns = {
            'collect_attractions': r'新增|添加|导入|采集|收集|录入',
            'update_attraction': r'修改|更新|改为|改成|改到|设为|设置|补充|更正|完善|调整|改一下|改下|改一改',
            'locate_attraction': r'(?:更新|补充|补全|保存|写入|更正|完善).*(?:坐标|经纬度|位置|地址)|重新定位|定位并保存',
            'reindex_attraction': r'(?:重新|重建|重试|更新|同步|执行|开始).*(?:向量|入库|索引)|(?:进行|做)向量化',
            'create_local_draft': r'保存|新增|添加|草稿|写|撰|生成|创建',
            'delete_attractions': r'删除|删掉|删去|删了|移除|清理',
        }
        if (not re.search(patterns[action], self.instruction) or
                re.search(r'(?:不要|不许|禁止|无需|不必|暂不|先别|别|不能|不准).{0,12}(?:'+patterns[action]+')', self.instruction) or
                re.search(r'(?:如何|怎么|怎样).{0,12}(?:'+patterns[action]+')', self.instruction)):
            raise ToolClarification('本轮指令未明确要求执行这项写入操作，请说明要新增或修改什么。')

    def require_target_intent(self, row, city):
        # 写入目标以用户指定的记录为准，不受检索文本或模型返回的编号影响。
        name = name_identity(city, row.name)[1]
        numbered = re.search(r'(?:编号|id|#)\s*'+str(row.id)+r'(?!\d)', self.instruction, re.I)
        if name not in normalize(self.instruction) and not numbered:
            raise ToolClarification('请在本轮指令中明确要操作的景点名称或编号。')

    def validate_changes(self, changes):
        allowed = {'name','address','description','opening_hours','contact_phone','ticket_price','category','level'}
        if set(changes) - allowed:
            raise ToolClarification('此工具只能修改景点资料字段，坐标请使用真实地图定位。')
        instruction = normalize(self.instruction)
        for field,value in changes.items():
            if value is None or value == '':
                if not re.search(r'清空|取消|删除|未知|待核实', self.instruction):
                    raise ToolClarification('清空字段前请明确说明要清空哪项资料。')
            elif field == 'ticket_price':
                if isinstance(value, bool):
                    raise ToolClarification('请给出明确的门票金额。')
                amount = f'{float(value):g}'
                if not re.search(r'(?<![\d.])'+re.escape(amount)+r'(?:\.0+)?(?![\d.])', self.instruction) and not (float(value) == 0 and '免费' in self.instruction):
                    raise ToolClarification('门票金额必须由本轮指令明确给出，不能由模型估计后直接写入。')
            elif normalize(str(value)) not in instruction:
                raise ToolClarification('写入景点事实时请提供明确的新值；不会用模型训练知识补写资料。')

    @staticmethod
    def payload(row):
        from app.schemas.access import AttractionInput
        # 旧记录的可选文本可能为 NULL，表单使用空字符串。
        # 只归一化文本字段，价格和坐标缺失时保留未知。
        data = {field:getattr(row,field) for field in AttractionInput.model_fields}
        for field in ('address','description','opening_hours','contact_phone','cover_image','level'):
            if data[field] is None:
                data[field] = ''
        return data

    async def execute(self, action, arguments):
        if action not in TOOLS:
            raise HTTPException(403, '不支持此管理工具')
        args = TOOLS[action].schema.model_validate(arguments)
        if TOOLS[action].writes:
            self.require_write_intent(action)
        if action == 'locate_attraction':
            return await self.locate(args)
        if action == 'delete_attractions':
            return self.delete_attractions(args)
        with self.factory() as db:
            user = self.actor(db, action)
            if action == 'search_attractions':
                query = self.scenic_query(db,user)
                if city := self.city(db,user,args.city):
                    query = query.where(Destination.city == city)
                if args.keyword:
                    query = query.where(Attraction.name.contains(args.keyword,autoescape=True) | Attraction.address.contains(args.keyword,autoescape=True))
                if args.image_status != 'any':
                    query = query.where(attraction_has_image() if args.image_status == 'present' else ~attraction_has_image())
                rows = db.execute(query.add_columns(attraction_has_image()).order_by(Attraction.id.desc()).limit(args.limit)).all()
                return result(f'找到 {len(rows)} 个景点（本次最多显示 {args.limit} 个）。', [scenic_item(a,d.city,has_image) for a,d,has_image in rows])
            if action == 'get_attraction':
                row,dest = self.resolve(db,user,args)
                has_image = db.scalar(select(attraction_has_image()).where(Attraction.id == row.id))
                return result('已读取数据库中的景点资料。', [{**scenic_item(row,dest.city,has_image),
                    'description':row.description or '', 'contact_phone':row.contact_phone or '',
                    'longitude':row.longitude, 'latitude':row.latitude}])
            if action == 'update_attraction':
                from app.api.v1.access_resources import update_attraction
                from app.schemas.access import AttractionInput
                self.validate_changes(args.changes)
                row,dest = self.resolve(db,user,args)
                self.require_target_intent(row,dest.city)
                before = {key:getattr(row,key) for key in args.changes}
                data = AttractionInput.model_validate({**self.payload(row), **args.changes})
                saved = update_attraction(row.id,data,user,db)
                return result(f'已修改「{saved["name"]}」，景点资料将同步向量化。',
                    [dict(id=saved['id'],name=saved['name'],city=dest.city,changes=args.changes,before=before)], changed='attractions')
            if action == 'collect_attractions':
                from app.api.v1.scenic_collection import start
                from app.agents.schemas.scenic_collection import CollectionRequest
                # 以用户原始指令作为采集任务，保留要求的数量和主题。
                if len(self.instruction) > 2000:
                    raise ToolClarification('采集需求请控制在2000字以内。')
                key = uuid5(UUID(self.request_id),'collect_attractions')
                job = start(CollectionRequest(instruction=self.instruction,max_attractions=args.max_attractions,request_id=key),user,db)
                return result('已提交景点采集任务。后台将核验出处、去重并导入；当前尚未确认采集和向量入库完成。',
                              collection_id=job['id'],collection=job,changed='attractions')
            if action == 'get_collection_status':
                from app.api.v1.scenic_collection import owned, latest
                from app.services.scenic_collection import collection_json
                job = collection_json(db,owned(db,user,args.collection_id)) if args.collection_id else latest(user,db)
                if not job:
                    return result('本账号在当前城市还没有景点采集任务。')
                return result(job['report'].get('message') or job['error'] or '已读取采集状态。',collection_id=job['id'],collection=job)
            if action in {'get_index_status','reindex_attraction'}:
                from app.services.knowledge_service import invalidate, queue_attraction
                if args.attraction_id or args.target_name or action == 'reindex_attraction':
                    row,dest = self.resolve(db,user,args)
                    if action == 'reindex_attraction':
                        self.require_target_intent(row,dest.city)
                    source = db.scalar(select(KnowledgeSource).where(KnowledgeSource.attraction_id == row.id))
                    if action == 'reindex_attraction':
                        if not source:
                            source = queue_attraction(db,row,dest)
                        else:
                            invalidate(db,source)
                        db.flush()
                        from app.rbac import audit
                        audit(db,user,'knowledge_reindex',f'knowledge:{source.id}')
                        db.commit()
                    items = [dict(id=row.id,name=row.name,status=source.status if source else 'unindexed',error=source.error if source else '',chunk_count=source.chunk_count if source else 0)]
                else:
                    query = select(KnowledgeSource).where(KnowledgeSource.kind == 'attraction')
                    if 'scope.all' not in permissions(user):
                        query = query.where(KnowledgeSource.region == region_for(db,user))
                    items = [dict(id=s.attraction_id,name=s.title,city=s.region,status=s.status,error=s.error,chunk_count=s.chunk_count) for s in db.scalars(query.order_by(KnowledgeSource.id.desc()).limit(20))]
                return result('已加入重新索引队列，完成情况请查询入库状态。' if action == 'reindex_attraction' else '已读取景点向量入库状态。',items,
                              **({'changed':'attractions'} if action == 'reindex_attraction' else {}))
            if action == 'search_local_contents':
                query = select(LocalContent)
                if city := self.city(db,user,args.city):
                    query = query.where(LocalContent.region == city)
                if args.keyword:
                    query = query.where(LocalContent.title.contains(args.keyword,autoescape=True))
                items = [dict(id=r.id,name=r.title,city=r.region,kind=r.kind,status='published' if r.published else 'draft',body=r.body[:1500]) for r in db.scalars(query.order_by(LocalContent.id.desc()).limit(args.limit))]
                return result(f'找到 {len(items)} 条推荐或公告。',items)
            if action == 'create_local_draft':
                from app.api.v1.access_resources import create_content
                from app.schemas.access import LocalContentInput
                city = self.city(db,user,args.city)
                if not city:
                    raise ToolClarification('保存文案草稿需要明确城市。')
                # 公告正文由管理员提供。
                if normalize(args.body) not in normalize(self.instruction):
                    raise ToolClarification('请给出要保存的正文。')
                saved = create_content(LocalContentInput(region=city,title=args.title,body=args.body,kind=args.kind,published=False),user,db)
                return result('已保存未发布文案草稿。', [dict(id=saved['id'],name=args.title,city=city,status='draft')],changed='local-contents')
            if action == 'get_statistics':
                query = self.scenic_query(db,user).subquery()
                count = db.scalar(select(func.count()).select_from(query))
                sources = select(KnowledgeSource.status,func.count()).where(KnowledgeSource.kind == 'attraction')
                guides = select(GuideDocument.status,func.count())
                if 'scope.all' not in permissions(user):
                    city = region_for(db,user)
                    sources = sources.where(KnowledgeSource.region == city)
                    guides = guides.where(GuideDocument.region == city)
                indexed = dict(db.execute(sources.group_by(KnowledgeSource.status)).all())
                docs = dict(db.execute(guides.group_by(GuideDocument.status)).all())
                return result('以下为当前授权范围的数据库统计。', [dict(name='景点总数',value=count),dict(name='向量入库完成',value=indexed.get('ready',0)),
                    dict(name='向量待处理',value=indexed.get('pending',0)+indexed.get('processing',0)),dict(name='向量失败',value=indexed.get('failed',0)),
                    dict(name='待审核攻略',value=docs.get('pending',0)),dict(name='已发布攻略',value=docs.get('published',0))])
            if action == 'list_cities':
                query = select(CityRegion)
                if args.keyword:
                    query = query.where(CityRegion.city.contains(args.keyword,autoescape=True))
                return result('已读取城市目录。',[dict(id=r.id,name=r.city,province=r.province,plate_prefix=r.plate_prefix or '') for r in db.scalars(query.order_by(CityRegion.city).limit(args.limit))])
            if action == 'list_users':
                query = select(User)
                if 'scope.all' not in permissions(user):
                    from app.models.access import UserScope
                    query = query.join(UserScope).where(UserScope.region == (region_for(db,user) or '__none__'))
                if args.keyword:
                    query = query.where(User.username.contains(args.keyword,autoescape=True))
                return result('已读取管理账号列表，不包含密码和会话凭据。',[dict(id=u.id,name=u.username,status=u.status,roles=[r.name for r in u.roles]) for u in db.scalars(query.order_by(User.id.desc()).limit(args.limit))])
            if action == 'list_roles':
                rows = [r for r in db.scalars(select(Role).order_by(Role.id)) if {p.code for p in r.permissions} <= permissions(user)]
                rows = [r for r in rows if not args.keyword or args.keyword in r.name or args.keyword in r.code][:args.limit]
                return result('已读取当前账号可管理的角色。',[dict(id=r.id,name=r.name,code=r.code,permissions=[p.code for p in r.permissions]) for r in rows])
        raise HTTPException(403, '不支持此管理工具')

    def delete_attractions(self, args):
        from app.models.region import CityRegion
        from app.services.deletion_service import request_delete
        # 即使计划选中了写工具，只读或明确禁止写入的请求仍禁止破坏性操作。
        # 目标从用户指令确定。
        command = normalize(self.instruction)
        verbs = r'删除|删掉|删去|删了|移除|清理'
        direct = re.match(r'^(?:(?:请|麻烦|帮我|帮忙|可以|能否|能不能|你能|我要|我想要|我想))*(' + verbs + ')',command)
        trailing = re.search(r'(?:' + verbs + r')(?:掉|了|吧|好吗|可以吗)?$',command)
        if not (direct or trailing):
            raise ToolClarification('请明确下达删除指令；查询、查看或讨论删除方法不会执行删除。')
        if re.search(r'(?:不要|不许|禁止|无需|不必|暂不|先别|别).{0,10}(?:删|移除|清理)|(?:如何|怎么|怎样).{0,10}(?:删|移除|清理)', self.instruction):
            raise ToolClarification('本轮没有明确授权删除，请说明需要删除的景点或条件。')
        missing_requested = bool(re.search(r'(?:没有|没|无|缺少|缺失|未设置|未上传|未添加|不带|不含|不包含)(?:任何)?(?:图片|照片|封面|配图)|未配图|缺图',self.instruction))
        if missing_requested != args.missing_images:
            raise ToolClarification('删除条件与指令不一致，请明确景点名称、编号或“没有图片”的条件。')
        if not (args.attraction_id or args.target_name or args.missing_images):
            raise ToolClarification('请指定景点名称、编号，或说明要删除本市没有图片的景点。')
        with self.factory() as db:
            # 与地区归属调整串行执行，并复用城市写锁，防止选定待删除记录后又被加上图片。
            db.scalar(select(User).where(User.id == self.user_id).with_for_update())
            user = self.actor(db,'delete_attractions')
            city = self.city(db,user,args.city)
            if args.city and normalize(args.city).removesuffix('市') not in normalize(self.instruction):
                raise ToolClarification('删除范围必须由本轮指令明确给出城市。')
            if not city and not (args.attraction_id or args.target_name):
                raise ToolClarification('按条件删除时请明确城市，不能跨城市批量删除。')
            if args.missing_images and not (args.attraction_id or args.target_name):
                if 'scope.all' in permissions(user) and not args.city:
                    raise ToolClarification('系统管理员按条件删除时请在指令中明确城市。')
                # 拒绝无法执行的额外筛选条件，防止扩大复合请求的范围，例如同时要求无图和免门票。
                remainder = normalize(self.instruction)
                tokens = [normalize(city)+'市',normalize(city),normalize(city).removesuffix('市'),
                    '请帮我','麻烦','帮我','帮忙','请问','请','可以','能否','能不能','你能','我要','我想要','我想',
                    '本市','我市','当前城市','我管理的城市','管辖城市',
                    '删除','删掉','删去','删了','移除','清理','旅游景点','景点','所有','全部','这些','那些',
                    '没有','缺少','缺失','未设置','未上传','未添加','不包含','不带','不含','未配图','缺图',
                    '图片','照片','封面','配图','任何','记录','资料','信息','无','没','的','把','将','都','掉','吧','一下']
                remainder = re.sub('|'.join(re.escape(t) for t in sorted(set(tokens),key=len,reverse=True) if t),'',remainder)
                if remainder:
                    raise ToolClarification('按条件批量删除目前支持“删除本市没有图片的景点”。检测到其他限制条件，未扩大范围执行；请提供具体景点编号或明确仅按缺图条件删除。')
            if city:
                db.scalar(select(CityRegion).where(CityRegion.city == city).with_for_update())
            query = self.scenic_query(db,user)
            if city:
                query = query.where(Destination.city == city)
            if args.attraction_id or args.target_name:
                row,dest = self.resolve(db,user,args)
                named = name_identity(dest.city,row.name)[1] in normalize(self.instruction)
                numbered = re.search(r'(?:编号|id|#)\s*'+str(row.id)+r'(?!\d)',self.instruction,re.I)
                if not (named or numbered):
                    raise ToolClarification('删除景点时请在本轮指令中提供准确名称或编号。')
                query = query.where(Attraction.id == row.id)
            if args.missing_images:
                query = query.where(~attraction_has_image())
            pairs = list(db.execute(query.order_by(Attraction.id).with_for_update(of=Attraction)))
            items = [dict(id=a.id,name=a.name,city=d.city,status='已删除') for a,d in pairs]
            # 整批操作使用同一事务，复用删除规则、向量与图片清理、引用清理以及逐资源审计。
            for row,_ in pairs:
                request_delete(db,user,'attractions',row.id,reason=self.instruction[:1000])
            db.commit()
            count = len(items)
            summary = (f'已删除 {count} 个景点，并清理其关联知识库文字、图片向量数据。' if count else
                       '没有找到符合删除条件的景点，本次未删除任何记录。')
            if count > 20:
                summary += ' 下方展示前20条删除记录。'
            return result(summary,items[:20],deleted_count=count,**({'changed':'attractions'} if count else {}))

    async def locate(self, args):
        from app.agents.tools.admin_location_mcp import AdminLocationTool, choose_location
        from app.api.v1.access_resources import update_attraction
        from app.schemas.access import AttractionInput
        with self.factory() as db:
            user = self.actor(db,'locate_attraction')
            row,dest = self.resolve(db,user,args)
            self.require_target_intent(row,dest.city)
            ident,city,name,address = row.id,dest.city,row.name,row.address or ''
        found = await AdminLocationTool(self.config).locate(city, name, address)
        point = choose_location({'name':name,'address':address},found.get('candidates',[]))
        if not point:
            raise ToolClarification(found.get('notice') or '没有取得唯一且已核验的同城位置，请在景点表单确认地址。')
        with self.factory() as db:
            user = self.actor(db,'locate_attraction')
            row,dest = self.resolve(db,user,AttractionArgs(attraction_id=ident))
            if (dest.city,row.name,row.address or '') != (city,name,address):
                raise ToolClarification('景点资料在查询期间已变化，请重新发起定位。')
            data = AttractionInput.model_validate({**self.payload(row),'longitude':point['longitude'],
                'latitude':point['latitude'],'poi_id':point.get('poi_id'),'coordinate_system':'GCJ02'})
            saved = update_attraction(ident,data,user,db)
            return result('已通过地图查询保存同城景点位置。',[dict(id=ident,name=saved['name'],city=city,
                longitude=saved['longitude'],latitude=saved['latitude'],source='amap_mcp')],changed='attractions')
