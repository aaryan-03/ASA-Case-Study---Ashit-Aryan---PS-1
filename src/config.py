"""Company identity, simulated company policy and paths. Every threshold lives here."""
from dataclasses import asdict, dataclass, fields, replace
from decimal import Decimal
from pathlib import Path

from src.currency import ISO_CURRENCY_CODES

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "ap.db"
GENERATED_DIR = ROOT / "documents" / "generated_invoices"
UPLOAD_DIR = ROOT / "documents" / "uploaded_invoices"
SCHEMA_PATH = ROOT / "database" / "schema.sql"

BUYER_NAME = "Asteron Industrial Components Pvt. Ltd."
BUYER_GSTIN = "27AAACA1111A1Z1"          # fictional
BUYER_STATE_CODE = BUYER_GSTIN[:2]        # 27 = Maharashtra
SUPPORTED_CURRENCIES = ISO_CURRENCY_CODES


@dataclass(frozen=True)
class Policy:
    """Simulated company policy. These are not universal accounting standards."""
    amount_tolerance: Decimal = Decimal("0.01")      # cumulative value may exceed the PO by 1%
    price_tolerance: Decimal = Decimal("0.01")       # unit price may exceed the PO price by 1%
    quantity_tolerance: Decimal = Decimal("0.02")    # cumulative quantity may exceed the PO by 2%
    rounding_tolerance: Decimal = Decimal("1.00")    # invoice currency units
    max_other_charges: Decimal = Decimal("5000.00")
    duplicate_amount_window: Decimal = Decimal("0.005")   # "similar amount" = within 0.5%
    near_duplicate_days: int = 7
    min_ocr_confidence: int = 70
    inactive_vendor_action: str = "reject"           # "reject" or "hold"

    def as_text(self) -> dict:
        return {k: str(v) for k, v in asdict(self).items()}


DEFAULT_POLICY = Policy()
MAX_PAGES = 20
MAX_FILE_MB = 10


def policy_from(settings: dict) -> Policy:
    """Apply saved overrides to the defaults, keeping each field's type."""
    changes = {f.name: type(getattr(DEFAULT_POLICY, f.name))(settings[f.name])
               for f in fields(Policy) if f.name in settings}
    return replace(DEFAULT_POLICY, **changes)


APPROVAL_READY = "APPROVAL_READY"
HOLD = "HOLD_FOR_REVIEW"
REJECTED = "REJECTED"
APPROVED = "APPROVED"      # set only by a person
DECLINED = "DECLINED"      # set only by a person
PAID = "PAID"              # historical records loaded at start-up

# Statuses whose value is committed against a purchase order.
CONSUMING = (APPROVAL_READY, APPROVED, PAID)

LABELS = {APPROVAL_READY: "Approval ready", HOLD: "Hold for review", REJECTED: "Rejected",
          APPROVED: "Approved by reviewer", DECLINED: "Declined by reviewer", PAID: "Paid (history)"}
