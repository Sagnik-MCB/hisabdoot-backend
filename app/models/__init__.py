from .user import User, RefreshToken, LoginAttempt, Subscription, TrialDevice
from .account import Account
from .category import Category, Subcategory
from .transaction import Transaction, TransactionTrash, EntryPhoto
from .plan import MonthlyPlan, PlanItem, PlanChange, ExceededRecord, Alert
from .recurring import RecurringEntry
from .contact import Contact, ShareHistory
from .settings import AppSettings

# Every table that carries a user_id owner column (used by migrations, claim, backup).
OWNED_MODELS = [
    Account, Category, Subcategory, Transaction, MonthlyPlan, PlanItem, PlanChange,
    ExceededRecord, Alert, RecurringEntry, Contact, ShareHistory, TransactionTrash, EntryPhoto,
]

__all__ = [
    "User", "RefreshToken", "LoginAttempt", "Subscription", "TrialDevice",
    "Account", "Category", "Subcategory", "Transaction", "TransactionTrash", "EntryPhoto",
    "MonthlyPlan", "PlanItem", "PlanChange", "ExceededRecord", "Alert",
    "RecurringEntry", "Contact", "ShareHistory", "AppSettings", "OWNED_MODELS",
]
