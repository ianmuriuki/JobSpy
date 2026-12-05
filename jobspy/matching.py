from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any

CATEGORY_QUERIES: dict[str, tuple[str, ...]] = {
    "software_it": (
        '"software developer"',
        '"web developer"',
        '"application developer"',
        "programmer",
        '"IT officer"',
        "ICT officer",
    ),
    "technical_support": (
        '"IT support"',
        '"technical support"',
        "helpdesk",
        '"computer repair"',
        '"support technician"',
    ),
    "networking": (
        '"network technician"',
        '"network support"',
        "networking",
        "WiFi",
        "cabling",
        "installation technician",
    ),
    "field_data": (
        '"field agent"',
        '"field enumerator"',
        '"data collector"',
        "enumerator",
        '"field researcher"',
    ),
    "data_entry": ('"data entry"', '"data clerk"', '"records assistant"', "typist"),
    "administration": (
        '"administrative assistant"',
        '"office assistant"',
        "receptionist",
        "clerical",
        '"office administrator"',
    ),
    "customer_service": (
        '"customer service"',
        '"customer care"',
        '"call centre"',
        '"call center"',
        '"contact centre"',
    ),
    "sales_retail": (
        '"sales representative"',
        "salesperson",
        '"shop attendant"',
        "cashier",
        "merchandiser",
    ),
    "operations": (
        '"operations assistant"',
        '"business operations"',
        '"general assistant"',
        '"store assistant"',
    ),
    "logistics": (
        '"warehouse assistant"',
        '"logistics assistant"',
        "dispatch",
        '"inventory clerk"',
        "packer",
    ),
    "delivery": (
        '"delivery rider"',
        '"delivery driver"',
        "courier",
        '"motorcycle rider"',
    ),
    "freelance_remote": (
        "freelance",
        "contract",
        "remote",
        '"work from home"',
    ),
    "internships": (
        "intern",
        "internship",
        "apprentice",
        '"graduate trainee"',
        '"management trainee"',
    ),
    "entry_level": (
        '"entry level"',
        "trainee",
        "assistant",
        "junior",
        "no experience",
        '"general worker"',
        "helper",
        "cleaner",
    ),
}

CATEGORY_LABELS = {
    "software_it": "Software & IT",
    "technical_support": "Technical support & repair",
    "networking": "Networking & installation",
    "field_data": "Field work & data collection",
    "data_entry": "Data entry",
    "administration": "Administration & office",
    "customer_service": "Customer service & call centre",
    "sales_retail": "Sales & retail",
    "operations": "Business operations",
    "logistics": "Logistics & warehouse",
    "delivery": "Delivery & rider",
    "freelance_remote": "Freelance, contract & remote",
    "internships": "Internships & trainees",
    "entry_level": "Other entry-level",
}

