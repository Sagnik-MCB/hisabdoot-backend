from fastapi import APIRouter
from .accounts import router as accounts_router
from .categories import router as categories_router
from .transactions import router as transactions_router
from .plans import router as plans_router
from .recurring import router as recurring_router
from .contacts import router as contacts_router
from .settings import router as settings_router
from .reports import router as reports_router
from .backup import router as backup_router

api_router = APIRouter()
api_router.include_router(accounts_router)
api_router.include_router(categories_router)
api_router.include_router(transactions_router)
api_router.include_router(plans_router)
api_router.include_router(recurring_router)
api_router.include_router(contacts_router)
api_router.include_router(settings_router)
api_router.include_router(reports_router)
api_router.include_router(backup_router)
