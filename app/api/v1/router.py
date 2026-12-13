from fastapi import APIRouter, Depends

from app.core.deps import get_current_user, require_active_subscription, reveal_hidden

from .accounts import router as accounts_router
from .auth import router as auth_router
from .backup import router as backup_router
from .billing import router as billing_router
from .categories import router as categories_router
from .contacts import router as contacts_router
from .plans import router as plans_router
from .recurring import router as recurring_router
from .reports import router as reports_router
from .settings import router as settings_router
from .transactions import router as transactions_router

api_router = APIRouter()
api_router.include_router(auth_router)  # public
api_router.include_router(billing_router)  # own auth: works after the free month too

_protected = [Depends(get_current_user), Depends(require_active_subscription), Depends(reveal_hidden)]
for r in (accounts_router, categories_router, transactions_router, plans_router,
          recurring_router, contacts_router, settings_router, reports_router, backup_router):
    api_router.include_router(r, dependencies=_protected)