CATEGORY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "internships",
        re.compile(
            r"\b(?:intern(?:ship)?s?|apprentice|trainee|graduate programme)\b", re.I
        ),
    ),
    (
        "software_it",
        re.compile(
            r"\b(?:software|web|application developer|application development|"
            r"application engineer|backend|back-end|frontend|front-end|"
            r"developer|programmer|programming|ICT|IT officer|database|data engineer|"
            r"system administrator)\b",
            re.I,
        ),
    ),
    (
        "networking",
        re.compile(
            r"\b(?:network|networking|Wi-?Fi|cabling|installation technician)\b", re.I
        ),
    ),
    (
        "technical_support",
        re.compile(
            r"\b(?:IT support|ICT support|technical support|help ?desk|computer repair|"
            r"support engineer|support technician|computer technician)\b",
            re.I,
        ),
    ),
    (
        "field_data",
        re.compile(
            r"\b(?:field agent|field enumerator|enumerator|data collector|"
            r"data collection|field researcher|survey assistant)\b",
            re.I,
        ),
    ),
    (
        "data_entry",
        re.compile(r"\b(?:data entry|data clerk|records assistant|typist)\b", re.I),
    ),
    (
        "administration",
        re.compile(
            r"\b(?:administrative assistant|office assistant|receptionist|"
            r"clerical|office administrator)\b",
            re.I,
        ),
    ),
    (
        "customer_service",
        re.compile(
            r"\b(?:customer service|customer care|customer support|call centre|call center|"
            r"contact centre|contact center)\b",
            re.I,
        ),
    ),
    (
        "sales_retail",
        re.compile(
            r"\b(?:sales (?:representative|rep)|salesperson|shop attendant|cashier|"
            r"retail assistant|merchandiser)\b",
            re.I,
        ),
    ),
    (
        "logistics",
        re.compile(
            r"\b(?:warehouse|logistics|dispatch|inventory clerk|storekeeper|packer)\b",
            re.I,
        ),
    ),
    (
        "delivery",
        re.compile(
            r"\b(?:delivery rider|delivery driver|courier|motorcycle rider)\b", re.I
        ),
    ),
    (
        "operations",
        re.compile(
            r"\b(?:operations (?:assistant|associate|officer|coordinator)|"
            r"business operations|general assistant|store assistant)\b",
            re.I,
        ),
    ),
    (
        "freelance_remote",
        re.compile(r"\b(?:freelance|contract(?:or| work| role)?|remote work)\b", re.I),
    ),
    (
        "entry_level",
        re.compile(
            r"\b(?:entry.level|junior|assistant|general worker|helper|cleaner|"
            r"casual worker|no experience required)\b",
            re.I,
        ),
    ),
)
SOFTWARE_DESCRIPTION_PATTERN = re.compile(
    r"\b(?:software (?:developer|engineer|programmer|development)|"
    r"web (?:developer|engineer|development)|application (?:developer|engineer|"
    r"development)|backend|back-end|frontend|front-end|developer|programmer|"
    r"programming|APIs?|REST|SQL|ICT officer|IT officer|"
    r"database (?:administrator|developer|engineer|management|design)|"
    r"data engineer|system administrator)\b",
    re.I,
)
DESCRIPTION_CATEGORY_PATTERNS = {
    "software_it": SOFTWARE_DESCRIPTION_PATTERN,
    "networking": re.compile(
        r"\b(?:network (?:technician|support|administrator|engineer|engineering|"
        r"infrastructure)|Wi-?Fi|cabling|installation technician)\b",
        re.I,
    ),
    "delivery": re.compile(
        r"\b(?:delivery (?:rider|driver|assistant)|courier (?:driver|rider)|"
        r"motorcycle rider)\b",
        re.I,
    ),
    "entry_level": re.compile(
        r"\b(?:entry.level|junior|general worker|helper|cleaner|casual worker|"
        r"no experience required)\b",
        re.I,
    ),
}

PROFILE_SKILLS: dict[str, re.Pattern[str]] = {
    "software_and_apis": re.compile(
        r"\b(?:software (?:developer|engineer|programmer|development|application)|"
        r"web (?:applications?|developer|development|design)|"
        r"application (?:developer|engineer|development)|"
        r"backend|back-end|frontend|front-end|"
        r"programming|developer|APIs?|REST|databases?|SQL|JavaScript|Python)\b",
        re.I,
    ),
    "IT_qualification": re.compile(
        r"\b(?:diploma in (?:information technology|IT)|"
        r"information technology diploma|IT diploma)\b",
        re.I,
    ),
    "IT_support": re.compile(
        r"\b(?:IT support|technical support|troubleshoot|computer repair|"
        r"help ?desk|hardware|desktop support|ICT support)\b",
        re.I,
    ),
    "networking": re.compile(
        r"\b(?:network|router|Wi-?Fi|LAN|TCP/IP|cabling|installation technician)\b",
        re.I,
    ),
    "field_and_data": re.compile(
        r"\b(?:field (?:work|research|data|enumeration)|enumerat|data collect|"
        r"survey|data entry|data capture)\b",
        re.I,
    ),
    "administration": re.compile(
        r"\b(?:administrat|office administration|office assistant|office management|"
        r"records|filing|documentation|computer literate|Microsoft Office|Excel|data entry)\b",
        re.I,
    ),
    "customer_communication": re.compile(
        r"\b(?:customer service|customer care|customer support|customer communication|"
        r"customer relations|client service|client support|client communication|"
        r"call centre|call center|troubleshoot)\b",
        re.I,
    ),
    "transferable_entry_work": re.compile(
        r"\b(?:assistant|entry.level|trainee|intern|learn|training|"
        r"no experience|on.the.job)\b",
        re.I,
    ),
}

