from contextlib import asynccontextmanager
import asyncio
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from app.db.session import Base, engine, SessionLocal
import app.db.base  # noqa: F401
from app.api.v1.access_auth import router as auth_router
from app.api.v1.access_admin import router as admin_router
from app.api.v1.access_travel import router as travel_router
from app.api.v1.dashboard import router as dashboard_router, public_router as public_dashboard_router
from app.api.v1.agents import router as agents_router
from app.api.v1.access_resources import router as resources_router, public_router as regions_public_router
from app.api.v1.community import router as community_router
from app.api.v1.tourist_contributions import router as tourist_contributions_router
from app.api.v1.mcp_services import router as mcp_services_router
from app.api.v1.amap import router as amap_router
from app.api.v1.deletions import router as deletion_router
from app.api.v1.admin_assistant import router as admin_assistant_router
from app.api.v1.knowledge import router as knowledge_router
from app.api.v1.heatmap import router as heatmap_router
from app.api.v1.scenic_collection import router as scenic_collection_router
from app.api.v1.public_contents import router as public_contents_router
from app.api.v1.home_showcase import router as home_showcase_router
from app.services.attraction_media import router as attraction_media_router
from app.services.city_photos import router as city_photos_router, prewarm_city_photos
from app.services.public_content_feed import PublicContentFeed
from app.db.upgrades import upgrade_public_content_feed, upgrade_attraction_stats_feed
from app.services.attraction_stats_feed import AttractionStatsFeed, router as attraction_stats_router
from app.services.knowledge_service import worker as knowledge_worker
from app.db.upgrades import upgrade_dashboard_schema, upgrade_agent_schema, upgrade_identity_schema, upgrade_destination_workflow_schema, upgrade_attraction_profile_schema, upgrade_heatmap_schema
from app.services.agent_service import manager, recover_interrupted
from app.services.amap_static import AMapStaticService
from app.services.admin_agent import manager as admin_agent_manager
from app.db.upgrades import upgrade_knowledge_grounding_schema, upgrade_attraction_identity_schema, upgrade_retired_features
from app.db.optimization import upgrade_optimized_schema
from app.core.config import settings
from app.core.http_security import HTTPSecurityMiddleware


@asynccontextmanager
async def lifespan(app):
    app.state.amap_static = AMapStaticService()
    Base.metadata.create_all(engine)
    upgrade_retired_features(engine)
    upgrade_knowledge_grounding_schema(engine)
    upgrade_identity_schema(engine)
    upgrade_dashboard_schema(engine)
    upgrade_agent_schema(engine)
    upgrade_optimized_schema(engine)
    upgrade_destination_workflow_schema(engine)
    upgrade_attraction_profile_schema(engine)
    upgrade_heatmap_schema(engine)
    upgrade_attraction_identity_schema(engine)
    upgrade_public_content_feed(engine)
    upgrade_attraction_stats_feed(engine)
    from app.seed import seed
    with SessionLocal() as db:
        seed(db)
    recover_interrupted(engine)
    admin_agent_manager.recover(SessionLocal)
    knowledge_worker.start(SessionLocal)
    app.state.public_content_feed = PublicContentFeed(SessionLocal)
    await app.state.public_content_feed.start()
    app.state.attraction_stats_feed = AttractionStatsFeed(SessionLocal)
    await app.state.attraction_stats_feed.start()
    from app.services.city_photos import service_for
    app.state.city_photos = service_for(type('Request', (), {'app': app})())
    app.state.city_photo_tasks = {}
    def photo_city_list():
        from app.services.community_service import catalog as photo_catalog
        with SessionLocal() as db:
            return list(photo_catalog(db).keys())
    prewarm_task = asyncio.create_task(prewarm_city_photos(app, photo_city_list))
    try:
        yield
    finally:
        prewarm_task.cancel()
        await asyncio.gather(prewarm_task, return_exceptions=True)
        for task in list(app.state.city_photo_tasks.values()):
            task.cancel()
        if app.state.city_photo_tasks:
            await asyncio.gather(*app.state.city_photo_tasks.values(), return_exceptions=True)
        await app.state.public_content_feed.stop()
        await app.state.attraction_stats_feed.stop()
        await app.state.amap_static.close()
        await manager.shutdown()
        await admin_agent_manager.shutdown()
        await knowledge_worker.stop()
        from app.agents.memory.checkpointer import close_checkpointers
        await close_checkpointers()


app = FastAPI(title="TripKit RBAC API", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type", "Last-Event-ID"])
app.add_middleware(HTTPSecurityMiddleware, config=settings)


@app.exception_handler(RequestValidationError)
async def validation_error(request, error):
    # Pydantic errors otherwise echo submitted passwords, tokens and large data URLs.
    return JSONResponse(status_code=422, content={'detail': [
        {key: item[key] for key in ('loc', 'msg', 'type') if key in item}
        for item in error.errors()[:30]]})
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(travel_router)
app.include_router(dashboard_router)
app.include_router(public_dashboard_router)
app.include_router(agents_router)
app.include_router(scenic_collection_router)
app.include_router(resources_router)
app.include_router(regions_public_router)
app.include_router(community_router)
app.include_router(tourist_contributions_router)
app.include_router(mcp_services_router)
app.include_router(amap_router)
app.include_router(deletion_router)
app.include_router(admin_assistant_router)
app.include_router(knowledge_router)
app.include_router(heatmap_router)
app.include_router(public_contents_router)
app.include_router(home_showcase_router)
app.include_router(attraction_media_router)
app.include_router(attraction_stats_router)
app.include_router(city_photos_router)


@app.get("/api/health")
def health():
    return {"status": "ok"}
