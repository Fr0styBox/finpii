"""Rules for the United Kingdom."""
from __future__ import annotations

import re

from .common import NUM_L, NUM_R, SEP, always, digits
from .english import english_rules, labelled
from .rules import Context, Rule


def nhs_checksum(d: str) -> bool:
    check = 11 - sum(int(c) * w for c, w in zip(d, range(10, 1, -1))) % 11
    return check != 10 and check % 11 == int(d[9])


_nino_label = labelled(r"national insurance|\bNI(?:NO)?\b")
_nhs_label = labelled(r"\bNHS\b")
_phone_label = labelled(r"tel|phone|mobile|contact|call|ring|home", 20)
_post_label = labelled(r"post ?code|address|deliver|live", 30)
_vehicle_label = labelled(r"vehicle|car|registration|number plate|\breg\b", 25)


def _nino(m: re.Match, c: Context):
    p = m.group()[:2]
    if not re.match(r"[DFIQUV]|.[DFIQUVO]|BG|GB|KN|NK|NT|TN|ZZ", p):
        return True, "National Insurance number format"
    return (False, "labelled as a National Insurance number but the prefix is not used") if _nino_label(c) else None


def _nino_labelled(m: re.Match, c: Context):
    """Any mix of upper and lower case, because the label says what it is."""
    if re.match(r"[DFIQUV]|.[DFIQUVO]|BG|GB|KN|NK|NT|TN|ZZ", m.group("v").upper()):
        return False, "labelled as a National Insurance number but the prefix is not used"
    return True, "labelled as a National Insurance number"


def _nhs(m: re.Match, c: Context):
    if not nhs_checksum(digits(m.group())):
        return (False, "labelled as an NHS number but the check digit does not match") if _nhs_label(c) else None
    if _nhs_label(c):
        return True, "NHS number with a matching check digit"
    return (False, "looks like an NHS number") if " " in m.group() else None


def _licence(m: re.Match, c: Context):
    d = m.group("n")
    if 1 <= int(d[1:3]) % 50 <= 12 and 1 <= int(d[3:5]) <= 31:
        return True, "GB driver number format"
    return False, "looks like a GB driver number but the date digits are not valid"


def _phone(m: re.Match, c: Context):
    d = re.sub(r"^(?:44)?0?", "", digits(m.group()))
    if len(d) != 10:
        return None
    if d[0] == "7" and d[1] != "0":
        return True, "UK mobile number format"
    if d[0] in "12":
        return (True, "labelled as a phone number") if _phone_label(c) else (False, "UK landline, may belong to a business")
    return None


def _postcode(m: re.Match, c: Context):
    return (True, "labelled as an address or postcode") if _post_label(c) else (False, "postcode only")


def _vehicle(m: re.Match, c: Context):
    return (True, "labelled as a vehicle registration") if _vehicle_label(c) else None


_POSTCODE = r"(?:[A-Z]\d{1,2}|[A-Z][A-HJ-Y]\d{1,2}|[A-Z]\d[A-Z]|[A-Z][A-HJ-Y]\d[A-Z])\s?\d[A-Z]{2}(?![A-Za-z\d])"
_STREET = (r"(?:Road|Rd|Street|St|Avenue|Ave|Drive|Lane|Crescent|Close|Walk|Way|Place|Terrace|Gardens?|Grove|Court|Square|Hill|Park|Mews|Row|Green|View|Rise|Parade)")

