"""United Kingdom. Phone numbers are those reserved for drama; the rest are documentation examples or made up."""
import pytest

from finpii import scan
from finpii.uk import nhs_checksum


def found(text):
    return {(e.type, e.text): e.status.value for e in scan(text, country="uk").entities}


@pytest.mark.parametrize("text, expected", [
    ("NI number: SR 12 34 56 C", {("NINO", "SR 12 34 56 C"): "confirmed"}),
    ("National Insurance QQ123456B", {("NINO", "QQ123456B"): "suspected"}),  # unused prefix
    ("Ref QQ123456B", {}),
    ("NHS number 943 476 5919", {("NHS_NO", "943 476 5919"): "confirmed"}),
    ("NHS number 943 476 5918", {("NHS_NO", "943 476 5918"): "suspected"}),
    ("Driver number MORGA 657054 SM 9IJ", {("DRIVER_LICENSE", "MORGA 657054 SM 9IJ"): "confirmed"}),
    ("Passport number 123456789", {("PASSPORT", "123456789"): "confirmed"}),
    ("Sort code 12-34-56, account number 12345678", {("ACCOUNT", "12-34-56"): "confirmed", ("ACCOUNT", "12345678"): "confirmed"}),
    ("Pay 12-34-56 12345678", {("ACCOUNT", "12-34-56 12345678"): "confirmed"}),
    ("IBAN GB82 WEST 1234 5698 7654 32", {("IBAN", "GB82 WEST 1234 5698 7654 32"): "confirmed"}),
    ("UTR: 12345 67890", {("TAX_ID", "12345 67890"): "confirmed"}),
    ("07700 900123", {("PHONE", "07700 900123"): "confirmed"}),
    ("+44 7700 900123", {("PHONE", "+44 7700 900123"): "confirmed"}),
    ("Tel: 020 7946 0123", {("PHONE", "020 7946 0123"): "confirmed"}),
    ("(01632) 960123", {("PHONE", "(01632) 960123"): "suspected"}),
    ("Call 0800 123 4567 or 0345 123 4567", {}),
    ("Flat 4, 12 Baker Street, London NW1 6XE", {("ADDRESS", "Flat 4, 12 Baker Street, London NW1 6XE"): "confirmed"}),
    ("SW1A 1AA", {("ADDRESS", "SW1A 1AA"): "suspected"}),
    ("Registration AB12 CDE", {("VEHICLE", "AB12 CDE"): "confirmed"}),
    ("Mr James O'Connor-Smith", {("PERSON", "James O'Connor-Smith"): "confirmed"}),
    ("Company number 01234567", {("BUSINESS_NO", "01234567"): "confirmed"}),
    ("Meeting on 12-03-24 at 10:00", {}),
])
def test_identifiers(text, expected):
    assert found(text) == expected


@pytest.mark.parametrize("fact, key", [
    ("Experian score is 742", ("CREDIT_SCORE", "742")),
    ("Mortgage balance: £182,000", ("LOAN", "£182,000")),
    ("She missed 3 payments", ("DELINQUENCY", "missed 3 payments")),
    ("A county court judgment was recorded", ("DELINQUENCY", "county court judgment")),
    ("Annual salary £42k", ("INCOME", "£42k")),
    ("Entered an IVA last year", ("DEBT_RELIEF", "IVA")),
    ("History of depression", ("HEALTH", "depression")),
    ("Trade union member", ("SENSITIVE", "Trade union member")),
])
def test_facts_need_a_person(fact, key):
    assert found(fact) == {key: "suspected"}
    assert found(f"Name: Emma Clarke\n{fact}")[key] == "confirmed"


@pytest.mark.parametrize("text", [
    "Loans from £1,000 up to £25,000. Representative APR 6.1%",
    "Applicants need a credit score above 700",
    "Our savings account pays 4.5% interest",
    "Free delivery on orders over £50",
])
def test_general_text_is_not_personal(text):
    assert found(text) == {}


def test_nhs_checksum():
    assert nhs_checksum("9434765919") and not nhs_checksum("9434765918")
