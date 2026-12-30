"""Rules and check functions shared by several countries: cards, email, network addresses, crypto."""
from __future__ import annotations

import hashlib
import ipaddress
import re
from datetime import date

from .rules import Check, Context, Rule

# Between a label and its value. Accepts 'ID: 1', 'id is 1', '**ID:** 1', '"id": "1"', 'ID (1)' and the like.
SEP = r"""[\s"'*:=(>|,\\]{0,6}(?:(?:which\s)?(?:is|was|of)\s["'*(]{0,3})?"""
NUM_L, NUM_R = r"(?<![\dA-Za-z])(?<!\d-)", r"(?![\dA-Za-z])(?!-\d)"


def digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def valid_date(y: int, m: int, d: int) -> bool:
    try:
        return date(1890, 1, 1) <= date(y, m, d) <= date.today()
    except ValueError:
        return False


# A word of a recovery phrase. The words left out are not in the BIP-39 list, so 'please use the link from your e-mail' does not match.
_SEED = r"(?!(?:the|and|your|from|for|with|please|our|are|was|not|but|their|them|those|which|has|its|into)\b)[a-z]{3,8}"


def always(reason: str) -> Check:
    return lambda m, c: (True, reason)


def named(check: Check) -> Check:
    """Use a check only when a person is identified in the same sentence. For words that are common in general text."""
    return lambda m, c: check(m, c) if c.person_in_sentence() else None


def birth_check(reason: str) -> Check:
    """Check that the y, m and d groups form a real date in the past."""
    def check(m: re.Match, c: Context):
        y, mo, d = (int(m.group(g)) for g in "ymd")
        years = (y,) if y > 99 else (1900 + y, 2000 + y)
        return (True, reason) if any(valid_date(v, mo, d) for v in years) else None
    return check


# ── Check digits ────────────────────────────────────────

def luhn(d: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(d)):
        n = int(c) * (1 + i % 2)
        total += n - 9 * (n > 9)
    return total % 10 == 0


def iban_checksum(iban: str) -> bool:
    s = re.sub(r"\s", "", iban).upper()
    return int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1


_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_XRP = "rpshnaf39wBUDNEGHJKLM4PQRST7VWXYZ2bcdeCg65jkm8oFqi1tuvAxyz"


