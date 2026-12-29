"""Values that used to be missed in English documents. All names and numbers are made up."""
import time

import pytest

from finpii import Scanner, scan


def values(text, country, kind):
    return {e.text for e in scan(text, country=country).entities if e.type == kind}


@pytest.mark.parametrize("country, kind, text, value", [
    ("us", "PERSON", "The policy is issued to Misty Burks, the owner of the car.", "Misty Burks"),
    ("us", "PERSON", "I, Colleen Brethen, reviewed the file.", "Colleen Brethen"),
    ("us", "PERSON", "Sheila can be reached at the office.", "Sheila"),
    ("us", "PERSON", "Your last name is Galdamez.", "Galdamez"),
    ("uk", "PERSON", "Mister Perver Calignano will attend.", "Perver Calignano"),
    ("uk", "PERSON", "Applicant Name: Metok Langfeldt", "Metok Langfeldt"),
    ("sg", "PERSON", '09:15 Yotham: "Hey team"', "Yotham"),
    ("uk", "EMAIL", "Write to jörg.weiß@example.com today", "jörg.weiß@example.com"),
    ("uk", "PHONE", "or by calling 021 5061329 today", "021 5061329"),
    ("sg", "PHONE", "Phone Number: +65.94-805.7660", "+65.94-805.7660"),
    ("us", "ACCOUNT", "The account number for this transfer is C98231657.", "C98231657"),
    ("us", "ACCOUNT", "Account Number: NL28 ABNA 0417 2956 65", "NL28 ABNA 0417 2956 65"),
    ("us", "BUSINESS_NO", "The company's tax id is 37-1243567.", "37-1243567"),
    ("us", "ADDRESS", "resides at 114 Keystone Place 203.", "114 Keystone Place 203"),
    ("uk", "ADDRESS", "Meet at Pitt Lane 238 on Monday", "Pitt Lane 238"),
    ("uk", "DRIVER_LICENSE", "driver's licence: WILSO.780027.W9.061", "WILSO.780027.W9.061"),
    ("sg", "ADDRESS", "Our office is at 76 Lorong 8 Toa Payoh today", "76 Lorong 8 Toa Payoh"),
    ("sg", "DRIVER_LICENSE", "Driver's licence: R2AN32SJ1U", "R2AN32SJ1U"),
])
def test_found(country, kind, text, value):
    assert any(value in v for v in values(text, country, kind)), scan(text, country=country).entities


@pytest.mark.parametrize("country", ["us", "uk", "sg"])
@pytest.mark.parametrize("text", [
    "Dear Claimant,\n\nWe are writing to you.",
    "Payment Terms: To Be Determined",
    "The Morgan Stanley Bank report covers Virginia and May sales.",
    "Growth of +25.00 1000 points",
    "The meeting is on 2026-12-20 at 10:30.",
])
def test_not_personal(country, text):
    assert not scan(text, country=country).entities


@pytest.mark.parametrize("country", ["us", "uk", "sg"])
@pytest.mark.parametrize("seed", ["O'O'", "I, I, ", "Aaa Bbb ", "0 1 2-3.", "account number ", "Jalan Aaa 1 "])
def test_long_strange_input_is_fast(country, seed):
    began = time.process_time()
    Scanner(country, thorough=True).scan((seed * 40_000)[:40_000])
    assert time.process_time() - began < 5
