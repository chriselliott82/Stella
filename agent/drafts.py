"""Deterministic draft generators — the template-based replacement for the LLM.

Every function takes the already-computed structured data (business profile,
relief findings, grant match) and returns ready-to-send text. No model, no
network, no per-token cost, fully reproducible. The server streams the returned
strings to the frontend over the existing SSE contract.
"""
from __future__ import annotations


def _money(x) -> str:
    try:
        return f"£{float(x):,.0f}"
    except (TypeError, ValueError):
        return "£0"


def relief_email(business: dict) -> str:
    """Email from a business owner to their council claiming rates relief."""
    name    = (business.get("name") or "").strip()
    address = business.get("address") or "[property address]"
    uarn    = business.get("uarn") or "[UARN]"
    borough = (business.get("borough") or "").strip()
    rv      = business.get("rateable_value") or 0
    findings = [f for f in business.get("findings", []) if f.get("annual_value")]

    team = f"Dear {borough + ' ' if borough else ''}Council Business Rates Team,"

    if findings:
        lines = "\n".join(
            f"  • {f['headline']} — estimated {_money(f['annual_value'])}/year"
            + (f" (up to {_money(f['backdated_value'])} backdated)" if f.get("backdated_value") else "")
            for f in findings
        )
        total = sum(f["annual_value"] for f in findings)
        body = (
            "Having reviewed the reliefs available, I believe this property qualifies for:\n"
            f"{lines}\n\n"
            f"This is approximately {_money(total)} per year. Please confirm whether these "
            "reliefs are applied to my account and, if not, advise how to claim them, "
            "including any backdating available."
        )
    else:
        body = (
            "I would like to confirm which business rates reliefs this property is entitled "
            "to. Please advise how to claim any that are not yet applied to my account, "
            "including backdating where available."
        )

    sign = "Kind regards,\n[Your name]\n[Your contact details]"
    if name:
        sign += f"\n{name}"

    return (
        f"Subject: Business Rates Relief — UARN {uarn}\n\n"
        f"{team}\n\n"
        f"I am writing regarding the business rates for {address} (UARN: {uarn}), "
        f"which has a rateable value of {_money(rv)}.\n\n"
        f"{body}\n\n"
        "I would be grateful for confirmation of receipt and guidance on next steps, "
        "including any forms required.\n\n"
        f"{sign}\n"
    )


def grant_email(grant: dict, biz: dict) -> str:
    """Application enquiry email for a specific grant."""
    bname   = (biz.get("name") or "our business").strip()
    sector  = (biz.get("sector") or "business").strip()
    borough = (biz.get("borough") or "London").strip()
    funder  = grant.get("funder") or "the funding team"
    gname   = grant.get("name") or "this grant"
    value   = grant.get("value") or ""
    reasons = [r for r in grant.get("match_reasons", []) if r]
    age     = biz.get("company_age_years")

    reason_str = ("; ".join(reasons[:3]) if reasons
                  else f"we are a business in the {sector} sector based in {borough}")
    value_str  = f" ({value})" if value else ""
    age_str    = (f" We have been trading for {age:.0f} years."
                  if isinstance(age, (int, float)) and age else "")

    return (
        f"Subject: Application enquiry — {gname}\n\n"
        f"Dear {funder},\n\n"
        f"I am writing on behalf of {bname}, a business in the {sector} sector based in "
        f"{borough}, to apply for {gname}{value_str}.\n\n"
        f"We believe we are eligible because {reason_str}.{age_str}\n\n"
        "I would welcome the opportunity to submit a full application and would be grateful "
        "for confirmation of the required documents and next steps.\n\n"
        f"Kind regards,\n[Your name]\n{bname}\n"
    )


def grant_steps(grant: dict, biz: dict | None = None) -> str:
    """Numbered how-to-apply steps for a grant."""
    gname    = grant.get("name") or "this grant"
    funder   = grant.get("funder") or "the funder"
    url      = grant.get("url") or "the funder's website"
    deadline = grant.get("deadline")
    deadline_str = (f" before the deadline ({deadline})"
                    if deadline and str(deadline).lower() not in ("", "none", "rolling", "n/a")
                    else "")

    return (
        f"How to apply for {gname} ({funder}):\n\n"
        f"1. Read the eligibility criteria and guidance at {url}.\n"
        "2. Gather your documents (see checklist) — typically company details, recent "
        "accounts and a short project description.\n"
        "3. Write a concise statement of how the funding will be used and the outcomes it "
        "will deliver.\n"
        f"4. Complete and submit the application form at {url}{deadline_str}.\n"
        f"5. Keep a copy of your submission and follow up with {funder} if you have not "
        "heard back within four weeks.\n"
    )


def grant_application_package(grant: dict, biz: dict) -> str:
    """Full 4-section application package: why you qualify, email, documents, steps."""
    bname   = (biz.get("name") or "this business").strip()
    gname   = grant.get("name") or "this grant"
    funder  = grant.get("funder") or ""
    value   = grant.get("value") or ""
    reasons = [r for r in grant.get("match_reasons", []) if r]
    blockers = [b for b in grant.get("blockers", []) if b]

    if reasons:
        why = "\n".join(f"  • {r}" for r in reasons[:3])
    else:
        why = (
            f"  • {bname} operates in the {biz.get('sector', 'target')} sector this grant supports\n"
            f"  • Based in {biz.get('borough', 'the eligible area')}\n"
            "  • Meets the scheme's small-business profile"
        )
    blocker_note = ""
    if blockers:
        blocker_note = ("\n\nBefore applying, check these potential blockers:\n"
                        + "\n".join(f"  • {b}" for b in blockers))

    docs = (
        "  1. Certificate of incorporation / company registration number\n"
        "  2. Most recent annual accounts or management accounts\n"
        "  3. A short business plan or project proposal\n"
        "  4. Proof of trading address (lease, utility bill or rates bill)\n"
        "  5. Business bank account details"
    )

    header = f"GRANT APPLICATION PACKAGE — {gname}"
    if funder:
        header += f" ({funder})"
    if value:
        header += f"  •  {value}"

    return (
        f"{header}\n"
        f"Prepared for: {bname}\n"
        f"{'=' * 52}\n\n"
        f"SECTION 1 — WHY YOU QUALIFY\n{why}{blocker_note}\n\n"
        f"SECTION 2 — APPLICATION EMAIL (ready to send)\n{grant_email(grant, biz)}\n"
        f"SECTION 3 — DOCUMENTS CHECKLIST\n{docs}\n\n"
        f"SECTION 4 — STEP-BY-STEP HOW TO APPLY\n{grant_steps(grant, biz)}"
    )
