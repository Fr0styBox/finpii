"""영어 문서에 공통으로 쓰는 규칙. 싱가포르, 영국, 미국 규칙이 함께 쓴다."""
from __future__ import annotations

import re

from .common import SEP, always, common_rules, crypto_facts, digits, facts, valid_date
from .rules import Check, Context, Rule

_WORD = r"(?:(?:O['’]|D['’]|Mc|Mac)?[A-ZÀ-ÖØ-Þ][a-zß-öø-ÿ]+)(?:['’-](?:O['’]|Mc|Mac)?[A-ZÀ-ÖØ-Þ][a-zß-öø-ÿ]+)?"
_LINK = r"(?:bin|binte|bte|binti|s/o|d/o|a/l|a/p|de la|de|del|della|di|da|du|van der|van den|van|von|der|la|le|al|y)"
NAME = rf"(?:{_WORD}|[A-Z]\.)(?:[ ](?:{_LINK}[ ])?(?:{_WORD}|[A-Z]\.)){{1,4}}"
_CAPS_NAME = r"[A-Z][A-ZÀ-ÖØ-Þ'-]+(?:[ ](?:(?:BIN|BINTE|S/O|D/O)[ ])?[A-Z][A-ZÀ-ÖØ-Þ'-]*){1,4}"

_NOT_NAME = re.compile(
    r"\b(?:Customers?|Clients?|Sir|Madam|Valued|Team|All|Members?|Users?|Hiring|Manager|Support|Services?|Bank|Limited|Ltd|Pte|LLP|Plc|Inc|"
    r"Company|Account|Address|Email|Phone|Contact|Number|Date|Order|Total|Credit|Card|Street|Road|Office|Department|Insurance|Policy|"
    r"Colleagues?|Partners?|Applicants?|Guest|Sirs|Holder|Policyholders?|Shareholders?|Investors?|Committee|Community|Board|Stakeholders?|Attendees|Officer|Corporation|Enterprises|Exchange|Hospital|Shipping|Cent(?:er|re)|Associates|Message|Members|Students?|Employees?|Residents?|Subscribers?|Candidates?|Receiver|Corp|University|Unknown|None|Not|The|Please|Your|Our|Hello|Hi|Thank|Thanks|Yes|Security|Agent)\b", re.I)


_PLACE = re.compile(r"\b(?:Avenue|Lane|Drive|Square|Park|Hill|House|University|College|School|Hospital|Airport|Station|Church|Group|Holdings|Partners|Associates|Foundation|"
                    r"Trust|Fund|Corp|Corporation|Act|Agreement|Report|Award|Day|Bridge|Court|Hotel|City|County|Island|River)\b")


def person(reason: str, confirmed: bool = True) -> Check:
    def check(m: re.Match, c: Context):
        return None if _NOT_NAME.search(m.group("v")) else (confirmed, reason)
    return check


