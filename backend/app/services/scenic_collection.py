"""Durable collection jobs reuse KnowledgeSource and its existing indexing worker."""
import base64
from datetime import UTC,datetime
import hashlib
from sqlalchemy import select
from app.models.knowledge import KnowledgeSource,KnowledgeImage
from app.models.attraction import Attraction
from app.models.destination import Destination
from app.models.user import User
from app.agents.provider import AgentError,ModelProvider
from app.agents.tools.mcp_gateway import MCPGateway
from app.agents.tools.video_metadata import public_url
from app.agents.agents.scenic_collection_agent import ScenicCollectionAgent
from app.services.attraction_identity import add_attraction, find_existing, duplicate_message
from app.services.embeddings import EmbeddingError
from app.services.knowledge_service import queue_attraction
from app.services.destination_catalog import require_regional_operator
from app.rbac import audit
from app.schemas.access import AttractionInput
from fastapi import HTTPException


def collector(db,uid,city,*,lock=False):
    user=db.scalar(select(User).where(User.id==uid).with_for_update()) if lock else db.get(User,uid)
    try:
        if user is None:raise HTTPException(403)
        require_regional_operator(db,user,city)
    except HTTPException:
        raise EmbeddingError('管理员账号或管辖城市授权已变化，采集任务未写入景点') from None
    return user


def collection_json(db,row):
    report=dict(row.import_report or {})
    ids=[item['id'] for item in report.get('created',[])]
    children=list(db.scalars(select(KnowledgeSource).where(KnowledgeSource.attraction_id.in_(ids)))) if ids else []
    images=list(db.scalars(select(KnowledgeImage).where(KnowledgeImage.source_id.in_([child.id for child in children])))) if children else []
    pending=any(child.status in ('pending','processing') for child in children) or any(im.status in ('pending','processing') for im in images)
    failed=sum(c.status=='failed' for c in children)+sum(im.status=='failed' for im in images)
    if row.import_status=='ready' and row.status not in ('pending','processing') and not pending:
        report['phase']='completed'
        report['message']=(f'已新增{len(ids)}个景点，部分向量索引失败，可重试失败步骤' if failed else
            f'已新增{len(ids)}个景点，文字与图片向量入库完成' if ids else '本次候选均为已有景点，已跳过，未重复导入')
    return dict(id=row.id,city=row.region,status=row.status,import_status=row.import_status,error=row.error,
        report=report,working=row.status in ('pending','processing') or pending,
        text_ready=sum(c.status=='ready' for c in children),text_total=len(children),
        image_ready=sum(im.status=='ready' for im in images),image_total=len(images),
        indexing_failed=failed)


