"""The schema every extractor (AI or offline) must return, plus check results."""
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from src import normalise


class AmountCurrencyEvidence(BaseModel):
    original_text: str
    currency_code: str | None = None
    currency_symbol: str | None = None
    candidate_codes: list[str] = Field(default_factory=list)


class LineItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    description: str | None = None
    item_code: str | None = None
    currency_code: str | None = None
    currency_symbol: str | None = None
    currency_status: Literal["resolved", "ambiguous", "conflicting", "unknown"] = "unknown"
    currency_candidate_codes: list[str] = Field(default_factory=list)
    original_text: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    taxable_value: Decimal | None = None
    tax_rate: Decimal | None = None      # percent, e.g. 18

    @field_validator("quantity", "unit_price", "taxable_value", "tax_rate", mode="before")
    @classmethod
    def _num(cls, v):
        return normalise.to_number(v)

    @field_validator("currency_code", mode="before")
    @classmethod
    def _currency_code(cls, v):
        return str(v).strip().upper() if v else None

    @field_validator("currency_symbol", "original_text", mode="before")
    @classmethod
    def _optional_text(cls, v):
        return str(v).strip() if v else None

    @field_validator("currency_candidate_codes", mode="before")
    @classmethod
    def _candidate_codes(cls, v):
        return [str(code).upper() for code in (v or [])]


class Invoice(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    vendor_name: str | None = None
    vendor_gstin: str | None = None
    invoice_number: str | None = None
    invoice_date: str | None = None    # ISO yyyy-mm-dd
    po_number: str | None = None
    currency_code: str | None = Field(
        default=None, validation_alias=AliasChoices("currency_code", "currency"))
    currency_symbol: str | None = None
    currency_detection_method: Literal[
        "explicit_code", "explicit_name", "unique_symbol", "symbol_and_context",
        "llm_inference", "legacy", "unresolved"
    ] = "unresolved"
    currency_confidence: Decimal | None = None
    currency_evidence: list[str] = Field(default_factory=list)
    currency_status: Literal["resolved", "ambiguous", "conflicting", "unknown"] = "unknown"
    amount_currency_evidence: list[AmountCurrencyEvidence] = Field(default_factory=list)
    original_total_text: str | None = None
    line_items: list[LineItem] = []
    taxable_total: Decimal | None = None
    cgst: Decimal | None = None
    cgst_rate: Decimal | None = None
    sgst: Decimal | None = None
    sgst_rate: Decimal | None = None
    igst: Decimal | None = None
    igst_rate: Decimal | None = None
    other_charges: Decimal | None = None
    discount: Decimal | None = None
    invoice_total: Decimal | None = None
    missing_fields: list[str] = []
    ambiguous_fields: list[str] = []
    extraction_notes: list[str] = []

    @field_validator("taxable_total", "cgst", "cgst_rate", "sgst", "sgst_rate", "igst", "igst_rate",
                     "other_charges", "discount", "invoice_total", mode="before")
    @classmethod
    def _num(cls, v):
        return normalise.to_number(v)

    @field_validator("invoice_date", mode="before")
    @classmethod
    def _date(cls, v):
        d = normalise.to_date(v)
        return d.isoformat() if d else None

    @field_validator("vendor_name", "vendor_gstin", "invoice_number", "po_number", mode="before")
    @classmethod
    def _text(cls, v):
        v = str(v).strip() if v is not None else ""
        return v or None

    @field_validator("currency_code", mode="before")
    @classmethod
    def _currency(cls, v):
        return str(v).strip().upper() if v else None

    @field_validator("currency_symbol", "original_total_text", mode="before")
    @classmethod
    def _currency_text(cls, v):
        return str(v).strip() if v else None

    @field_validator("currency_confidence", mode="before")
    @classmethod
    def _confidence(cls, v):
        value = normalise.to_number(v)
        if value is not None and not Decimal(0) <= value <= Decimal(1):
            raise ValueError("Currency confidence must be between 0 and 1.")
        return value

    @field_validator("line_items", "missing_fields", "ambiguous_fields", "extraction_notes",
                     "currency_evidence", "amount_currency_evidence", mode="before")
    @classmethod
    def _list(cls, v):
        return v or []

    @property
    def currency(self) -> str | None:
        """Backward-compatible accessor; new serialized data uses currency_code."""
        return self.currency_code


@dataclass
class Check:
    stage: str
    name: str
    result: str          # pass | warn | hold | reject | skip
    message: str
    code: str = ""       # machine-readable reason, set for hold/reject
    action: str = ""     # what the reviewer should do next
    related: int | None = None   # an earlier record this check refers to

    def as_dict(self) -> dict:
        return asdict(self)
