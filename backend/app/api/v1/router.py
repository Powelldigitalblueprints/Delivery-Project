from fastapi import APIRouter

from app.api.v1.endpoints.admin import router as admin_router
from app.api.v1.endpoints.admin_ops import router as admin_ops_router
from app.api.v1.endpoints.auth import router as auth_router
from app.api.v1.endpoints.claims import router as claims_router
from app.api.v1.endpoints.courier import router as courier_router
from app.api.v1.endpoints.customers import router as customers_router
from app.api.v1.endpoints.dispatch import router as dispatch_router
from app.api.v1.endpoints.health import router as health_router
from app.api.v1.endpoints.jobs import router as jobs_router
from app.api.v1.endpoints.merchants import router as merchants_router
from app.api.v1.endpoints.messages import router as messages_router
from app.api.v1.endpoints.money import router as money_router
from app.api.v1.endpoints.push import router as push_router
from app.api.v1.endpoints.riders import router as riders_router
from app.api.v1.endpoints.tracking import router as tracking_router
from app.api.v1.endpoints.uploads import router as uploads_router

api_router = APIRouter()
api_router.include_router(health_router, tags=["health"])
api_router.include_router(auth_router)
api_router.include_router(customers_router)
api_router.include_router(merchants_router)
api_router.include_router(riders_router)
api_router.include_router(admin_router)
api_router.include_router(courier_router)
api_router.include_router(dispatch_router)
api_router.include_router(jobs_router)
api_router.include_router(tracking_router)
api_router.include_router(money_router)
api_router.include_router(claims_router)
api_router.include_router(admin_ops_router)
api_router.include_router(messages_router)
api_router.include_router(uploads_router)
api_router.include_router(push_router)