MANDATORY_CREDENTIAL = re.compile(
    r"\b(?:must have|must hold|must possess|required|required to have|"
    r"minimum qualification|required qualification|mandatory|essential|is a must)\b",
    re.I,
)
SPECIALIST_CREDENTIAL = re.compile(
    r"\b(?:bachelor(?:'s)?|master(?:'s)?|B\.?Sc|M\.?Sc|LLB|MBA|Ph\.?D|"
    r"CPA|ACCA|CFA|CIMA|"
    r"registered nurse|medical licence|medical license|bar admission|"
    r"professional licence|professional license|valid driving licence|"
    r"valid driving license|class [A-E] licence|class [A-E] license)\b",
    re.I,
)
PREFERRED_CREDENTIAL = re.compile(
    r"\b(?:preferred|preferably|desirable|an advantage)\b", re.I
)
DEADLINE_CONTEXT = re.compile(
    r"\b(?:application )?(?:deadline|closing date|closes on|apply before|apply by|"
    r"applications close|last date to apply)\b",
    re.I,
)
DATE_VALUE = re.compile(
    r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|"
    r"\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})\b"
)


def _parse_deadline(text: str) -> str | None:
    for match in DEADLINE_CONTEXT.finditer(text):
        context = text[match.end() : match.end() + 120]
        date_match = DATE_VALUE.search(context)
        if not date_match:
            continue
        value = date_match.group(0)
        for date_format in (
            "%Y-%m-%d",
            "%d/%m/%Y",
            "%d-%m-%Y",
            "%d/%m/%y",
            "%d-%m-%y",
            "%d %B %Y",
            "%d %b %Y",
            "%B %d, %Y",
            "%B %d %Y",
            "%b %d, %Y",
            "%b %d %Y",
        ):
            try:
                return datetime.strptime(value, date_format).date().isoformat()
            except ValueError:
                continue
    return None