# 표지가 없어도 이름일 가능성을 알려 주는 흔한 이름과 싱가포르 화교 성씨. 의심으로만 쓴다.
_FIRST = frozenset("""James John Robert Michael William David Richard Joseph Thomas Charles Christopher Daniel Matthew Anthony Mark Donald Steven Paul Andrew 
Joshua Kenneth Kevin Brian George Timothy Ronald Edward Jason Jeffrey Ryan Jacob Gary Nicholas Eric Jonathan Stephen Larry Justin Scott 
Brandon Benjamin Samuel Gregory Alexander Patrick Frank Raymond Jack Dennis Jerry Tyler Aaron Jose Adam Nathan Henry Peter Zachary Kyle Noah 
Ethan Jeremy Oliver Harry Oscar Archie Leo Freddie Alfie Theo Arthur Simon Graham Ian Neil Stuart Colin Keith Martin Alan Craig Lee Darren 
Gareth Owen Rhys Callum Connor Liam Sean Euan Hamish Luke Philip Hugh Mary Patricia Jennifer Linda Elizabeth Barbara Susan Jessica Sarah 
Karen Lisa Nancy Betty Margaret Sandra Ashley Kimberly Emily Donna Michelle Carol Amanda Dorothy Melissa Deborah Stephanie Rebecca Sharon 
Laura Cynthia Kathleen Amy Angela Shirley Anna Brenda Pamela Emma Nicole Helen Samantha Katherine Christine Rachel Carolyn Janet Catherine 
Maria Heather Diane Ruth Julie Olivia Joyce Victoria Kelly Lauren Christina Joan Evelyn Julia Hannah Megan Alice Jacqueline Sophie Sophia 
Isabella Charlotte Amelia Isla Poppy Lily Ella Chloe Lucy Zoe Fiona Gemma Claire Louise Jane Tracey Nicola Eleanor Freya Imogen Niamh 
Siobhan Mohammed Muhammad Mohamed Ahmed Ali Omar Yusuf Ibrahim Hassan Fatima Aisha Zainab Siti Nur Priya Raj Rajesh Ravi Arjun Deepa Anita 
Bruce Willie Ralph Roy Eugene Russell Bobby Philip Johnny Bradley Wayne Billy Louis Phillip Albert Vincent Logan Randy Harold Carl Arthur Dylan Jesse Jordan Bryan Gabriel Joe Alan Juan 
Sara Janice Marie Grace Judy Theresa Beverly Denise Marilyn Amber Danielle Rose Brittany Diana Abigail Natalie Lori Alexis Tiffany Kayla Teresa Ann Gloria Doris Cheryl Kathryn Jean Sally Peggy Wendy Erin Holly 
Carlos Luis Miguel Javier Antonio Francisco Manuel Pedro Alejandro Diego Rafael Fernando Pablo Sergio Jorge Carmen Ana Lucia Sofia Elena Isabel Rosa Marta Pilar Cristina 
Marco Giuseppe Giovanni Luca Francesco Andrea Paolo Alessandro Stefano Roberto Giulia Chiara Francesca Paola Laura Hans Klaus Jürgen Wolfgang Peter Stefan Andreas Uwe Petra Ursula Monika Sabine Heike 
Jean Pierre Michel Philippe Nicolas Alain Jacques Marcel Claude Isabelle Nathalie Sylvie Lars Erik Anders Johan Karin Ingrid Astrid Sanjay Vijay Kumar Suresh Lakshmi Jia Wei Xin Hui Mei Ying Siew Kah""".split())
_SURNAME_FIRST = frozenset("Tan Lim Lee Ng Ong Wong Goh Chua Chan Koh Teo Ang Yeo Tay Ho Low Toh Sim Chong Chia Seah Quek Heng Cheong Foo Leong Neo Poh Soh Phua Wee".split())


def _bare(m: re.Match, c: Context):
    words = m.group().split()
    if re.search(r"(?<![\d,.$£€])\d{2,6}\s$", c.before(8)):
        return None  # '9842 John Isle'처럼 번지 뒤에 오면 길 이름이다
    if _NOT_NAME.search(m.group()) or _PLACE.search(m.group()) or m.group().isupper():
        return None
    if words[0] in _FIRST or words[0] in _SURNAME_FIRST and len(words) == 3:
        return False, "looks like a person's name"
    return None


MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_DOB = r"(?:date[\s_\\]*of[\s_\\]*birth|birth[\s_\\]?date|\bD\.?O\.?B\b\.?|\bborn(?:\son)?)[\"”*]{0,2}(?:\s(?:means|being)\s|\s?\(e\.g\.,?\s)?" + SEP


def _birth(m: re.Match, c: Context):
    g = m.groupdict()
    month = MONTHS[g["mon"][:3].lower()] if g.get("mon") else int(g["m"])
    y, day = int(g["y"]), int(g["d"])
    if not g.get("mon") and month > 12 >= day:
        month, day = day, month  # 미국식 월/일
    years = (y,) if y > 99 else (1900 + y, 2000 + y)
    if any(valid_date(v, month, day) for v in years):
        return True, "labelled as a date of birth"
    return None


_ID_VALUE = r"(?P<v>(?=[A-Za-z_/-]{0,10}\d)[A-Za-z\d][A-Za-z\d_/-]{3,30})"
_NO = r"[\s_]?(?:number|no\.?|id|code|ref(?:erence)?\.?|#)" + SEP
_GAP = r"[^\d\n.;£$]{0,25}?"
_DISEASE = (r"(?:(?:type [12] )?diabetes|cancer|(?:breast|lung|prostate|colon|skin|liver) cancer|hypertension|high blood pressure|depression|anxiety disorder|"
            r"schizophrenia|bipolar disorder|HIV|AIDS|epilepsy|asthma|dementia|alzheimer'?s(?: disease)?|parkinson'?s(?: disease)?|stroke|heart (?:disease|attack|failure)|"
            r"hepatitis(?: [ABC])?|tuberculosis|leukaemia|leukemia|kidney (?:disease|failure)|multiple sclerosis)")