RULES: tuple[Rule, ...] = (
    *english_rules(r"£|GBP", r"GBP|pounds"),
    Rule("NINO", re.compile(r"(?<![A-Za-z\d])[A-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D](?![A-Za-z\d])"), _nino, 100),
    Rule("NINO", re.compile(r"(?<![A-Za-z])(?:national insurance|NI|NINO)\s?(?:number|no\.?)?" + SEP + r"(?P<v>[A-Z]{2}\s?\d{2}\s?\d{2}\s?\d{2}\s?[A-D])(?![A-Za-z\d])", re.I), _nino_labelled, 99),
    Rule("NHS_NO", re.compile(rf"{NUM_L}\d{{3}}[ -]?\d{{3}}[ -]?\d{{4}}{NUM_R}"), _nhs, 97),
    Rule("DRIVER_LICENSE", re.compile(r"(?<![A-Za-z\d])(?:[A-Z]{5}|[A-Z]{1,4}9{1,4})[ .-]?(?P<n>\d{6})[ .-]?[A-Z][A-Z9][ .-]?[A-Z\d]{3}(?![A-Za-z\d])"), _licence, 98),
    Rule("PASSPORT", re.compile(r"passport[\s_]?(?:number|no\.?)?" + SEP + r"(?P<v>\d{9}|[A-Z]{1,2}\d{6,8})(?![A-Za-z\d])", re.I), always("labelled as a passport number"), 98),
    Rule("TAX_ID", re.compile(r"(?:\bUTR\b|unique taxpayer reference)\s?(?:number|no\.?)?\s?(?:is)?\s?[:=]?\s?(?P<v>\d{5}\s?\d{5}(?:\d{3})?)(?!\d)", re.I), always("labelled as a UTR"), 98),
    Rule("ACCOUNT", re.compile(r"sort\s?code\s?(?:is)?\s?[:=]?\s?(?P<v>\d{2}[- ]?\d{2}[- ]?\d{2})(?!\d)", re.I), always("labelled as a sort code"), 98),
    Rule("ACCOUNT", re.compile(r"(?:account|a/c|acct)\s?(?:number|no\.?)?\s?(?:is)?\s?[:=]?\s?(?P<v>\d{6,10})(?!\d)", re.I), always("labelled as a bank account number"), 98),
    Rule("ACCOUNT", re.compile(rf"{NUM_L}(?P<v>\d{{2}}-\d{{2}}-\d{{2}}[ ,/]{{1,3}}\d{{8}})(?!\d)"), always("sort code followed by an account number"), 98),
    Rule("ACCOUNT", re.compile(r"sort\s?code[^\d\n]{0,30}(?P<v>\d{2}([ -]?)\d{2}\2\d{2}[ ,/|]{1,3}\d{8})(?!\d)", re.I), always("sort code followed by an account number"), 99),
    Rule("PHONE", re.compile(r"(?<![\dA-Za-z])(?<!\d-)(?:\+44[ ]?(?:\(0\)[ ]?)?|\(?0)[127](?:[ )-]{0,2}\d){8,9}(?![\dA-Za-z])(?!-\d)"), _phone, 80),
    Rule("ADDRESS", re.compile(
        rf"(?<![A-Za-z\d])(?:(?:Flat|Apartment|Apt|Unit)\s\d{{1,4}}[A-Z]?,?\s)?\d{{1,4}}[A-Z]?,?\s(?:[A-Z][A-Za-z']{{0,20}}\s){{1,4}}{_STREET}(?:,?\s[A-Z][A-Za-z'-]{{0,20}}){{0,4}},?\s{_POSTCODE}"),
         always("street address with a postcode"), 60),
    Rule("ADDRESS", re.compile(rf"(?<![A-Za-z\d]){_POSTCODE}"), _postcode, 30),
    Rule("ADDRESS", re.compile(rf"post\s?code{SEP}(?P<v>{_POSTCODE})", re.I), always("labelled as a postcode"), 31),
    Rule("VEHICLE", re.compile(r"(?<![A-Za-z\d])[A-Z]{2}\d{2}\s?[A-Z]{3}(?![A-Za-z\d])"), _vehicle, 65),
    Rule("BUSINESS_NO", re.compile(r"(?:company|registration|registered|\bCRN\b)\s?(?:in England\s?)?(?:number|no\.?)?\s?(?:is)?\s?[:=]?\s?(?P<v>\d{8}|(?:SC|NI|OC|SO|NC|LP|SL|NL|FC|R0)\d{6})(?![A-Za-z\d])", re.I),
         always("labelled as a company number"), 88),
    Rule("BUSINESS_NO", re.compile(r"\bVAT\b\s?(?:registration)?\s?(?:number|no\.?)?\s?(?:is)?\s?[:=]?\s?(?P<v>(?:GB\s?)?\d{3}\s?\d{4}\s?\d{2})(?!\d)", re.I), always("labelled as a VAT number"), 98),
)