async def collect_source(factory,source_id,revision,config,*,agent=None):
    from app.api.v1.access_resources import lock_attraction_city,local_attraction_destination
    from app.services.runtime_config import runtime_config
    with factory() as db:
        source=db.get(KnowledgeSource,source_id)
        if not source or source.revision!=revision or not source.active or source.status!='processing':return False
        city,uid,instruction=source.region,source.created_by_id,source.content
        limit=(source.provenance or {}).get('max_attractions',5)
        user=collector(db,uid,city)
        configured,_=runtime_config(db)
        known=list(db.scalars(select(Attraction.name).join(Destination).where(Destination.city==city)))

    async def progress(phase,message,values):
        with factory() as db:
            source=db.scalar(select(KnowledgeSource).where(KnowledgeSource.id==source_id).with_for_update())
            if not source or source.revision!=revision or not source.active or source.status!='processing':
                raise AgentError('采集任务状态已变化，停止写入')
            report=dict(source.import_report or {})
            events=list(report.get('events',[]));events.append(dict(phase=phase,message=message,time=datetime.now(UTC).isoformat()))
            report.update(phase=phase,message=message,events=events[-40:])
            if phase=='plan':report['plan']=values.get('plan',{})
            if 'decision' in values:
                report['decisions'] = [*report.get('decisions', []), values['decision']][-12:]
            source.import_report=report;db.commit()

    try:
        await progress('plan','正在分析管理员需求与可用数据来源',{})
        agent=agent or ScenicCollectionAgent(MCPGateway(configured,ModelProvider(configured)),progress=progress)
        batch=await agent.execute(city=city,instruction=instruction,limit=limit,known=known)
        await progress('import','资料核验完成，正在去重并写入景点库和知识库',{})
        with factory() as db:
            # Same per-city lock as manual/document writes. Recheck authority
            # after all network calls, including a scope change during collection.
            user=collector(db,uid,city,lock=True)
            lock_attraction_city(db,user)
            source=db.scalar(select(KnowledgeSource).where(KnowledgeSource.id==source_id).with_for_update())
            if not source or source.revision!=revision or not source.active or source.status!='processing':return False
            destination=None;created=[];skipped=[]
            rejected=list(batch.get('rejected',[]))
            for entry in batch['entries'][:limit]:
                name=entry.get('name') or '名称待核实' if isinstance(entry,dict) else '名称待核实'
                try:
                    # Keep a malformed candidate from poisoning the transaction
                    # for the remaining candidates in this collection batch.
                    with db.begin_nested():
                        if not isinstance(entry,dict):
                            raise ValueError('采集条目格式无效')
                        if entry.get('city','').removesuffix('市')!=city.removesuffix('市') or not entry.get('poi_id'):
                            raise ValueError('未通过同城身份核验（城市或 POI 编号不匹配）')
                        sources=entry.get('sources') or []
                        if not sources or any(not public_url(item.get('url')) for item in sources):
                            raise ValueError('缺少有效原始来源链接')
                        if not entry.get('description') or not any(entry['description'] in s.get('excerpt','') for s in sources):
                            raise ValueError('景点简介与采集原文不匹配')
                        asset=entry['asset']
                        if hashlib.sha256(asset.data).hexdigest()!=asset.digest:
                            raise ValueError('图片内容校验失败')
                        existing=find_existing(db,city,name,entry.get('poi_id'))
                        if existing:
                            skip_row=dict(name=name,id=existing.id,existing_name=existing.name,
                                reason=duplicate_message(existing))
                            create_row=None
                        else:
                            providers='、'.join(dict.fromkeys(s.get('provider','来源待核实') for s in sources))
                            description=entry['description']+'\n\n资料来源：'+providers+'；采集时间：'+entry['fetched_at'][:10]+'。完整出处见景点来源，出行信息请复核。'
                            values=AttractionInput.model_validate(dict(name=name,poi_id=entry['poi_id'],address=entry.get('address',''),description=description,
                                opening_hours=entry.get('opening_hours',''),contact_phone=entry.get('contact_phone',''),
                                ticket_price=entry.get('ticket_price'),longitude=entry['longitude'],latitude=entry['latitude'],
                                cover_image='data:image/jpeg;base64,'+base64.b64encode(asset.data).decode(),coordinate_system='GCJ02'))
                            if destination is None:destination=local_attraction_destination(db,user)
                            payload=values.model_dump(exclude={'destination_id'})
                            row,existing=add_attraction(db,destination,uid,payload)
                            if existing:
                                skip_row=dict(name=name,id=existing.id,existing_name=existing.name,
                                    reason=duplicate_message(existing));create_row=None
                            else:
                                provenance=dict(kind='agent_collection',collection_id=source_id,poi_id=entry['poi_id'],
                                    collected_at=entry['fetched_at'],sources=sources,photo=entry['photo'],
                                    notice='真实来源摘录；未知字段未补造，图片为来源实际内容，不代表可商用授权。')
                                child=queue_attraction(db,row,destination,provenance=provenance);db.flush()
                                db.add(KnowledgeImage(source_id=child.id,ordinal=0,context=asset.context,data=asset.data,
                                    mime=asset.mime,digest=asset.digest,width=asset.width,height=asset.height,revision=child.revision))
                                create_row=dict(id=row.id,name=row.name,knowledge_source_id=child.id,
                                    source_urls=list(dict.fromkeys(s['url'] for s in sources)),
                                    photo_source=(entry.get('photo') or {}).get('source_url'))
                                skip_row=None
                    if create_row:created.append(create_row)
                    elif skip_row:skipped.append(skip_row)
                except Exception as error:
                    reason=str(error) if isinstance(error,(AgentError,ValueError)) else '字段校验失败：'+type(error).__name__
                    rejected.append(dict(name=name,reason=reason))
            report=dict(source.import_report or {})
            success_count=len(created)+len(skipped)
            reasons='；'.join(f"{row.get('name','景点')}: {row.get('reason','未通过核验')}" for row in rejected[:8])
            if not success_count:
                detail=f'成功 0 条、跳过 {len(rejected)} 条'+(f'。原因：{reasons}' if reasons else '。未取得可入库的景点资料。')
                raise AgentError(detail,stage='collection',code='all_candidates_rejected')
            message=f'成功处理 {success_count} 条（新增 {len(created)} 条），跳过 {len(skipped)+len(rejected)} 条'
            if reasons:message+='。原因：'+reasons
            message+='；文字与图片向量化正在分别执行'
            report.update(phase='index',message=message,created=created,skipped_existing=skipped,
                          rejected=rejected,tool_reports=batch.get('reports',[]), decisions=batch.get('decisions', []))
            source.import_report=report;source.import_status='ready'
            audit(db,user,'agent_attractions_import',f'collection:{source_id};created:{len(created)};skipped:{len(skipped)}')
            db.commit()
        return True
    except (AgentError,ValueError,TimeoutError) as error:
        message=str(error) if isinstance(error,AgentError) else '资料采集超时或字段校验未通过，请调整采集主题后重试'
        raise EmbeddingError(message) from None
