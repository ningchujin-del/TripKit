from datetime import UTC, datetime
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.models.deletion import DeletionRequest
from app.models.user import User
from app.rbac import audit, current_user, permissions
from app.services.deletion_service import authorize, execute_delete, fingerprint, is_super, request_delete, snapshot, target, validate_delete
from app.api.v1.access_admin import commit

router = APIRouter(tags=['deletion approvals'])


def invalidate_attraction_cache(request, city, region_id):
    if city:
        from app.services.city_photos import invalidate_city_photos, invalidate_showcase
        invalidate_city_photos(request.app, [city])
        invalidate_showcase(request.app, [region_id] if region_id else [])


class DeleteInput(BaseModel):
    reason: str = Field(default='', max_length=1000)


class DecisionInput(BaseModel):
    decision: str = Field(pattern='^(approved|rejected)$')
    note: str = Field(default='', max_length=1000)


def request_json(db, row):
    requester, reviewer = db.get(User, row.requester_id), db.get(User, row.reviewer_id) if row.reviewer_id else None
    return dict(id=row.id, resource_type=row.resource_type, resource_id=row.resource_id, title=row.title, region=row.region,
                requester=requester.username if requester else '已删除用户', requester_id=row.requester_id,
                reviewer=reviewer.username if reviewer else '', reason=row.reason, status=row.status, review_note=row.review_note,
                created_at=row.created_at, reviewed_at=row.reviewed_at, snapshot=row.snapshot)


@router.get('/api/admin/deletion-requests')
def requests(user=Depends(current_user), db: Session = Depends(get_db)):
    query = select(DeletionRequest)
    if not is_super(user):
        if 'deletion.request' not in permissions(user):
            raise HTTPException(403, '没有查看删除申请的权限')
        query = query.where(DeletionRequest.requester_id == user.id)
    return [request_json(db, row) for row in db.scalars(query.order_by(DeletionRequest.id.desc()).limit(500))]


@router.post('/api/admin/deletion-requests/{request_id}/review')
def review(request_id: int, data: DecisionInput, request: Request, user=Depends(current_user), db: Session = Depends(get_db)):
    if not is_super(user):
        raise HTTPException(403, '只有系统管理员可以审批删除')
    row = db.scalar(select(DeletionRequest).where(DeletionRequest.id == request_id).with_for_update())
    if not row:
        raise HTTPException(404, '删除申请不存在')
    if row.status != 'pending':
        raise HTTPException(409, '申请已处理，请刷新列表')
    if row.requester_id == user.id:
        raise HTTPException(403, '不能审批自己提交的删除申请')
    entity, invalid = None, ''
    if data.decision == 'approved':
        try:
            requester = db.get(User, row.requester_id)
            if not requester or requester.status != 'active':
                raise HTTPException(409, '申请人账号已停用或删除')
            entity = target(db, row.resource_type, row.resource_id)
            authorize(db, requester, row.resource_type, entity)
            validate_delete(db, user, row.resource_type, entity)
            if fingerprint(snapshot(entity)) != row.fingerprint:
                raise HTTPException(409, '申请后资源内容已变化，请重新提交删除申请')
        except HTTPException as error:
            invalid = str(error.detail)
    status = 'invalidated' if invalid else data.decision
    deleted_city = deleted_region_id = None
    affected_guides = 0
    if status == 'approved' and row.resource_type == 'attractions' and entity:
        from app.services.deletion_service import affected_guide_count, resource_region
        deleted_city = resource_region(db, row.resource_type, entity)
        deleted_region_id = entity.destination_id
        affected_guides = affected_guide_count(db, entity.id)
    # Compare-and-set also prevents duplicate execution on databases without
    # SELECT FOR UPDATE support, including the development SQLite database.
    claimed = db.execute(update(DeletionRequest).where(DeletionRequest.id == row.id, DeletionRequest.status == 'pending').values(status=status, reviewer_id=user.id, review_note=invalid or data.note.strip(), reviewed_at=datetime.now(UTC), pending_key=None))
    if claimed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, '申请已被其他管理员处理')
    if status == 'approved':
        execute_delete(db, row.resource_type, entity)
        resource = f'{row.resource_type}:{row.resource_id};request:{row.id}'
        if row.resource_type == 'attractions':
            resource += f';affected_guides:{affected_guides}'
        audit(db, user, 'resource_delete_approved', resource)
    audit(db, user, 'deletion_' + status, f'request:{row.id}')
    commit(db)
    if status == 'approved' and deleted_city:
        invalidate_attraction_cache(request, deleted_city, deleted_region_id)
    result = dict(**request_json(db, row), deleted=status == 'approved', message=invalid or ('已审批通过并删除' if status == 'approved' else '已驳回，原数据保留'))
    if status == 'approved' and row.resource_type == 'attractions':
        result['affected_guides'] = affected_guides
    return result


@router.post('/api/admin/deletion-requests/{request_id}/cancel')
def cancel(request_id: int, user=Depends(current_user), db: Session = Depends(get_db)):
    row = db.get(DeletionRequest, request_id)
    if not row or row.requester_id != user.id:
        raise HTTPException(403, '只能撤回自己的申请')
    result = db.execute(update(DeletionRequest).where(DeletionRequest.id == request_id, DeletionRequest.status == 'pending').values(status='cancelled', pending_key=None, reviewed_at=datetime.now(UTC), review_note='申请人已撤回'))
    if result.rowcount != 1:
        raise HTTPException(409, '申请已处理，不能撤回')
    audit(db, user, 'deletion_cancelled', f'request:{request_id}')
    commit(db)
    return dict(status='cancelled')


@router.delete('/api/deletions/{kind}/{target_id}')
def remove(kind: str, target_id: int, request: Request, data: DeleteInput = DeleteInput(), user=Depends(current_user), db: Session = Depends(get_db)):
    deleted_city = deleted_region_id = None
    if kind == 'attractions':
        from app.services.deletion_service import resource_region
        entity = target(db, kind, target_id)
        deleted_city = resource_region(db, kind, entity)
        deleted_region_id = entity.destination_id
    result = request_delete(db, user, kind, target_id, data.reason)
    commit(db)
    if result.get('deleted') and deleted_city:
        invalidate_attraction_cache(request, deleted_city, deleted_region_id)
    return result


def delete_endpoint(kind, own=False):
    def endpoint(target_id: int, request: Request, data: DeleteInput = DeleteInput(), user=Depends(current_user), db: Session = Depends(get_db)):
        deleted_city = deleted_region_id = None
        if kind == 'attractions':
            from app.services.deletion_service import resource_region
            entity = target(db, kind, target_id)
            deleted_city = resource_region(db, kind, entity)
            deleted_region_id = entity.destination_id
        result = request_delete(db, user, kind, target_id, data.reason, own=own)
        commit(db)
        if result.get('deleted') and deleted_city:
            invalidate_attraction_cache(request, deleted_city, deleted_region_id)
        return result
    return endpoint


for path, kind, own in [
    ('/api/community/uploads/{target_id}', 'guides', True),
    ('/api/admin/destinations/{target_id}', 'destinations', False),
    ('/api/admin/attractions/{target_id}', 'attractions', False),
    ('/api/admin/local-contents/{target_id}', 'local-contents', False),
    ('/api/admin/reviews/{target_id}', 'guides', False),
    ('/api/admin/users/{target_id}', 'users', False),
]:
    router.add_api_route(path, delete_endpoint(kind, own), methods=['DELETE'], name='delete_' + path.replace('/', '_'))