def base58_decode(s: str, alphabet: str = _B58) -> bytes | None:
    n = 0
    for c in s:
        i = alphabet.find(c)
        if i < 0:
            return None
        n = n * 58 + i
    zeros = len(s) - len(s.lstrip(alphabet[0]))
    return b"\0" * zeros + n.to_bytes((n.bit_length() + 7) // 8, "big")


def base58check(s: str, alphabet: str = _B58) -> bytes | None:
    raw = base58_decode(s, alphabet)
    if raw is None or len(raw) < 5:
        return None
    body, check = raw[:-4], raw[-4:]
    return body if hashlib.sha256(hashlib.sha256(body).digest()).digest()[:4] == check else None


def bech32_valid(address: str) -> bool:
    """Checksum of a Bitcoin SegWit address (BIP-173, BIP-350)."""
    if address.lower() != address and address.upper() != address:
        return False
    hrp, _, data = address.lower().rpartition("1")
    alphabet = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
    if not hrp or len(data) < 7 or any(c not in alphabet for c in data):
        return False
    values = [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp] + [alphabet.index(c) for c in data]
    chk = 1
    for v in values:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i, g in enumerate((0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)):
            chk ^= g if top >> i & 1 else 0
    return chk == (1 if data[0] == "q" else 0x2BC830A3)


# ── Rules ───────────────────────────────────────────────

_NEAR_CARD = re.compile(r"카드|card|visa|amex|\d{4}[ -]?\d{4}[ -]?\d{4}", re.I)
_CARD_LABEL = re.compile(r"(?:카드(?:\s?번호)?(?:은|는)?|card(?:\s?(?:number|no\.?))?(?:\s?is)?)\s?[:]?\s?$", re.I)


def common_rules(lang: str) -> tuple[Rule, ...]:
    def t(ko: str, en: str) -> str:
        return ko if lang == "ko" else en

    def card(m: re.Match, c: Context):
        d = digits(m.group())
        keyword = re.search(r"카드|card", c.before(25) + c.after(10), re.I)
        grouped = re.search(r"[ -]", m.group())
        if luhn(d) and (keyword or grouped):
            return True, t("카드 번호 체계와 검증번호가 맞음", "card number format and check digit match")
        if _CARD_LABEL.search(c.before(20)):
            return True, t("카드 항목의 값 (검증번호는 불일치)", "labelled as a card number (check digit does not match)")
        if keyword or grouped:
            return False, t("카드번호 형식이지만 검증번호가 불일치", "looks like a card number but the check digit does not match")
        return (False, t("카드 번호 체계와 검증번호가 맞지만 항목 이름이 없음", "card number format and check digit match, but there is no label")) if luhn(d) else None

    def ipv6(m: re.Match, c: Context):
        try:
            ipaddress.IPv6Address(m.group())
        except ValueError:
            return None
        return True, t("IPv6 형식", "IPv6 format")

    def ip(m: re.Match, c: Context):
        if any(int(p) > 255 for p in m.group().split(".")) or re.search(r"버전|version|\bv$", c.before(12), re.I):
            return None
        return True, t("IPv4 형식", "IPv4 format")

    def iban(m: re.Match, c: Context):
        if not 15 <= len(re.sub(r"\s", "", m.group())) <= 34:
            return None
        if iban_checksum(m.group()):
            return True, t("IBAN 검증번호가 맞음", "IBAN check digits match")
        return (False, t("IBAN 형식이지만 검증번호가 불일치", "looks like an IBAN but the check digits do not match")) \
            if re.search(r"iban", c.before(20), re.I) else None

    wallet_ok = t("지갑 주소 형식과 검증값이 맞음", "wallet address format and checksum match")
    contract = re.compile(r"컨트랙트|계약\s?주소|토큰\s?주소|contract|token\s?address", re.I)

    def base58_wallet(m: re.Match, c: Context):
        s = m.group()
        body = base58check(s, _B58_XRP if s[0] == "r" else _B58)
        versions = {"1": 0x00, "3": 0x05, "T": 0x41, "r": 0x00}
        if body is None or len(body) != 21 or body[0] != versions[s[0]] or contract.search(c.before(25)):
            return None
        return True, wallet_ok

    def segwit(m: re.Match, c: Context):
        return (True, wallet_ok) if bech32_valid(m.group()) else None

    def evm(m: re.Match, c: Context):
        if contract.search(c.before(25)):
            return None
        return True, t("이더리움 계열 지갑 주소 형식", "Ethereum-style address format")

    def solana(m: re.Match, c: Context):
        raw = base58_decode(m.group("v"))
        return (True, t("지갑 주소 항목의 값", "labelled as a wallet address")) if raw and len(raw) == 32 else None

    def wif(m: re.Match, c: Context):
        body = base58check(m.group())
        ok = body is not None and body[0] == 0x80 and len(body) in (33, 34)
        return (True, t("비트코인 개인키 형식과 검증값이 맞음", "Bitcoin private key format and checksum match")) if ok else None

    word_l, word_r = r"(?<![A-Za-z\d])", r"(?![A-Za-z\d])"
    b58 = "[1-9A-HJ-NP-Za-km-z]"
    secret = always(t("비밀번호·인증키 항목의 값", "labelled as a password or key"))
    return (
        Rule("CARD", re.compile(
            rf"{NUM_L}(?:[2-69]\d{{3}}([ -]?)\d{{4}}\1\d{{4}}\1\d{{4}}|3[47]\d{{2}}([ -]?)\d{{6}}\2\d{{5}}|3[068]\d{{2}}([ -]?)\d{{6}}\3\d{{4}}){NUM_R}"), card, 90),
        # The whole number when it has 17 to 19 digits, or when it runs over two lines. Only with a label and a matching check digit.
        Rule("CARD", re.compile(r"(?:카드\s?번호|card[\s_]?(?:number|no\.?|#))(?:은|는)?" + SEP + r"(?P<v>\d(?:[ -]?\d){16,18}|(?:\d{4}[ -]?){1,3}\r?\n[ ]?(?:\d{4}[ -]?){0,2}\d{4})(?![\dA-Za-z])", re.I),
             lambda m, c: (True, t("카드 항목의 값", "labelled as a card number")) if len(digits(m.group("v"))) in (16, 17, 18, 19) and luhn(digits(m.group("v"))) else None, 91),
        Rule("CARD_SECRET", re.compile(r"(?:\b(?:CVC|CVV)2?\b|보안코드|security[\s_\\]*code)\s?(?:번호|\(CV[CV]\))?" + SEP + r"(?P<v>\d{3,4})(?!\d)", re.I),
             always(t("카드 보안코드 항목의 값", "labelled as a card security code")), 86),
        Rule("CARD_SECRET", re.compile(r"(?:유효\s?기간|(?:card\s)?expir(?:y|es|ation)(?:\s?date)?|valid\s?(?:thru|until))" + SEP + r"(?P<v>(?:0[1-9]|1[0-2])\s?/\s?(?:20)?\d{2})(?!\s?/|\d)", re.I),
             always(t("카드 유효기간 항목의 값", "labelled as a card expiry date")), 86),
        Rule("CARD_SECRET", re.compile(r"(?<![A-Za-z])exp(?:iry|\.)?(?:\sdate)?\s?[:=]?\s?(?P<v>(?:0[1-9]|1[0-2])\s?/\s?(?:20)?\d{2})(?!\s?/|\d)", re.I),
             lambda m, c: (True, t("카드번호 옆의 유효기간", "expiry date next to a card number")) if _NEAR_CARD.search(c.before(60)) else None, 86),
        Rule("EMAIL", re.compile(r"(?<![\w.+-])[A-Za-z0-9À-ÖØ-öø-ſ][A-Za-z0-9À-ÖØ-öø-ſ._%+'-]{0,63}(?:@|%40)(?![\w.-]{1,40}\.(?:png|jpe?g|gif|svg|webp|avif|ico|css|js|woff2?|pdf|zip|gz|tar|docx?|xlsx?|pptx?|hwpx?|txt|csv|json|xml|md|mp[34])(?![\w.-]))(?:[A-Za-z0-9_-]{1,63}\.){1,5}[A-Za-z]{2,24}(?![A-Za-z])"),
             always(t("이메일 형식", "email format")), 95),
        Rule("IP", re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?!\d|\.\d)"), ip, 70),
        Rule("IP", re.compile(r"(?<![\w:.])(?=[\da-fA-F:]{0,39}[\da-fA-F])(?:[\da-fA-F]{1,4}:){7}[\da-fA-F]{1,4}(?![\w:])"), ipv6, 71),
        Rule("IP", re.compile(r"(?<![\w:.])(?:[\da-fA-F]{1,4}:){1,6}:(?:[\da-fA-F]{1,4}(?::[\da-fA-F]{1,4}){0,5})?(?![\w:])"), ipv6, 71),
        Rule("CARD", re.compile(r"(?:(?:credit|debit)[\s_\\]*card|card)[\s_\\]*(?:number|no\.?|#)" + SEP + r"(?P<v>\d(?:[ -]?\d){11,18})(?![\dA-Za-z])", re.I),
             always(t("카드 항목의 값", "labelled as a card number")), 89),
        Rule("MAC", re.compile(r"(?<![0-9A-Fa-f:-])[0-9A-Fa-f]{2}(?:([:-])[0-9A-Fa-f]{2})(?:\1[0-9A-Fa-f]{2}){4}(?![0-9A-Fa-f:-])"),
             always(t("MAC 주소 형식", "MAC address format")), 70),
        Rule("IBAN", re.compile(rf"{word_l}[A-Z]{{2}}\d{{2}}(?:\s?[A-Z\d]{{4}}){{2,7}}(?:\s?[A-Z\d]{{1,3}})?{word_r}"), iban, 91),

        Rule("WALLET", re.compile(rf"{word_l}[13Tr]{b58}{{24,34}}{word_r}"), base58_wallet, 96),
        Rule("WALLET", re.compile(rf"{word_l}(?:bc1[a-z\d]{{11,71}}|BC1[A-Z\d]{{11,71}}){word_r}"), segwit, 96),
        Rule("WALLET", re.compile(rf"{word_l}0x[\da-fA-F]{{40}}{word_r}"), evm, 96),
        Rule("WALLET", re.compile(
            rf"(?:지갑\s?주소|(?:입금|출금|송금|수신|받는)\s?주소|솔라나|(?:wallet|deposit|withdrawal|solana)(?:\s?address)?|\bSOL\b)[^\n\w]{{0,4}}(?:은|는|is)?\s?(?P<v>{b58}{{32,44}}){word_r}", re.I), solana, 94),
        Rule("WALLET_TAG", re.compile(
            r"(?:데스티네이션\s?태그|destination\s?tag|(?:XRP|리플|XLM|EOS)\s?(?:태그|메모|tag|memo))\s?(?:은|는|is)?\s?[:=]?\s?(?P<v>\d{3,12})(?!\d)", re.I),
             always(t("가상자산 입금 태그 항목의 값", "labelled as a deposit tag")), 92),
        Rule("WALLET_SECRET", re.compile(rf"{word_l}[5KL]{b58}{{50,51}}{word_r}"), wif, 99),
        Rule("WALLET_SECRET", re.compile(
            rf"(?:개인\s?키|프라이빗\s?키|비밀\s?키|(?:private|secret)[\s_-]?key)[\"']?\s?(?:은|는|is)?\s?[:=]?\s?[\"']?(?P<v>(?:0x)?[\da-fA-F]{{64}}|{b58}{{86,88}}){word_r}", re.I),
             always(t("개인키 항목의 값", "labelled as a private key")), 99),
        Rule("WALLET_SECRET", re.compile(
            r"(?:니모닉|시드\s?(?:문구|구문|단어)|복구\s?(?:문구|구문|단어)|(?:seed|recovery|mnemonic|secret|backup)[\s_-]?(?:phrase|words?)|\b(?:seed|mnemonic|recovery)\b)[^\n]{0,12}?[:\s]\s?[\"']?"
            rf"(?P<v>(?-i:(?:1[.)]\s?)?{_SEED}(?:(?:[ ,]{{1,2}}|,?[ ]?\r?\n[ ]?)(?:\d{{1,2}}[.)]\s?)?{_SEED}){{11,23}}))(?![A-Za-z])", re.I),
             always(t("지갑 복구 문구 항목의 값", "labelled as a wallet recovery phrase")), 99),
        Rule("TXID", re.compile(
            rf"(?:TX\s?ID|TX\s?Hash|트랜잭션\s?(?:ID|해시)?|거래\s?해시|transaction\s?(?:id|hash))\s?(?:은|는|is)?\s?[:=]?\s?(?P<v>(?:0x)?[\da-fA-F]{{64}}){word_r}", re.I),
             always(t("거래 해시 항목의 값", "labelled as a transaction hash")), 97),
        Rule("SECRET", re.compile(r"(?:(?:API|access|secret)[ _-]?(?:key|secret|token)|(?:OTP|2FA)\s?(?:시크릿|복구\s?(?:키|코드)|secret|backup\s?code))(?:은|는)?" + SEP + r"(?P<v>(?=[A-Za-z+/=_.-]{0,40}\d)[A-Za-z\d+/=_-][A-Za-z\d+/=_.-]{10,126}[A-Za-z\d+/=_-])", re.I), secret, 92),
        Rule("SECRET", re.compile(rf"{word_l}(?:AKIA[A-Z\d]{{16}}|gh[pousr]_[A-Za-z\d]{{36}}|sk_live_[A-Za-z\d]{{20,64}}){word_r}"),
             always(t("알려진 접근키 형식", "known access key format")), 96),
    )


# ── Facts that matter only when tied to a person ────────

# Once one of these types is confirmed, nearby credit or health facts are treated as being about that person.
IDENTITY = {"RRN", "FRN", "PASSPORT", "DRIVER_LICENSE", "PERSON", "PHONE", "EMAIL", "ACCOUNT", "CARD", "CUSTOMER_ID",
            "BIRTH_DATE", "CI", "CUSTOMS_ID", "NRIC", "CPF_NO", "SSN", "ITIN", "HEALTH_ID", "NINO", "NHS_NO", "TAX_ID", "IBAN", "WALLET"}

_GENERAL = {
    "ko": (re.compile(r"\s*(?:점|등급|원|회|%)?\s*(?:이상|이하|미만|초과|까지|부터|이내|한도|대상|만점|에서\s?\d[\d,]*\s?점?\s?(?:사이|까지|범위))"),
           re.compile(r"(?:최대|최소|최저|최고|평균|상품|예시|기준)[^\n.]{0,8}$")),
    "en": (re.compile(r"\s*(?:or (?:more|less|above|below|higher|lower|over|under)|and (?:above|below|over)|minimum|maximum|limit|\+)", re.I),
           re.compile(r"(?:up to|at least|at most|above|below|over|under|minimum|maximum|average|typical|from|exceed\w*|less than|more than|between|e\.g\.|example)[^\n.]{0,24}$", re.I)),
}

# Words that make a condition clearly part of a product description: (after the value, before it in the same sentence)
_PRODUCT = {
    "ko": (re.compile(r"\s*(?:점|등급|원|회|%)?\s*(?:이상|이하|미만|초과|이내)(?:인|이신|의)?\s*(?:(?:고객|회원|개인|직장인|근로자|사업자|신청자|분|자)\s?(?:님)?(?:들)?(?:을|를)?\s?(?:대상|전용|만(?![가-힣])|에게만|에\s?한[해하])|대상(?!자))"),
           re.compile(r"(?<![가-힣])(?:이|해당|본|위|동|안내|추천)\s?(?:[가-힣]{2,6}\s?)?상품(?:은|의\s?(?:경우|대상|조건|한도))")),
    "en": (re.compile(r"(?!)"),
           re.compile(r"\bthis (?:\w+ )?(?:product|offer|scheme)\b|\b(?:customers|applicants|borrowers|anyone) (?:with|who have|whose|earning)\b", re.I)),
}


def _product_terms(lang: str, c: Context) -> bool:
    """Is it a condition in a product description, in a sentence that names nobody? If unsure, the answer is no."""
    after, before = _PRODUCT[lang]
    if c.identity_in_sentence():
        return False
    return bool(after.match(c.after(30)) or before.search(c.text, c.sentence()[0], c.start))


def fact(lang: str, reason: str) -> Check:
    """Check that a credit or health fact is about a specific person. General statements such as product terms are dropped."""
    after, before = _GENERAL[lang]
    general_note, linked_note, unlinked_note = (
        ("일반 조건일 수 있음", "가까이에 개인을 식별하는 정보가 있음", "누구의 정보인지 불분명") if lang == "ko" else
        ("may be a general condition", "a person is identified nearby", "unclear whose information this is"))

    def check(m: re.Match, c: Context):
        linked = c.near_identity()
        # Also look at words between the label and the value, such as '최대' (up to) or 'above'.
        if after.match(c.after(14)) or before.search(c.text[max(0, m.start() - 24):c.start]):
            return (False, f"{reason}, {general_note}") if linked and not _product_terms(lang, c) else None
        return (True, f"{reason}, {linked_note}") if linked else (False, f"{reason}, {unlinked_note}")
    return check


def facts(lang: str, kind: str, reason: str, *patterns: str) -> list[Rule]:
    return [Rule(kind, re.compile(p, re.I), fact(lang, reason), 40, needs_identity=True) for p in patterns]


_COIN = (r"(?:BTC|ETH|XRP|SOL|USDT|USDC|TRX|DOGE|ADA|BNB|DOT|AVAX|LINK|MATIC|LTC|BCH|"
         r"비트코인|이더리움|리플|솔라나|테더|bitcoins?|ether(?:eum)?)(?![A-Za-z])")
_AMOUNT = r"\d[\d,]{0,14}(?:\.\d{1,18})?"


def crypto_facts(lang: str) -> list[Rule]:
    reason = "가상자산 보유·거래 수량" if lang == "ko" else "crypto holding or trade amount"
    verb = r"(?:보유|잔고|잔액|입금|출금|매수|매도|holds?|holding|owns?|balance|deposit(?:ed)?|with(?:drew|drawn|drawal)|bought|sold)"
    return facts(lang, "CRYPTO_ASSET", reason,
                 rf"{verb}[^\d\n.;]{{0,20}}(?P<v>{_AMOUNT}\s?{_COIN})",
                 rf"(?<![\d.,])(?P<v>{_AMOUNT}\s?{_COIN})\s?(?:을|를)?\s?(?:보유|입금|출금|매수|매도|잔고|deposited|withdrawn|bought|sold)",
                 rf"{_COIN}\s?(?:보유량|보유\s?수량|잔고|잔액|balance|holdings?)[^\d\n.;]{{0,8}}(?P<v>{_AMOUNT}(?:\s?개)?)")
