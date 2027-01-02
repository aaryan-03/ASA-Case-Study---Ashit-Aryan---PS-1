"""Currency metadata, evidence-based detection, and display formatting."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
import re

from babel import Locale
from babel.numbers import (format_currency as babel_format_currency, get_currency_name,
                           get_currency_precision, get_currency_symbol)
from babel.numbers import get_territory_currencies

ENGLISH = Locale.parse("en")
ISO_CURRENCY_CODES = frozenset(
    code for code in ENGLISH.currencies if re.fullmatch(r"[A-Z]{3}", code))
_AMOUNT = r"[+-]?(?:\d{1,3}(?:[ ,.'’]\d{3})+|\d+)(?:[.,]\d+)?"
_AMOUNT_RE = re.compile(_AMOUNT)
_CONTEXT_CONFIDENCE = Decimal("0.85")
_FORMAT_LOCALES = ("en_US", "en_IN", "en_GB", "en_CA", "en_AU", "en_NZ", "en_SG",
                   "en_HK", "de_DE", "fr_FR", "ja_JP", "zh_CN", "ko_KR", "ar_AE")


@dataclass(frozen=True)
class AmountCurrencyEvidence:
    original_text: str
    currency_code: str | None
    currency_symbol: str | None
    candidate_codes: tuple[str, ...]


@dataclass(frozen=True)
class CurrencyDetection:
    currency_code: str | None
    currency_symbol: str | None
    currency_detection_method: str
    currency_confidence: Decimal | None
    currency_evidence: tuple[str, ...]
    currency_status: str
    amount_currency_evidence: tuple[AmountCurrencyEvidence, ...]


def is_valid_currency(code: str | None) -> bool:
    return bool(code and code.upper() in ISO_CURRENCY_CODES)


def currency_precision(code: str | None) -> int:
    return get_currency_precision(code) if is_valid_currency(code) else 2


def _name_codes() -> dict[str, set[str]]:
    names: dict[str, set[str]] = defaultdict(set)
    for code in ISO_CURRENCY_CODES:
        for count in (1, 2):
            name = get_currency_name(code, count=count, locale="en")
            if name:
                names[name.casefold()].add(code)
    names.update({
        "us dollar": {"USD"}, "us dollars": {"USD"},
        "united states dollar": {"USD"}, "united states dollars": {"USD"},
        "indian rupee": {"INR"}, "indian rupees": {"INR"},
        "euro": {"EUR"}, "euros": {"EUR"},
        "pound sterling": {"GBP"}, "pounds sterling": {"GBP"},
        "sterling pound": {"GBP"}, "sterling pounds": {"GBP"},
        "japanese yen": {"JPY"}, "yen": {"JPY", "CNY"},
    })
    return names


_NAME_CODES = _name_codes()
_NAME_PATTERN = re.compile(
    r"(?<!\w)(?P<name>" + "|".join(
        re.escape(name) for name in sorted(_NAME_CODES, key=len, reverse=True)
    ) + r")(?!\w)", re.IGNORECASE)


def _symbol_codes() -> dict[str, set[str]]:
    symbols: dict[str, set[str]] = defaultdict(set)
    for code in ISO_CURRENCY_CODES:
        for locale in _FORMAT_LOCALES:
            symbol = get_currency_symbol(code, locale=locale)
            if symbol and symbol != code and symbol != "¤" and len(symbol) <= 8:
                symbols[symbol].add(code)
    symbols.update({
        "US$": {"USD"}, "CA$": {"CAD"}, "C$": {"CAD"}, "A$": {"AUD"}, "AU$": {"AUD"},
        "NZ$": {"NZD"}, "S$": {"SGD"}, "HK$": {"HKD"}, "CN¥": {"CNY"},
        "¥": {"JPY", "CNY"}, "kr": {"SEK", "NOK", "DKK"},
        "Rs": {"INR", "PKR"}, "Fr.": {"CHF"}, "R$": {"BRL"}, "R": {"ZAR"},
        "د.إ": {"AED"}, "ر.س": {"SAR"}, "MX$": {"MXN"}, "NT$": {"TWD"},
    })
    return symbols


_SYMBOL_CODES = _symbol_codes()
_SYMBOL_PATTERN = re.compile("|".join(
    re.escape(symbol) for symbol in sorted(_SYMBOL_CODES, key=len, reverse=True)))

_COUNTRIES = {code: name for code, name in ENGLISH.territories.items()
              if re.fullmatch(r"[A-Z]{2}", code) and isinstance(name, str)}
_COUNTRY_CODES = {name.casefold(): code for code, name in _COUNTRIES.items()}
_COUNTRY_CODES.update({
    "us": "US", "usa": "US", "u.s.a.": "US", "united states of america": "US",
    "uk": "GB", "britain": "GB", "great britain": "GB",
    "uae": "AE", "south korea": "KR", "republic of korea": "KR",
    "russia": "RU", "turkey": "TR", "viet nam": "VN",
})
_COUNTRY_PATTERN = re.compile(
    r"(?<!\w)(?P<country>" + "|".join(
        re.escape(name) for name in sorted(_COUNTRY_CODES, key=len, reverse=True)
    ) + r")(?!\w)", re.IGNORECASE)
_SUPPLIER_LABEL = re.compile(r"\b(?:supplier|seller|vendor)\b", re.IGNORECASE)
_CUSTOMER_LABEL = re.compile(r"\b(?:customer|buyer|bill\s+to|ship\s+to)\b", re.IGNORECASE)
_ADDRESS_LABEL = re.compile(r"\b(?:address|country|location)\b", re.IGNORECASE)
_DECLARED_CODE = re.compile(
    r"\b(?:invoice\s+)?currency(?:\s+code)?\s*(?:[:=–—-]\s*|\s+(?:is\s+)?)"
    r"([A-Z]{3})\b", re.IGNORECASE)
_CODE_BEFORE_AMOUNT = re.compile(rf"(?<![A-Z])([A-Z]{{3}})\b\s*[:=]?\s*({_AMOUNT})", re.IGNORECASE)
_CODE_AFTER_AMOUNT = re.compile(rf"({_AMOUNT})\s*([A-Z]{{3}})\b", re.IGNORECASE)
_SYMBOL_BEFORE_AMOUNT = re.compile(rf"(?<!\w)({_SYMBOL_PATTERN.pattern})\s*({_AMOUNT})", re.IGNORECASE)
_SYMBOL_AFTER_AMOUNT = re.compile(rf"({_AMOUNT})\s*({_SYMBOL_PATTERN.pattern})(?!\w)", re.IGNORECASE)

_DISPLAY_LOCALES = {
    "INR": "en_IN", "USD": "en_US", "EUR": "en_IE", "GBP": "en_GB",
    "JPY": "en_US", "CAD": "en_CA", "AUD": "en_AU", "NZD": "en_NZ",
    "SGD": "en_SG", "HKD": "en_HK", "CNY": "zh_CN", "AED": "en_AE",
}


def _country_contexts(text: str, supplier_context: str | None) -> tuple[set[str], list[str]]:
    lines = (text + "\nSupplier: " + (supplier_context or "")).splitlines()
    countries: set[str] = set()
    evidence: list[str] = []
    evidenced_countries: set[str] = set()
    for index, line in enumerate(lines):
        supplier = bool(_SUPPLIER_LABEL.search(line))
        customer = bool(_CUSTOMER_LABEL.search(line))
        if not supplier and not customer:
            continue
        relevant = [line]
        if _ADDRESS_LABEL.search(line) or _SUPPLIER_LABEL.search(line) or _CUSTOMER_LABEL.search(line):
            relevant.extend(lines[index + 1:index + 3])
        excerpt = " ".join(relevant)
        for match in _COUNTRY_PATTERN.finditer(excerpt):
            country_name = match.group("country").casefold()
            country_code = _COUNTRY_CODES[country_name]
            countries.add(country_code)
            if country_code not in evidenced_countries:
                evidenced_countries.add(country_code)
                role = "Supplier" if supplier else "Customer"
                evidence.append(f"{role} context identifies {_COUNTRIES.get(country_code, country_code)}.")
    return countries, evidence


def _country_currencies(country_codes: set[str]) -> set[str]:
    result: set[str] = set()
    for country in country_codes:
        try:
            result.update(get_territory_currencies(country, tender=True))
        except KeyError:
            continue
    return result & ISO_CURRENCY_CODES


def _amount_context(start: int, end: int, text: str) -> str:
    left = max(0, start - 24)
    right = min(len(text), end + 24)
    return text[left:right].strip()


def detect_currency(text: str, supplier_context: str | None = None,
                    llm_code: str | None = None, llm_symbol: str | None = None) -> CurrencyDetection:
    """Resolve currency from document evidence; context only disambiguates symbols."""
    evidence: list[str] = []
    amount_evidence: list[AmountCurrencyEvidence] = []
    direct_codes: list[tuple[str, str, str]] = []
    symbol_cues: list[tuple[str, set[str], str]] = []
    name_cues: list[tuple[str, set[str], str]] = []
    invalid_codes: list[str] = []

    def add_code(raw_code: str, method: str, detail: str) -> None:
        code = raw_code.upper()
        if is_valid_currency(code):
            direct_codes.append((code, method, detail))

    for match in _DECLARED_CODE.finditer(text):
        code = match.group(1).upper()
        if is_valid_currency(code):
            add_code(code, "explicit_code", f"Invoice currency declaration: {code}.")
        else:
            invalid_codes.append(code)

    for match in _CODE_BEFORE_AMOUNT.finditer(text):
        code, amount = match.groups()
        if is_valid_currency(code):
            add_code(code, "explicit_code", f"Currency code {code.upper()} appears with amount {amount}.")
            amount_evidence.append(AmountCurrencyEvidence(
                _amount_context(match.start(), match.end(), text), code.upper(), None, (code.upper(),)))
    for match in _CODE_AFTER_AMOUNT.finditer(text):
        amount, code = match.groups()
        if is_valid_currency(code):
            add_code(code, "explicit_code", f"Currency code {code.upper()} appears with amount {amount}.")
            amount_evidence.append(AmountCurrencyEvidence(
                _amount_context(match.start(), match.end(), text), code.upper(), None, (code.upper(),)))

    for match in _NAME_PATTERN.finditer(text):
        name = match.group("name")
        before = text[max(0, match.start() - 24):match.start()]
        after = text[match.end():min(len(text), match.end() + 24)]
        amount_near = _AMOUNT_RE.search(after) or _AMOUNT_RE.search(before)
        declared = bool(re.search(r"\bcurrency\b[^.\n]{0,20}$", before, re.I))
        if not amount_near and not declared:
            continue
        candidates = _NAME_CODES[name.casefold()]
        name_cues.append((name, candidates, f"Currency name '{name}' appears with an amount."))
        if len(candidates) == 1:
            code = next(iter(candidates))
            direct_codes.append((code, "explicit_name", f"Currency name '{name}' identifies {code}."))
        matched = sorted(candidates)
        amount_evidence.append(AmountCurrencyEvidence(
            _amount_context(match.start(), match.end(), text),
            matched[0] if len(matched) == 1 else None, None, tuple(matched)))

    for match in _SYMBOL_BEFORE_AMOUNT.finditer(text):
        symbol, amount = match.groups()
        candidates = _SYMBOL_CODES.get(symbol, set())
        if candidates:
            symbol_cues.append((symbol, candidates, f"{symbol}{amount}"))
            amount_evidence.append(AmountCurrencyEvidence(
                _amount_context(match.start(), match.end(), text),
                next(iter(candidates)) if len(candidates) == 1 else None, symbol, tuple(sorted(candidates))))
    for match in _SYMBOL_AFTER_AMOUNT.finditer(text):
        amount, symbol = match.groups()
        candidates = _SYMBOL_CODES.get(symbol, set())
        if candidates:
            symbol_cues.append((symbol, candidates, f"{amount}{symbol}"))
            amount_evidence.append(AmountCurrencyEvidence(
                _amount_context(match.start(), match.end(), text),
                next(iter(candidates)) if len(candidates) == 1 else None, symbol, tuple(sorted(candidates))))

    contextual_countries, country_evidence = _country_contexts(text, supplier_context)
    country_currencies = _country_currencies(contextual_countries)
    evidence.extend(country_evidence)

    symbols = list(dict.fromkeys(symbol for symbol, _, _ in symbol_cues))
    if llm_symbol and llm_symbol in text and llm_symbol not in symbols:
        symbols.append(llm_symbol)

    distinct_codes = {code for code, _, _ in direct_codes}
    if llm_code:
        candidate = llm_code.strip().upper()
        if is_valid_currency(candidate):
            if distinct_codes and candidate not in distinct_codes:
                invalid_codes.append(candidate)
            elif candidate not in distinct_codes and not any(candidate in codes for _, codes, _ in symbol_cues):
                evidence.append(f"LLM suggested {candidate}, but document evidence does not establish it.")

    if len(distinct_codes) > 1:
        evidence.extend(detail for _, _, detail in direct_codes)
        evidence.append("Different currency codes or names are associated with invoice amounts.")
        return CurrencyDetection(None, " / ".join(symbols) or None, "unresolved", None,
                                 tuple(dict.fromkeys(evidence)), "conflicting", tuple(amount_evidence))

    if invalid_codes:
        evidence.extend(f"Unrecognized or conflicting ISO currency code: {code}." for code in invalid_codes)
        evidence.extend(detail for _, _, detail in direct_codes)
        return CurrencyDetection(None, " / ".join(symbols) or None, "unresolved", None,
                                 tuple(dict.fromkeys(evidence)), "conflicting" if direct_codes else "unknown",
                                 tuple(amount_evidence))

    if direct_codes:
        code, method, _ = direct_codes[0]
        if any(code not in candidates for _, candidates, _ in name_cues):
            evidence.extend(item[2] for item in direct_codes)
            evidence.extend(f"Currency name '{name}' conflicts with {code}."
                            for name, candidates, _ in name_cues if code not in candidates)
            return CurrencyDetection(None, " / ".join(symbols) or None, "unresolved", None,
                                     tuple(dict.fromkeys(evidence)), "conflicting", tuple(amount_evidence))
        if any(code not in candidates for _, candidates, _ in symbol_cues):
            evidence.extend(item[2] for item in direct_codes)
            evidence.extend(f"Conflicting amount symbol: {source}." for _, _, source in symbol_cues)
            return CurrencyDetection(None, " / ".join(symbols) or None, "unresolved", None,
                                     tuple(dict.fromkeys(evidence)), "conflicting", tuple(amount_evidence))
        evidence.extend(item[2] for item in direct_codes)
        evidence.extend(f"Amount symbol {symbol} is consistent with {code}." for symbol, _, _ in symbol_cues)
        selected_symbol = symbols[0] if len(symbols) == 1 else get_currency_symbol(
            code, locale=_DISPLAY_LOCALES.get(code, "en_US"))
        return CurrencyDetection(code, selected_symbol, method, Decimal("1.00"),
                                 tuple(dict.fromkeys(evidence)), "resolved", tuple(amount_evidence))

    if symbol_cues:
        candidate_codes = set.intersection(*(set(candidates) for _, candidates, _ in symbol_cues))
        if not candidate_codes:
            evidence.extend(f"Amount symbol conflicts with another currency marker: {source}."
                            for _, _, source in symbol_cues)
            return CurrencyDetection(None, " / ".join(symbols) or None, "unresolved", None,
                                     tuple(dict.fromkeys(evidence)), "conflicting", tuple(amount_evidence))
        if len(candidate_codes) == 1:
            code = next(iter(candidate_codes))
            evidence.extend(f"Unambiguous symbol {symbol} identifies {code}."
                            for symbol, _, _ in symbol_cues)
            return CurrencyDetection(code, symbols[0], "unique_symbol", Decimal("0.98"),
                                     tuple(dict.fromkeys(evidence)), "resolved", tuple(amount_evidence))
        contextual = candidate_codes & country_currencies
        if len(contextual) == 1:
            code = next(iter(contextual))
            evidence.extend(f"Symbol {symbol} is consistent with {code}."
                            for symbol, _, _ in symbol_cues)
            evidence.append(f"Country currency information supports {code}.")
            return CurrencyDetection(code, symbols[0], "symbol_and_context", _CONTEXT_CONFIDENCE,
                                     tuple(dict.fromkeys(evidence)), "resolved", tuple(amount_evidence))
        evidence.extend(f"Symbol {symbol} can represent {', '.join(sorted(candidates))}."
                        for symbol, candidates, _ in symbol_cues)
        if llm_code:
            evidence.append(f"LLM suggestion {llm_code.strip().upper()} was not sufficient to resolve the symbol.")
            method = "llm_inference"
        else:
            method = "unresolved"
        return CurrencyDetection(None, " / ".join(symbols) or None, method, None,
                                 tuple(dict.fromkeys(evidence)), "ambiguous", tuple(amount_evidence))

    if name_cues:
        candidates = set.intersection(*(set(codes) for _, codes, _ in name_cues))
        if len(candidates) == 1:
            code = next(iter(candidates))
            evidence.extend(f"Currency name '{name}' identifies {code}." for name, _, _ in name_cues)
            return CurrencyDetection(code, get_currency_symbol(code, locale=_DISPLAY_LOCALES.get(code, "en_US")),
                                     "explicit_name", Decimal("1.00"), tuple(evidence), "resolved",
                                     tuple(amount_evidence))
        evidence.extend(f"Currency name '{name}' could mean {', '.join(sorted(codes))}."
                        for name, codes, _ in name_cues)
        return CurrencyDetection(None, None, "unresolved", None, tuple(dict.fromkeys(evidence)),
                                 "ambiguous", tuple(amount_evidence))

    if llm_code:
        evidence.append(f"LLM suggested {llm_code.strip().upper()}, without corroborating currency evidence.")
        return CurrencyDetection(None, llm_symbol, "llm_inference", None, tuple(evidence),
                                 "ambiguous", tuple(amount_evidence))

    return CurrencyDetection(None, None, "unresolved", None, tuple(evidence), "unknown",
                             tuple(amount_evidence))


def format_currency(amount: Decimal, code: str, locale: str | None = None,
                    symbol: str | None = None) -> str:
    """Format using Babel's ISO currency precision and locale rules."""
    if not is_valid_currency(code):
        raise ValueError(f"Unknown ISO 4217 currency code: {code}")
    selected_locale = locale or _DISPLAY_LOCALES.get(code, "en_US")
    formatted = babel_format_currency(amount, code, locale=selected_locale, currency_digits=True)
    if symbol:
        default_symbol = get_currency_symbol(code, locale=selected_locale)
        if default_symbol and symbol != default_symbol:
            formatted = formatted.replace(default_symbol, symbol, 1)
    return formatted
