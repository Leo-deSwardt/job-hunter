"""Take-home pay estimates.

South Africa: SARS 2026/27 tables (1 Mar 2026 - 28 Feb 2027), under 65,
primary rebate only, plus employee UIF (1%, capped).
UK: England, Wales and NI 2026/27 income tax plus employee Class 1 NI.
Europe: a ROUGH figure from the OECD Taxing Wages 2026 personal average tax
rate (income tax + employee social security) for a single worker on the
average wage in 2025. Real take-home pay depends on salary level, region,
family and benefits.

All amounts are annual and in the job's own currency.
"""

# (lower bound, base tax at lower bound, marginal rate)
SA_BRACKETS = [
    (0, 0, 0.18),
    (245_100, 44_118, 0.26),
    (383_100, 79_998, 0.31),
    (530_200, 125_599, 0.36),
    (695_800, 185_215, 0.39),
    (887_000, 259_783, 0.41),
    (1_878_600, 666_339, 0.45),
]
SA_PRIMARY_REBATE = 17_820
SA_UIF_RATE = 0.01
SA_UIF_MONTHLY_CEILING = 17_712

UK_PERSONAL_ALLOWANCE = 12_570
UK_PA_TAPER_START = 100_000
UK_BASIC_BAND = 37_700
UK_ADDITIONAL_START = 125_140
UK_NI_PT = 12_570
UK_NI_UEL = 50_270

# OECD Taxing Wages 2026, table 1.3 (2025), single, 100% of average wage
EU_AVERAGE_RATES = {
    "de": 0.387, "nl": 0.279, "fr": 0.280, "be": 0.395,
    "at": 0.325, "es": 0.235, "it": 0.286, "pl": 0.244,
}

CURRENCY = {"za": "ZAR", "gb": "GBP", "pl": "PLN"}  # everything else in Europe: EUR


def currency_for(country):
    if country in CURRENCY:
        return CURRENCY[country]
    if country in EU_AVERAGE_RATES:
        return "EUR"
    return ""


def sa_income_tax(income):
    if income <= 0:
        return 0.0
    tax = 0.0
    for lower, base, rate in SA_BRACKETS:
        if income > lower:
            tax = base + rate * (income - lower)
    return max(0.0, tax - SA_PRIMARY_REBATE)


def sa_uif(income):
    monthly = min(income / 12, SA_UIF_MONTHLY_CEILING)
    return monthly * SA_UIF_RATE * 12


def uk_income_tax(income):
    allowance = UK_PERSONAL_ALLOWANCE
    if income > UK_PA_TAPER_START:
        allowance = max(0, allowance - (income - UK_PA_TAPER_START) / 2)
    taxable = max(0, income - allowance)
    basic = min(taxable, UK_BASIC_BAND)
    higher_top = UK_ADDITIONAL_START - allowance
    higher = max(0, min(taxable, higher_top) - UK_BASIC_BAND)
    additional = max(0, taxable - higher_top)
    return basic * 0.20 + higher * 0.40 + additional * 0.45


def uk_ni(income):
    main = max(0, min(income, UK_NI_UEL) - UK_NI_PT)
    upper = max(0, income - UK_NI_UEL)
    return main * 0.08 + upper * 0.02


def net_annual(country, gross):
    """Return (net annual pay, note) or (None, note) when we can't estimate."""
    if not gross or gross <= 0:
        return None, ""
    if country == "za":
        return gross - sa_income_tax(gross) - sa_uif(gross), "SARS 2026/27 tax + UIF"
    if country == "gb":
        return gross - uk_income_tax(gross) - uk_ni(gross), "UK 2026/27 tax + NI (not Scotland)"
    if country in EU_AVERAGE_RATES:
        return gross * (1 - EU_AVERAGE_RATES[country]), "rough: OECD average rate"
    return None, "depends on where you are taxed"


def estimate(country, salary_min, salary_max):
    """Net figures for both ends of a salary range."""
    net_min, note = net_annual(country, salary_min)
    net_max, note2 = net_annual(country, salary_max)
    return net_min, net_max, note or note2