def classify_job(job: dict[str, Any]) -> dict[str, Any]:
    title = str(job.get("title") or "")
    description = str(job.get("description") or "")
    experience = str(job.get("experience_range") or "")
    job_level = str(job.get("job_level") or "")
    body = " ".join((title, description, experience, job_level))
    category = "entry_level"
    for candidate, pattern in CATEGORY_PATTERNS:
        if pattern.search(title):
            category = candidate
            break
    else:
        for candidate, pattern in CATEGORY_PATTERNS:
            body_pattern = DESCRIPTION_CATEGORY_PATTERNS.get(candidate, pattern)
            if body_pattern.search(body):
                category = candidate
                break

    matched_skills = [
        skill for skill, pattern in PROFILE_SKILLS.items() if pattern.search(body)
    ]
    description_skills = [
        skill
        for skill, pattern in PROFILE_SKILLS.items()
        if pattern.search(description)
    ]
    mandatory_context = False
    for credential in SPECIALIST_CREDENTIAL.finditer(body):
        qualifiers = [
            (match.start(), True)
            for match in MANDATORY_CREDENTIAL.finditer(body)
            if abs(match.start() - credential.start()) <= 100
        ] + [
            (match.start(), False)
            for match in PREFERRED_CREDENTIAL.finditer(body)
            if abs(match.start() - credential.start()) <= 100
        ]
        if (
            qualifiers
            and min(
                qualifiers, key=lambda qualifier: abs(qualifier[0] - credential.start())
            )[1]
        ):
            mandatory_context = True
            break

    years = [
        float(match.group(1))
        for match in re.finditer(
            r"\b(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b(?!\s+ago\b)",
            f"{experience} {description}",
            re.I,
        )
    ]
    specialist_experience = bool(years and max(years) >= 5)
    if mandatory_context or specialist_experience:
        classification = "not_suitable"
        score = 15
        explanation = (
            "The advert specifies a mandatory professional qualification, licence, "
            "or specialist experience beyond the profile provided."
        )
    elif description:
        direct = [
            skill for skill in description_skills if skill != "transferable_entry_work"
        ]
        if direct:
            classification = "strong_match"
            score = min(95, 68 + 8 * len(direct))
            explanation = (
                "Description aligns with profile skills: " + ", ".join(direct) + "."
            )
        elif description_skills or re.search(
            r"\b(?:intern|internship|apprentice|trainee|training provided|"
            r"entry.level|no experience required)\b",
            body,
            re.I,
        ):
            classification = "learnable"
            score = 58
            explanation = "The advert suggests entry-level access or training."
        elif matched_skills:
            classification = "reasonable_match"
            score = 62
            explanation = (
                "The title or structured requirements align with transferable profile "
                "skills; the description has limited matching detail."
            )
        else:
            classification = "learnable"
            score = 45
            explanation = (
                "The advert does not show a clear profile match; review requirements."
            )
    elif re.search(
        r"\b(?:intern|internship|apprentice|trainee|training provided|"
        r"entry.level|no experience required)\b",
        body,
        re.I,
    ):
        classification = "learnable"
        score = 55
        explanation = "The role appears accessible through entry-level training."
    elif matched_skills:
        classification = "reasonable_match"
        score = 62
        explanation = (
            "The title or structured requirements align with transferable profile "
            "skills; the advert has limited description detail."
        )
    elif category in {
        "administration",
        "customer_service",
        "sales_retail",
        "operations",
        "logistics",
        "delivery",
        "entry_level",
        "freelance_remote",
    }:
        classification = "reasonable_match"
        score = 55
        explanation = (
            "The role appears to use transferable communication, computer, "
            "administrative, or practical skills."
        )
    else:
        classification = "learnable"
        score = 45
        explanation = (
            "The advert does not show a clear profile match; review requirements."
        )

    deadline = _parse_deadline(body)
    today = datetime.now(timezone.utc).date()
    deadline_expired = bool(deadline and date.fromisoformat(deadline) < today)
    if deadline_expired:
        classification = "not_suitable"
        score = 0
        explanation = f"The listed application deadline ({deadline}) has passed."

    job_type = str(job.get("job_type") or "")
    remote_value = job.get("is_remote")
    is_remote = (
        remote_value is True
        or str(remote_value or "").strip().casefold() in {"1", "true", "yes"}
        or bool(re.search(r"\b(?:remote|work from home|work remotely)\b", body, re.I))
    )
    return {
        "category": category,
        "category_label": CATEGORY_LABELS[category],
        "match_score": score,
        "match_classification": classification,
        "match_explanation": explanation,
        "matched_skills": matched_skills,
        "deadline": deadline,
        "deadline_expired": deadline_expired,
        "employment_type": job_type or "Not specified",
        "is_remote": is_remote,
    }


def build_category_query(categories: list[str], extra_query: str = "") -> str:
    selected = categories or list(CATEGORY_QUERIES)
    groups = [
        list(CATEGORY_QUERIES[category])
        for category in selected
        if category in CATEGORY_QUERIES
    ]
    terms = list(dict.fromkeys(term for group in groups for term in group))
    extra = extra_query.strip()

    def compose() -> str:
        category_query = " OR ".join(terms)
        if extra and category_query:
            return f"({category_query}) OR ({extra})"
        return category_query or extra

    query = compose()
    while len(query) > 1000 and any(len(group) > 1 for group in groups):
        for group in reversed(groups):
            if len(group) > 1:
                group.pop()
                break
        terms = list(dict.fromkeys(term for group in groups for term in group))
        query = compose()
    if len(query) > 1000:
        query = query[:1000].rsplit(" ", 1)[0]
    return query


def is_discovery_relevant(job: dict[str, Any]) -> bool:
    title = str(job.get("title") or "")
    description = str(job.get("description") or "")
    if any(pattern.search(title) for _, pattern in CATEGORY_PATTERNS):
        return True
    return any(
        DESCRIPTION_CATEGORY_PATTERNS.get(category, pattern).search(description)
        for category, pattern in CATEGORY_PATTERNS
    )
