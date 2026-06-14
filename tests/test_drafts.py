"""Tests for the deterministic draft templates (agent/drafts.py).

Run directly (`python3 tests/test_drafts.py`) or via pytest.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent import drafts

BIZ = {
    "name": "Hackney Coffee Ltd",
    "address": "12 Mare St, London",
    "uarn": "1923127",
    "borough": "Hackney",
    "rateable_value": 11500,
    "sector": "retail",
    "company_age_years": 4,
    "sic_codes": ["56210"],
    "findings": [
        {"headline": "Small Business Rate Relief — 100% off",
         "annual_value": 5727.0, "backdated_value": 17181.0},
    ],
}

GRANT = {
    "name": "London Growth Hub Grant",
    "funder": "GLA",
    "value": "up to £5,000",
    "url": "https://example.org/apply",
    "deadline": "31 Mar 2026",
    "match_reasons": ["Retail business in Hackney", "Trading 4 years", "RV under £15k"],
}


def test_relief_email_includes_uarn_and_figures():
    out = drafts.relief_email(BIZ)
    assert "1923127" in out, "UARN must appear"
    assert "£11,500" in out, "rateable value must be formatted with thousands separator"
    assert "£5,727" in out, "annual relief must appear"
    assert "£17,181" in out, "backdated amount must appear"
    assert "Hackney Council Business Rates Team" in out
    assert "[Your name]" in out


def test_relief_email_no_findings_degrades():
    biz = dict(BIZ, findings=[])
    out = drafts.relief_email(biz)
    assert "1923127" in out
    # Should still ask about reliefs without listing specific figures
    assert "relief" in out.lower()
    assert "[Your name]" in out


def test_relief_email_handles_missing_fields():
    out = drafts.relief_email({})  # no data at all
    assert "[UARN]" in out
    assert "[property address]" in out
    assert "[Your name]" in out


def test_grant_email_uses_business_and_grant_data():
    out = drafts.grant_email(GRANT, BIZ)
    assert "London Growth Hub Grant" in out
    assert "GLA" in out
    assert "Hackney Coffee Ltd" in out
    assert "retail sector" in out, "sector phrasing must read naturally"
    assert "Retail business in Hackney" in out, "match reasons must be woven in"
    assert "4 years" in out


def test_grant_email_without_match_reasons():
    grant = dict(GRANT, match_reasons=[])
    out = drafts.grant_email(grant, BIZ)
    assert "retail sector" in out  # falls back to a sector/borough sentence
    assert "[Your name]" in out


def test_grant_steps_has_five_steps_and_links():
    out = drafts.grant_steps(GRANT)
    for n in ("1.", "2.", "3.", "4.", "5."):
        assert n in out, f"missing step {n}"
    assert "https://example.org/apply" in out
    assert "31 Mar 2026" in out


def test_grant_steps_omits_rolling_deadline():
    out = drafts.grant_steps(dict(GRANT, deadline="rolling"))
    assert "deadline" not in out.lower(), "rolling deadlines should not print a deadline clause"


def test_application_package_has_all_four_sections():
    out = drafts.grant_application_package(GRANT, BIZ)
    assert "SECTION 1 — WHY YOU QUALIFY" in out
    assert "SECTION 2 — APPLICATION EMAIL" in out
    assert "SECTION 3 — DOCUMENTS CHECKLIST" in out
    assert "SECTION 4 — STEP-BY-STEP HOW TO APPLY" in out
    # Composes the email + steps
    assert "Hackney Coffee Ltd" in out
    assert "https://example.org/apply" in out


def test_application_package_surfaces_blockers():
    grant = dict(GRANT, blockers=["Must be VAT registered"])
    out = drafts.grant_application_package(grant, BIZ)
    assert "Must be VAT registered" in out
    assert "blocker" in out.lower()


def test_application_package_derives_reasons_when_missing():
    grant = dict(GRANT, match_reasons=[])
    out = drafts.grant_application_package(grant, BIZ)
    assert "SECTION 1 — WHY YOU QUALIFY" in out
    assert "Hackney" in out  # derived bullet references real borough


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f"  PASS  {fn.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"  FAIL  {fn.__name__}: {e}")
    print(f"\n{len(fns) - failed}/{len(fns)} passed")
    sys.exit(1 if failed else 0)
