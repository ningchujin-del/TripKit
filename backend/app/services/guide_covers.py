"""Choose photographic covers from actual scenic/photo records, never artwork."""
import re
from urllib.parse import urlsplit
from sqlalchemy import select
from fastapi import HTTPException
from app.models.attraction import Attraction
from app.models.destination import Destination
from app.models.scenic_evidence import ToolScenicEvidence
from app.models.tourist_contribution import TouristContribution
from app.models.user import User


def photograph(value):
    if not isinstance(value,str) or not value or 'place-illustration' in value:
        return False
    if re.fullmatch(r'data:image/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=\s]+',value):return True
    if re.fullmatch(r'/api/community/contributions/[1-9]\d*/image',value):return True
    try:parsed=urlsplit(value)
    except ValueError:return False
    return bool(parsed.scheme=='https' and parsed.hostname and not parsed.username and not parsed.password
                and not parsed.path.lower().endswith(('.svg','.gif')))


def cover_options(db,payload,owner_id=None):
    city=payload.get('requirements',{}).get('destination','')
    stops=[s for d in payload.get('days',[]) for s in d.get('stops',[])]
    ids={s.get('attractionId') for s in stops if type(s.get('attractionId')) is int}
    ids.update(i for i in payload.get('attraction_ids',[]) if type(i) is int)
    scenic={a.id:a for a in db.scalars(select(Attraction).join(Destination).where(Attraction.id.in_(ids),Destination.city==city))}
    result=[];seen=set()
    def append(key,url,aid,name,kind,**extra):
        if key not in seen and photograph(url):
            seen.add(key);result.append(dict(key=key,url=url,attraction_id=aid,name=name,kind=kind,**extra))
    # A generated photo is accompanied by its immutable source snapshot.
    for stop in stops:
        photo=stop.get('photo') or {}
        record=db.get(ToolScenicEvidence,photo['id']) if isinstance(photo,dict) and isinstance(photo.get('id'),str) else None
        if record and record.city==city and record.evidence.get('kind')=='photo' and record.facts==photo and photo.get('name')==stop.get('name') and photo.get('url')==stop.get('image'):
            if photo.get('provider')!='tourist_upload':
                append('tool:'+record.id,photo['url'],stop.get('attractionId'),stop['name'],photo.get('kind','source_photo'),source_url=photo.get('source_url',''))
        ident=stop.get('attractionId')
        if isinstance(ident,str) and ident.startswith('ext-'):
            source=db.get(ToolScenicEvidence,ident)
            if source and source.city==city and source.facts.get('name')==stop.get('name'):
                append('tool:'+ident,source.facts.get('image_url',''),ident,stop['name'],source.facts.get('image_kind','source_photo'),source_url=source.facts.get('source_url',''))
    # Tourist photos retain author/date provenance, and may only belong to the
    # guide's visited attractions. A private owner's pending photo is selectable
    # in drafts; publication still requires approval below.
    selected=payload.get('cover_selection','')
    for row,author in db.execute(select(TouristContribution,User).join(User,TouristContribution.user_id==User.id).where(
            TouristContribution.kind=='photo',TouristContribution.attraction_id.in_(list(scenic)),
            TouristContribution.city==city,User.status=='active').order_by(TouristContribution.id.desc())):
        allowed=(row.status=='approved' or row.status=='replaced' and selected==f'tourist:{row.id}' or
                 row.status=='pending' and row.user_id==owner_id)
        if allowed:
            append(f'tourist:{row.id}',f'/api/community/contributions/{row.id}/image',row.attraction_id,
                scenic[row.attraction_id].name,'tourist_photo',author=author.username,
                taken_on=row.taken_on.isoformat() if row.taken_on else None,
                source_url=f'/api/community/contributions/{row.id}',pending=row.status=='pending')
    for ident,row in scenic.items():
        append(f'attraction:{ident}',row.cover_image,ident,row.name,'source_photo',source_url='regional_database')
    # Prefer dedicated photos over video title cards when no selection was made.
    result.sort(key=lambda x:(bool(x.get('pending')),x['kind']=='video_cover'))
    return result


def guide_cover(db,doc):
    options=cover_options(db,doc.payload or {},doc.owner_id if doc.status!='published' else None)
    selected=(doc.payload or {}).get('cover_selection')
    return next((x for x in options if x['key']==selected),None) or next((x for x in options if not x.get('pending')),None)


def validate_cover_selection(db,payload,owner_id=None):
    selected=payload.get('cover_selection')
    if selected is None or selected=='':return
    if not isinstance(selected,str) or len(selected)>100:
        raise HTTPException(422,'封面选择无效')
    if not any(x['key']==selected for x in cover_options(db,payload,owner_id)):
        raise HTTPException(422,'封面照片不可用、尚未审核或不属于本攻略景点，请重新选择')