def english_rules(currency: str, plain_number: str) -> tuple[Rule, ...]:
    """currency: 통화 기호나 코드의 정규식, plain_number: 뒤에 붙는 통화 코드."""
    unit = r"(?:\s?(?:k|m|bn|thousand|million|billion)\b)?"
    money = rf"(?:(?:{currency})\s?\d[\d,]{{0,18}}(?:\.\d{{1,2}})?{unit}|\d[\d,]{{0,18}}(?:\.\d{{1,2}})?{unit}\s?(?:{plain_number}))"

    def f(kind: str, reason: str, *patterns: str) -> list[Rule]:
        return facts("en", kind, reason, *patterns)

    return (
        *common_rules("en"),
        Rule("PERSON", re.compile(
            rf"(?i:(?<![A-Za-z])"
            rf"(?:(?<![A-Za-z] )name|(?:full|customer|client|cardholder|patient|first and last|legal|first|last|family|given|borrower|recipient|beneficiary)[ _]name|account holder|payer|beneficiary|payee|recipient|card ?holder|policy ?holder|"
            rf"insured|applicant|borrower|guarantor|contact person|ship to|deliver to|bill to|sold to|attn|sender|patient|employee|tenant|landlord)[\"'*]{{0,3}}\s?(?:is\s|[:=][*\"'\s]{{0,6}}))"
            rf"(?P<v>{NAME}|{_CAPS_NAME})(?![A-Za-z])"), person("labelled as a name"), 52),
        Rule("PERSON", re.compile(rf"(?i:(?<![A-Za-z])(?:first|last|family|given|middle)[ _]name)[\"'*]{{0,3}}\s?[:=][*\"'\s]{{0,6}}(?P<v>{_WORD})(?![A-Za-z])"), person("labelled as a name"), 51),
        Rule("PERSON", re.compile(rf"(?<![A-Za-z])(?:Mr|Mrs|Ms|Miss|Mdm|Madam|Dr|Prof|MR|MRS|MDM|DR)\.? (?P<v>{NAME}|{_CAPS_NAME}|{_WORD})(?![A-Za-z])"),
             person("name after a title"), 51),
        Rule("PERSON", re.compile(rf"(?:^|\n)[ \t]*(?:Dear|Hi|Hello) (?P<v>{NAME}|{_WORD})(?=[,!\n])"), person("name in a greeting"), 50),
        Rule("PERSON", re.compile(rf"(?i:my name is|i am|this is|i'm) (?P<v>{NAME})(?![A-Za-z])"), person("self-introduction"), 50),
        Rule("PERSON", re.compile(
            rf"(?<![A-Za-z])(?P<v>{NAME}|{_CAPS_NAME})(?=\s?[(,|]\s?(?:(?:NRIC|FIN|NINO|SSN|DOB|tel|email|mobile|HP)\b|\+\d{{2}}|[A-Za-z0-9._%+-]{{1,64}}@|[STFGM]\d{{7}}[A-Z]))"),
             person("name next to an identifier"), 49),

        Rule("PERSON", re.compile(
            rf"(?i:(?<![A-Za-z])(?:(?:requesting |authori[sz]ed )?user|(?:submitted|prepared|approved|reviewed|signed|authori[sz]ed|written|requested) by|representative|manager|director|supervisor|author|"
            rf"co-?borrower|spouse|witness|participant|member|agent|doctor|physician|nominee|trustee|executor|driver|traveller|traveler|passenger|emergency contact)[\"'*]{{0,3}}\s?[:=][*\"'\s]{{0,6}})"
            rf"(?P<v>{NAME}|{_CAPS_NAME})(?![A-Za-z])"), person("labelled as a person"), 51),
        # 회사 이름이 올 때도 많은 항목이라 의심으로만 둔다.
        Rule("PERSON", re.compile(
            rf"(?i:(?<![A-Za-z])(?:supplier|consignee|shipper|consignor|seller|buyer|lender|vendor|from|to|cc|contact|party|owner|receiver|debtor|creditor|notify party)[\"'*]{{0,3}}\s?[:=][*\"'\s]{{0,6}})"
            rf"(?P<v>{NAME})(?![A-Za-z])"), person("labelled as a person or company", False), 30),
        Rule("PERSON", re.compile(rf"(?i:<(?:[\w-]+:)?(?:(?:full|first|last|middle|given|family|customer|client|employee|holder|person|borrower|contact|account)[_-]?name|customer|client|employee|borrower)(?: [^<>\n]{{0,60}})?>)\s{{0,3}}(?P<v>{NAME})(?=\s{{0,3}}<)"), person("value of a name field"), 51),
        Rule("PERSON", re.compile(rf"(?i:<(?:[\w-]+:)?name>)\s{{0,3}}(?P<v>{NAME})(?=\s{{0,3}}<)"), person("value of a name field, may be a company or product", False), 30),
        Rule("PERSON", re.compile(rf"(?<![A-Za-z])(?P<v>{NAME})(?=,? (?:\([^()\n]{{1,30}}\),? )?(?:residing at|who resides|an individual|born (?:on|in)|aged? \d))"), person("described as an individual"), 51),
        Rule("PERSON", re.compile(rf"(?:[Bb]etween|BETWEEN|[Aa]nd|AND|[Bb]y)[\s:]{{1,4}}(?P<v>{NAME})(?=,? \((?:the |hereinafter|[\"“]))"), person("party to an agreement", False), 30),
        Rule("PERSON", re.compile(rf"(?i:(?:regards|sincerely|faithfully|thank you|thanks|respectfully|cheers|truly),?)[ \t]*\n\s{{0,4}}(?P<v>{NAME})(?=[ \t]*(?:\n|$))"), person("name in a signature"), 50),
        Rule("PERSON", re.compile(rf"(?<![A-Za-z]){_WORD}(?: (?:{_WORD}|[A-Z]\.)){{1,2}}(?![A-Za-z])"), _bare, 10),

        Rule("BIRTH_DATE", re.compile(_DOB + r"(?P<v>(?P<d>\d{1,2})\s?[-/. ]\s?(?P<m>\d{1,2})\s?[-/. ]\s?(?P<y>\d{4}|\d{2}))(?!\d)", re.I), _birth, 87),
        Rule("BIRTH_DATE", re.compile(_DOB + r"(?P<v>(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2}))(?!\d)", re.I), _birth, 87),
        Rule("BIRTH_DATE", re.compile(
            _DOB + r"(?P<v>(?P<d>\d{1,2})(?:st|nd|rd|th)?[\s-](?:of\s)?(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\.?,?[\s-](?P<y>\d{4}))(?!\d)", re.I), _birth, 87),
        Rule("BIRTH_DATE", re.compile(
            _DOB + r"(?P<v>(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\.?\s(?P<d>\d{1,2})(?:st|nd|rd|th)?,?\s(?P<y>\d{4}))(?!\d)", re.I), _birth, 87),

        Rule("SECRET", re.compile(
            r"(?<![A-Za-z])(?:password|passcode|passwd|PIN|OTP|one[- ]time (?:password|passcode|code)|verification code|security answer)(?: (?:number|code))?[\"'*]{0,3}(?:\s?[:=][\s\"'*]{0,4}|,? (?:which )?is )(?P<v>(?=[!-~]*\d)[!-~]{4,40}?)(?=[.,;\"']{0,2}(?:\s|$))", re.I),
             always("labelled as a password or code"), 92),
        Rule("SECRET", re.compile(
            r"(?<![A-Za-z])(?:(?:account|card)[\s_\\]*pin|accountPin|password|passcode)(?:[\s_\\]*(?:number|code))?" + SEP + r"(?P<v>(?=[!-~]*\d)[!-~]{4,40}?)(?=[.,;:\"')<|]{0,3}(?:\s|$|[<|]))", re.I),
             always("labelled as a password or PIN"), 91),
        Rule("ACCOUNT", re.compile(r"(?:\bBBAN\b|\bIBAN\b|account[\s_]?(?:number|no\.?|#))(?:\s?\([A-Za-z ]{2,20}\))?" + SEP + r"(?P<v>[A-Z]{4}\d{8,20})(?![A-Za-z\d])"), always("labelled as a bank account number"), 90),
        Rule("ACCOUNT", re.compile(r"(?<![A-Za-z\d])[A-Z]{4}\d{14}(?![A-Za-z\d])"), lambda m, c: (False, "bank code followed by 14 digits, like a UK account number"), 60),
        Rule("ACCESS_CODE", re.compile(r"(?:gate|door|entry|lobby|building|key ?safe|lock ?box|entrance) (?:access )?(?:code|pin)(?:\s?[:=]\s?| is )(?P<v>[#*]?\d[\d#*]{2,11})", re.I),
             always("labelled as a door or gate code"), 93),
        Rule("INSURANCE", re.compile(rf"(?:insurance\s)?policy{_NO}{_ID_VALUE}", re.I), always("labelled as an insurance policy number"), 93),
        Rule("CUSTOMER_ID", re.compile(rf"(?<![A-Za-z])(?:(?:customer|client|member|membership|user|loyalty){_NO}|UID\s?[:=#]?\s?|account id\s?[:=]?\s?){_ID_VALUE}", re.I),
             always("labelled as a customer or member number"), 93),
        Rule("EMPLOYEE_ID", re.compile(rf"(?:staff|employee|payroll){_NO}{_ID_VALUE}", re.I), always("labelled as a staff number"), 93),
        Rule("ORDER_NO", re.compile(rf"(?<![A-Za-z])(?:order|invoice|booking|receipt){_NO}{_ID_VALUE}", re.I), always("labelled as an order number"), 93),
        Rule("TRACKING_NO", re.compile(rf"(?:tracking|parcel|consignment|waybill|shipment){_NO}{_ID_VALUE}", re.I), always("labelled as a tracking number"), 93),

        *crypto_facts("en"),
        *f("CREDIT_SCORE", "credit score value",
           r"(?:credit (?:score|rating)|FICO(?: (?:score )?(?:8|9|10)(?!\d))?(?: score)?|VantageScore(?: [34]\.0)?|(?:experian|equifax|transunion|clearscore|credit bureau|CBS) (?:credit )?(?:score|rating))" + _GAP + r"(?P<v>\d{3,4})(?!\d|[.,]\d)"),
        *f("LOAN", "loan or debt amount",
           rf"(?:mortgage|(?:home|personal|car|student|renovation|business) loan|loan|overdraft|outstanding (?:balance|debt|amount)|debts?|owes?|card balance){_GAP}(?P<v>{money})"),
        *f("DELINQUENCY", "arrears or default",
           r"(?P<v>\d{1,3} (?:days|months|weeks) (?:overdue|past due|late|in arrears))",
           r"(?P<v>missed \d{1,2} (?:\w+ )?(?:re)?payments?)",
           rf"arrears{_GAP}(?P<v>{money})",
           r"(?P<v>charged off|sent to collections|in foreclosure|defaulted on (?:\w+ ){0,3}(?:loan|mortgage|payment|card|debt)|county court judge?ment|\bCCJs?\b)"),
        *f("INCOME", "income amount",
           rf"(?:salary|(?:annual|monthly|gross|net|household|yearly) (?:income|pay|salary)|income|wages?|bonus|take-home pay|commission){_GAP}(?P<v>{money})"),
        *f("ASSET", "asset or balance amount",
           rf"(?:account balance|available balance|savings|net worth|401\(k\)(?: balance)?|(?:Roth )?IRA(?: balance)?|brokerage account|portfolio(?: value)?|investments?|holdings|CPF balance|pension(?: pot)?|deposit balance){_GAP}(?P<v>{money})"),
        *f("DEBT_RELIEF", "bankruptcy or debt arrangement",
           r"(?P<v>(?:declared|undischarged|adjudged|made) bankrupt|(?:filed (?:for )?)?chapter (?:7|11|13)(?: bankruptcy)?|filed (?:for )?bankruptcy|bankruptcy (?:order|application|petition)|individual voluntary arrangement|debt relief order|debt management plan|debt repayment scheme|(?-i:\bIVA\b))"),
        *f("INSURANCE", "insurance amount",
           rf"(?:insurance (?:claim|payout|premium)|claim (?:amount|payout)|sum assured|premium){_GAP}(?P<v>{money})"),
        *f("HEALTH", "medical condition",
           rf"(?:diagnosed with|suffer(?:s|ing|ed) from|treat(?:ed|ment) for|history of|living with|medical condition\s?[:=]?|diagnosis\s?[:=]?)\s(?:\w+ )?(?P<v>{_DISEASE})"),
        *f("SENSITIVE", "special category information",
           r"(?P<v>(?:trade )?union member(?:ship)?|criminal (?:record|conviction)s?|convicted of (?:\w+ ?){1,3})"),
        *f("JOB", "employment information",
           r"(?:employer|occupation|job title|employed (?:by|at)|works (?:at|for))(?:\s?[:=]\s?| is | )(?P<v>(?-i:[A-Z][\w&'-]*(?: [A-Z][\w&'-]*){0,4}))"),
    )


def labelled(pattern: str, chars: int = 30):
    """앞쪽 chars 글자 안에 항목 이름이 있는지 보는 함수를 만든다."""
    compiled = re.compile(pattern, re.I)
    return lambda c: compiled.search(c.before(chars))


__all__ = ["always", "digits", "english_rules", "labelled"]
