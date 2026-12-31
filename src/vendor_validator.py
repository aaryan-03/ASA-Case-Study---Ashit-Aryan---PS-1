from src import normalise
from src.config import BUYER_STATE_CODE, DEFAULT_POLICY, Policy
from src.models import Check, Invoice

STAGE = "Vendor verification"


def validate(invoice: Invoice, vendors: list[dict], policy: Policy = DEFAULT_POLICY) -> tuple[dict | None, list[Check]]:
    """Return the identified vendor (or None) and the checks."""
    gstin = (invoice.vendor_gstin or "").upper()
    key = normalise.name_key(invoice.vendor_name)
    by_gstin = next((v for v in vendors if v["gstin"] == gstin), None) if gstin else None
    by_name = [v for v in vendors if key and normalise.name_key(v["vendor_name"]) == key]
    checks: list[Check] = []
    add = lambda *a, **k: checks.append(Check(STAGE, *a, **k))

    vendor = None
    if by_gstin:
        vendor = by_gstin
        add("GSTIN", "pass", f"GSTIN {gstin} belongs to {vendor['vendor_name']} ({vendor['vendor_id']}).")
        registered = normalise.name_key(vendor["vendor_name"])
        if key == registered:
            add("Vendor name", "pass", "Name on the invoice matches the vendor master.")
        else:
            add("Vendor name", "hold",
                f"Invoice says '{invoice.vendor_name or 'no name'}' but this GSTIN is registered to "
                f"'{vendor['vendor_name']}'.", "VENDOR_NAME_MISMATCH",
                "Confirm the legal entity with the vendor before paying.")
    elif len(by_name) == 1:
        vendor = by_name[0]
        if gstin:
            add("GSTIN", "hold",
                f"Invoice GSTIN {gstin} differs from the registered {vendor['gstin']} for {vendor['vendor_name']}.",
                "GSTIN_MISMATCH", "Verify the GSTIN with the vendor through a known contact. Possible impersonation.")
        else:
            add("GSTIN", "hold", "No vendor GSTIN could be read from the invoice.", "GSTIN_MISSING",
                "Ask the vendor for an invoice that shows their GSTIN.")
    else:
        close = [v["vendor_name"] for v in vendors
                 if key and normalise.similarity(key, normalise.name_key(v["vendor_name"])) >= 0.75]
        hint = f" Similar names, not auto-matched: {', '.join(close)}." if close else ""
        add("Vendor master", "hold",
            f"'{invoice.vendor_name or 'Unnamed vendor'}' is not in the approved vendor master.{hint}",
            "UNKNOWN_VENDOR", "Route to procurement for vendor onboarding or confirm the correct vendor.")

    if vendor:
        if vendor["status"] == "active":
            add("Vendor status", "pass", "Vendor is active.")
        else:
            add("Vendor status", policy.inactive_vendor_action,
                f"{vendor['vendor_name']} is {vendor['status']} in the vendor master.", "INACTIVE_VENDOR",
                "Do not pay. Procurement must reactivate the vendor before a new submission.")
    return vendor, checks


def is_intra_state(vendor: dict) -> bool:
    return vendor["gstin"][:2] == BUYER_STATE_CODE
