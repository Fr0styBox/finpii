"""Addresses and keys are public test values from the Bitcoin Core, BIP, ERC-55, XRPL, TRON and Solana documentation."""
import pytest

from finpii import Status, scan
from finpii.common import base58check, bech32_valid, iban_checksum

BTC = "1FsSia9rv4NeEwvJ2GvXrX7LyxYspbN2mo"
WALLETS = [
    BTC, "36j4NfKv6Akva9amjWrLG6MuSQym1GuEmm", "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4",
    "bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0", "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed",
    "TNPeeaaFB7K9cmo4uQpcU32zGK8G1NYqeL", "rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh",
]


def found(text, **kw):
    return {(e.type, e.text): e.status.value for e in scan(text, **kw).entities}


@pytest.mark.parametrize("country", ["kr", "sg", "uk", "us"])
@pytest.mark.parametrize("address", WALLETS)
def test_wallet_addresses(address, country):
    assert found(f"출금 {address} 완료", country=country) == {("WALLET", address): "confirmed"}


@pytest.mark.parametrize("address", [w for w in WALLETS if not w.startswith("0x")])
def test_one_changed_character_is_not_an_address(address):
    changed = address[:-1] + ("q" if address[-1] != "q" else "p")
    assert ("WALLET", changed) not in found(changed)


def test_solana_needs_a_label_because_it_has_no_checksum():
    a = "Ed25519SigVerify111111111111111111111111111"
    assert found(f"입금 주소: {a}") == {("WALLET", a): "confirmed"}
    assert found(a) == {}


def test_contract_address_is_not_a_personal_wallet():
    assert found(f"토큰 컨트랙트 주소 {WALLETS[4]}") == {}


@pytest.mark.parametrize("text, value", [
    ("5JuW2AMDYu4xVwRG9DZW18VbzQrGcd5RCgb99sS6ehJsNQXu5b9", None),
    ("L5nJeqKmpHp4P7F8ZYyjwc5a7P4d8EabuGAzfGJk7yC1BJyzNaEd", None),
    ("개인키: 8f8943bf956de595665c38ffff23827e17c10cdc1c27a028caae6c9810626198", "8f8943bf956de595665c38ffff23827e17c10cdc1c27a028caae6c9810626198"),
    ("시드 문구는 다음과 같습니다: " + "abandon " * 11 + "about", "abandon " * 11 + "about"),
    ("Recovery phrase: " + "abandon " * 11 + "about", "abandon " * 11 + "about"),
])
def test_wallet_secrets(text, value):
    assert found(text) == {("WALLET_SECRET", value or text): "confirmed"}


def test_plain_hash_is_ignored_and_labelled_transaction_is_level_3():
    h = "8f8943bf956de595665c38ffff23827e17c10cdc1c27a028caae6c9810626198"
    assert found(f"sha256 {h}") == {}
    r = scan(f"TXID: {h}")
    assert (r.entities[0].type, r.level) == ("TXID", 3)


def test_exchange_statement():
    text = f"회원명: 박서연\nUID: 48213377\n보유 자산: 0.5231 BTC\n1.2 ETH 출금\n출금 주소: {BTC}\n리플 태그: 102938475\nOTP 시크릿: JBSWY3DPEHPK3PXP"
    assert found(text) == {
        ("PERSON", "박서연"): "confirmed", ("CUSTOMER_ID", "48213377"): "confirmed", ("CRYPTO_ASSET", "0.5231 BTC"): "confirmed",
        ("CRYPTO_ASSET", "1.2 ETH"): "confirmed", ("WALLET", BTC): "confirmed", ("WALLET_TAG", "102938475"): "confirmed",
        ("SECRET", "JBSWY3DPEHPK3PXP"): "confirmed"}


@pytest.mark.parametrize("text", ["1 BTC 가격은 1억원입니다", "비트코인 시세가 5% 올랐습니다", "최소 출금 수량은 0.001 BTC 이상입니다", "Minimum withdrawal is 0.001 BTC"])
def test_market_information_is_not_personal(text):
    assert found(text, country="uk" if text.isascii() else "kr") == {}


def test_checksums():
    assert base58check(BTC) and not base58check(BTC[:-1] + "p") and base58check("0OIl") is None
    assert bech32_valid(WALLETS[2]) and not bech32_valid(WALLETS[2][:-1] + "q") and not bech32_valid("bc1Qw508d6")
    assert iban_checksum("GB82WEST12345698765432") and not iban_checksum("GB82WEST12345698765431")
