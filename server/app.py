"""STELLA web server — Flask UI for the money engine."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from flask import Flask, Response, jsonify, render_template, request, stream_with_context

from agent import drafts
from agent.pipeline import run, run_by_name

app = Flask(__name__)

CH_KEY = os.environ.get("COMPANIES_HOUSE_KEY", "")


def _stream_text(make_text):
    """Stream deterministic template text over the frontend's SSE contract
    (`data: {"t": chunk}` ... `data: [DONE]`). Builds the text lazily so any
    failure surfaces as an SSE error frame rather than a 500."""
    def generate():
        try:
            text = make_text()
            for token in re.findall(r"\s+|\S+", text):
                yield f"data: {json.dumps({'t': token})}\n\n"
        except Exception as e:  # noqa: BLE001 — surface to the client, never crash the stream
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
        yield "data: [DONE]\n\n"

    return Response(stream_with_context(generate()), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/lookup", methods=["POST"])
def lookup():
    data = request.json or {}
    query = (data.get("query") or "").strip()
    sector_override = (data.get("sector") or "").strip() or None

    if not query:
        return jsonify({"error": "Please enter a postcode or business name"}), 400

    # Detect postcode vs name
    import re
    is_postcode = bool(re.match(r"^[A-Z]{1,2}\d{1,2}[A-Z]?\s*\d[A-Z]{2}$", query, re.I))

    if is_postcode:
        result = run(query.upper())
    else:
        if not CH_KEY:
            return jsonify({"error": "Business name lookup requires COMPANIES_HOUSE_KEY — use a postcode instead"}), 400
        result = run_by_name(query, api_key=CH_KEY)

    # Apply sector override to first business if requested
    if sector_override and result.get("businesses"):
        from engines.rules_relief import Business, assess, _gross_bill
        from dataclasses import asdict
        b = result["businesses"][0]
        rv = b["rateable_value"]
        biz = Business(
            name=b["name"], rateable_value=rv, borough=b["borough"],
            sector=sector_override, uarn=b["uarn"], address=b["address"], postcode=b["postcode"]
        )
        findings = assess(biz)
        total = sum(f.annual_value for f in findings)
        back  = sum(f.backdated_value for f in findings)
        confs = [f.confidence for f in findings]
        highest = "high" if "high" in confs else ("medium" if "medium" in confs else ("low" if confs else "none"))
        b["sector"] = sector_override
        b["gross_annual_bill"] = round(_gross_bill(rv, sector_override), 2)
        b["findings"] = [asdict(f) for f in findings]
        b["totals"] = {"total_annual_savings": round(total, 2),
                       "total_backdated": round(back, 2), "highest_confidence": highest}

    return jsonify(result)


def _name_score(query: str, result: str) -> int:
    """Score how well a CH company name matches the user's query (0-100)."""
    q, r = query.lower().strip(), result.lower().strip()
    if q == r:                          return 100
    if q in r or r.startswith(q):      return 85
    tokens = q.split()
    matched = sum(1 for t in tokens if t in r and len(t) > 2)
    return int(matched / max(len(tokens), 1) * 70)


def _name_to_sector(name: str) -> str | None:
    """Infer sector from business name when SIC codes are absent."""
    n = name.lower()
    cafe_words  = ("coffee","cafe","café","espresso","bistro","restaurant","kitchen",
                   "bakery","deli","diner","pizz","sushi","noodle","taco","burrito","kebab")
    pub_words   = ("pub","bar","inn","tavern","brewery","tap room","ale house")
    hotel_words = ("hotel","hostel","guest house","b&b","bed and breakfast","lodge","motel")
    leisure_words=("gym","fitness","yoga","pilates","sport","dance","studio","leisure","spa","clinic")
    retail_words= ("shop","store","boutique","market","gallery","jewel","fashion","florist")
    if any(w in n for w in cafe_words):   return "cafe"
    if any(w in n for w in pub_words):    return "pub"
    if any(w in n for w in hotel_words):  return "hospitality"
    if any(w in n for w in leisure_words):return "leisure"
    if any(w in n for w in retail_words): return "retail"
    return None


def _sic_to_sector(sic_codes: list[str]) -> str | None:
    """Derive VOA sector from Companies House SIC codes."""
    for code in sic_codes:
        num = code.split()[0].strip()
        if num.startswith(("561", "562")):       return "cafe"      # restaurants, cafes, takeaway
        if num.startswith(("563",)):             return "pub"       # bars/pubs
        if num.startswith(("55",)):              return "hospitality"
        if num.startswith(("47",)):              return "retail"
        if num.startswith(("46",)):              return "retail"    # wholesale → proxy retail
        if num.startswith(("931", "932", "933")): return "leisure"  # sports/recreation
        if num.startswith(("90", "91")):         return "leisure"   # arts/entertainment
        if num.startswith(("10", "11", "12", "13", "14", "15", "16",
                            "17", "18", "20", "21", "22", "23", "24",
                            "25", "26", "27", "28", "29", "30", "31",
                            "32", "33")):        return "industrial"
    return None


def _apply_sector_override(prop: dict, sector: str) -> dict:
    from engines.rules_relief import Business, assess, _gross_bill
    from dataclasses import asdict
    rv = prop["rateable_value"]
    biz_obj = Business(
        name=prop["name"], rateable_value=rv, borough=prop["borough"],
        sector=sector, uarn=prop["uarn"], address=prop["address"], postcode=prop["postcode"]
    )
    findings = assess(biz_obj)
    total = sum(f.annual_value for f in findings)
    back  = sum(f.backdated_value for f in findings)
    confs = [f.confidence for f in findings]
    highest = "high" if "high" in confs else ("medium" if "medium" in confs else "none")
    prop = dict(prop)
    prop["sector"] = sector
    prop["gross_annual_bill"] = round(_gross_bill(rv, sector), 2)
    prop["findings"] = [asdict(f) for f in findings]
    prop["totals"] = {"total_annual_savings": round(total, 2),
                      "total_backdated": round(back, 2), "highest_confidence": highest}
    return prop


@app.route("/api/biz-profile", methods=["POST"])
def biz_profile():
    """My Business: name + postcode → verify company → match VOA property → analysis + grants."""
    import re
    from datetime import date

    data          = request.json or {}
    biz_name      = (data.get("name") or "").strip()
    postcode      = (data.get("postcode") or "").strip().upper()
    sector_over   = (data.get("sector") or "").strip() or None
    selected_uarn = (data.get("uarn") or "").strip()

    if not biz_name:
        return jsonify({"error": "Business name required"}), 400
    if not postcode:
        return jsonify({"error": "Postcode required"}), 400
    if not re.match(r"^[A-Z]{1,2}\d{1,2}[A-Z]?\s*\d[A-Z]{2}$", postcode, re.I):
        return jsonify({"error": "Invalid postcode — use format e.g. EC1N 7TE"}), 400

    # ── 1. Companies House: verify the company ────────────────────────────────
    ch_profile: dict = {}
    sic_codes: list  = []
    company_age_years = None
    company_type = ""
    ch_verification = "not_found"   # "verified" | "likely" | "name_only" | "not_found"
    ch_note = ""

    if CH_KEY:
        try:
            from data.ingest_companies import search_by_name
            candidates = search_by_name(biz_name, CH_KEY, items_per_page=10)
            pc_norm = postcode.replace(" ", "").upper()

            # Score each candidate by name match + postcode match
            scored = []
            for c in candidates:
                ns = _name_score(biz_name, c.get("name", ""))
                pc_match = c.get("postcode", "").replace(" ", "").upper() == pc_norm
                scored.append((ns + (20 if pc_match else 0), pc_match, c))

            scored.sort(key=lambda x: -x[0])

            if scored and scored[0][0] >= 50:  # minimum name similarity threshold
                score, pc_match, best = scored[0]
                # Always fetch full profile — search results never include SIC codes
                from data.ingest_companies import get_by_number
                full = get_by_number(best["company_number"], CH_KEY) if best.get("company_number") else None
                if full:
                    best = {**best, **full}  # merge: full profile wins
                ch_profile   = best
                sic_codes    = best.get("sic_codes", [])
                company_type = best.get("status", "")
                created      = best.get("date_of_creation", "")
                if created:
                    try:
                        company_age_years = date.today().year - int(created[:4])
                    except (ValueError, TypeError):
                        pass

                if score >= 100 and pc_match:
                    ch_verification = "verified"
                    ch_note = "Name and postcode match Companies House records."
                elif score >= 85:
                    ch_verification = "likely"
                    ch_note = f"Strong name match. Registered address: {best.get('address','unknown')} — may differ from trading address."
                else:
                    ch_verification = "name_only"
                    ch_note = f"Partial name match. Registered at {best.get('postcode','unknown')}. Trading address may differ."
            elif scored:
                ch_note = f"No close match found. Closest: '{scored[0][2].get('name','')}' — check the spelling."
        except Exception as e:
            ch_note = f"Companies House lookup failed: {e}"

    # Fallback: local bulk index (postcode first, then FTS name search)
    if not sic_codes:
        try:
            from data.ingest_companies_local import search_by_postcode, search_by_name_local
            local_cos = search_by_postcode(postcode)
            if not local_cos:
                local_cos = search_by_name_local(biz_name)
            if local_cos:
                local_cos.sort(key=lambda c: -_name_score(biz_name, c["name"]))
                if _name_score(biz_name, local_cos[0]["name"]) >= 50:
                    c = local_cos[0]
                    sic_codes = [s for s in [c.get("sic1",""), c.get("sic2","")] if s]
                    if not ch_profile:
                        ch_profile = {"name": c["name"], "number": c["company_number"],
                                      "status": c["status"], "sic_codes": sic_codes}
                    if not company_age_years and c.get("date_of_creation"):
                        try:
                            company_age_years = date.today().year - int(c["date_of_creation"][:4])
                        except (ValueError, TypeError):
                            pass
        except Exception:
            pass

    # Derive sector: user override → SIC codes → company name inference
    effective_sector = (sector_over
                        or _sic_to_sector(sic_codes)
                        or _name_to_sector(ch_profile.get("name", "") or biz_name))

    # ── 2. VOA: all properties at postcode ────────────────────────────────────
    voa_result = run(postcode)
    all_props  = voa_result.get("businesses", [])

    if not all_props:
        return jsonify({"error": f"No properties found at {postcode} in the VOA 2026 rating list. Check the postcode is correct."}), 404

    # ── 3. Auto-select property ───────────────────────────────────────────────
    if not selected_uarn:
        # Filter by effective sector (SIC-derived or user-specified)
        sector_matches = [b for b in all_props if b.get("sector") == effective_sector] if effective_sector else []
        pool = sector_matches if sector_matches else all_props

        # Sort: savings first, then smallest RV (most likely to be an SME occupier)
        pool.sort(key=lambda b: (-b["totals"]["total_annual_savings"], b["rateable_value"]))

        with_savings = [b for b in pool if b["totals"]["total_annual_savings"] > 0]

        if len(pool) == 1:
            selected_uarn = pool[0]["uarn"]
        elif len(with_savings) == 1:
            selected_uarn = with_savings[0]["uarn"]  # exactly one in sector has savings
        elif len(with_savings) == 0 and len(pool) == 1:
            selected_uarn = pool[0]["uarn"]
        else:
            # Genuine ambiguity — show compact picker (sector-filtered only)
            return jsonify({
                "step":              "pick_property",
                "properties":        pool,
                "ch_profile":        ch_profile or None,
                "ch_verification":   ch_verification,
                "ch_note":           ch_note,
                "sic_codes":         sic_codes,
                "company_age_years": company_age_years,
                "biz_name":          biz_name,
                "postcode":          postcode,
                "sector":            effective_sector,
                "reason":            f"Found {len(pool)} {effective_sector or ''} premises at {postcode} — which is yours?",
            })

    # ── 4. Full analysis on selected property ─────────────────────────────────
    prop_map = {b["uarn"]: b for b in all_props}
    prop = prop_map.get(selected_uarn)
    if not prop:
        return jsonify({"error": f"Property not found at {postcode} — try again"}), 404

    if effective_sector and effective_sector != prop["sector"]:
        prop = _apply_sector_override(prop, effective_sector)

    from engines.rules_grants import match_grants
    grants = match_grants(
        sector=prop["sector"],
        sic_codes=sic_codes,
        borough=prop["borough"],
        rateable_value=prop["rateable_value"],
        company_age_years=company_age_years,
        company_type=company_type,
        company_name=biz_name,
    )

    from data.borough_contacts import get_contact
    borough = (prop.get("borough") or "").lower()
    council = get_contact(borough)

    return jsonify({
        "step":              "analysis",
        "property":          prop,
        "biz_name":          biz_name,
        "ch_profile":        ch_profile or None,
        "ch_verification":   ch_verification,
        "ch_note":           ch_note,
        "sic_codes":         sic_codes,
        "company_age_years": company_age_years,
        "grants":            grants,
        "lsoa":              voa_result.get("lsoa"),
        "council":           council,
    })


@app.route("/api/draft-email", methods=["POST"])
def draft_email():
    data = request.json or {}
    business = data.get("business", {})
    return _stream_text(lambda: drafts.relief_email(business))


@app.route("/api/grant-application", methods=["POST"])
def grant_application():
    """Full tailored grant application package — streamed."""
    data  = request.json or {}
    grant = data.get("grant", {})
    biz   = data.get("business", {})
    return _stream_text(lambda: drafts.grant_application_package(grant, biz))


@app.route("/api/draft-grant", methods=["POST"])
def draft_grant():
    data  = request.json or {}
    grant = data.get("grant", {})
    biz   = data.get("business", {})
    mode  = data.get("mode", "email")  # "email" or "steps"
    make  = (lambda: drafts.grant_email(grant, biz)) if mode == "email" \
        else (lambda: drafts.grant_steps(grant, biz))
    return _stream_text(make)


@app.route("/api/insights", methods=["POST"])
def insights():
    """Rich eligibility insights for My Business and Street Scanner views."""
    import csv as _csv
    data       = request.json or {}
    rv         = float(data.get("rateable_value", 0))
    sector     = (data.get("sector") or "").lower()
    borough    = (data.get("borough") or "").lower()
    postcode   = (data.get("postcode") or "").upper()
    biz_name   = (data.get("biz_name") or "").strip()
    grants     = data.get("grants", [])   # pass in already-computed grants list
    sbrr_saving= float(data.get("sbrr_saving", 0))
    cards      = []
    name_label = biz_name or "Your business"

    # ── 1. SBRR eligibility status card ──────────────────────────────────────
    if rv > 0:
        if rv <= 12_000:
            relief_pct = 100
            annual = round(rv * 0.382, 0)
            backdated = round(annual * 3, 0)
            cards.append({
                "type": "sbrr_eligible",
                "icon": "✓",
                "title": f"ELIGIBLE: 100% Small Business Rate Relief",
                "body": (
                    f"{name_label} has RV £{rv:,.0f} which qualifies for full SBRR. "
                    f"You save £{annual:,.0f}/yr in business rates. "
                    f"If unclaimed since April 2023, backdated value is £{backdated:,.0f}."
                ),
                "color": "#4ade80",
                "action": "Apply now (takes 10 mins)",
                "action_url": "https://www.gov.uk/apply-for-business-rate-relief/small-business-rate-relief",
                "sbrr_annual": annual,
                "sbrr_backdated": backdated,
            })
        elif rv <= 15_000:
            taper = (15_000 - rv) / 3_000
            relief_pct = round(taper * 100)
            annual = round(rv * 0.382 * taper, 0)
            backdated = round(annual * 3, 0)
            cards.append({
                "type": "sbrr_tapered",
                "icon": "~",
                "title": f"ELIGIBLE: {relief_pct}% tapered SBRR (RV £{rv:,.0f})",
                "body": (
                    f"Tapered relief applies between £12k and £15k RV. "
                    f"At £{rv:,.0f} you get {relief_pct}% relief, saving £{annual:,.0f}/yr. "
                    f"Backdated to April 2023: £{backdated:,.0f}."
                ),
                "color": "#facc15",
                "action": "Apply now",
                "action_url": "https://www.gov.uk/apply-for-business-rate-relief/small-business-rate-relief",
                "sbrr_annual": annual,
                "sbrr_backdated": backdated,
            })
        else:
            cards.append({
                "type": "sbrr_ineligible",
                "icon": "✗",
                "title": f"SBRR not available at RV £{rv:,.0f}",
                "body": (
                    f"Small Business Rate Relief requires RV below £15,000. "
                    f"At £{rv:,.0f} you don't currently qualify. "
                    f"A successful VOA appeal to bring RV below £15k could unlock tapered relief."
                ),
                "color": "#f87171",
                "action": "Check your valuation",
                "action_url": "https://www.gov.uk/business-rates-valuation-account",
            })

    # ── 2. Total money on table (SBRR + grants) ───────────────────────────────
    eligible_grants   = [g for g in grants if g.get("eligibility") == "eligible"]
    likely_grants     = [g for g in grants if g.get("eligibility") == "likely"]
    grant_count       = len(eligible_grants) + len(likely_grants)
    if sbrr_saving > 0 or grant_count > 0:
        parts = []
        if sbrr_saving > 0:
            parts.append(f"£{sbrr_saving:,.0f}/yr SBRR")
        if grant_count > 0:
            parts.append(f"{grant_count} grant{'s' if grant_count != 1 else ''} ({len(eligible_grants)} confirmed eligible, {len(likely_grants)} likely)")
        cards.append({
            "type": "total",
            "icon": "£",
            "title": f"Total unclaimed: {' + '.join(parts)}",
            "body": (
                f"{name_label} has {len(eligible_grants) + len(likely_grants)} funding opportunities identified. "
                f"{'SBRR alone is worth £' + f'{sbrr_saving:,.0f}' + '/yr — It does not apply automatically. You must claim it. ' if sbrr_saving > 0 else ''}"
                f"{'Grants: ' + ', '.join(g['name'] for g in eligible_grants[:3]) + ('...' if len(eligible_grants) > 3 else '') if eligible_grants else ''}"
            ),
            "color": "#7c6af7",
        })

    # ── 3. Backdating urgency alert ───────────────────────────────────────────
    if rv > 0 and rv <= 15_000:
        if rv <= 12_000:
            annual_bd = round(rv * 0.382, 0)
        else:
            annual_bd = round(rv * 0.382 * (15_000 - rv) / 3_000, 0)
        backdated_3yr = annual_bd * 3
        cards.append({
            "type": "backdating",
            "icon": "!",
            "title": f"Claim £{backdated_3yr:,.0f} backdated to April 2023",
            "body": (
                f"SBRR is NOT applied automatically. You must contact your council and specifically ask to backdate to April 2023 "
                f"(start of the current rating list). That is 3 years of unclaimed relief worth £{backdated_3yr:,.0f}. "
                f"Deadline: councils can refuse to backdate beyond 6 years, so do not delay."
            ),
            "color": "#fb923c",
            "action": "Apply to your council",
            "action_url": "https://www.gov.uk/apply-for-business-rate-relief/small-business-rate-relief",
        })

    # ── 4. RV cliff warning ───────────────────────────────────────────────────
    if 12_000 < rv <= 13_500:
        gap = rv - 12_000
        cards.append({
            "type": "alert",
            "icon": "!",
            "title": f"£{gap:,.0f} above full-relief threshold. Consider a VOA appeal.",
            "body": (
                f"RV £{rv:,.0f} is just above £12,000. A successful 2026 revaluation appeal could drop you below £12k and unlock 100% SBRR, "
                f"saving an extra £{round(rv*0.382 - (rv-gap)*0.382):,.0f}/yr. "
                f"Appeal deadline: 31 March 2027."
            ),
            "color": "#facc15",
            "action": "Appeal your RV",
            "action_url": "https://www.gov.uk/business-rates-valuation-account",
        })
    elif 15_000 < rv <= 17_000:
        cards.append({
            "type": "alert",
            "icon": "!",
            "title": "Just above tapered relief. Appeal could unlock savings.",
            "body": (
                f"RV £{rv:,.0f} is above £15,000 so no SBRR applies. "
                f"An appeal to bring RV below £15k could unlock tapered relief worth up to £{round(15000*0.382*0.5):,.0f}/yr. "
                f"Deadline: 31 March 2027."
            ),
            "color": "#f97316",
            "action": "Appeal your RV",
            "action_url": "https://www.gov.uk/business-rates-valuation-account",
        })

    # ── 5. Deprivation / east London bonus grants alert ───────────────────────
    _DEPRIVED_BOROUGHS = {"hackney","tower hamlets","newham","barking and dagenham","haringey",
                          "waltham forest","lewisham","southwark","lambeth","islington"}
    _EAST_BOROUGHS = {"hackney","tower hamlets","newham","waltham forest","barking and dagenham",
                      "redbridge","havering","lewisham","greenwich"}
    if borough in _DEPRIVED_BOROUGHS or borough in _EAST_BOROUGHS:
        extra = []
        if borough in _EAST_BOROUGHS:
            extra.append("East London Business Place (ELBP) grant up to £10,000")
        if borough in _DEPRIVED_BOROUGHS:
            extra.append("UKSPF priority area (higher funding allocation)")
            extra.append("GLA Good Growth Fund eligibility unlocked")
        cards.append({
            "type": "location_bonus",
            "icon": "📍",
            "title": f"{borough.title()} unlocks extra funding",
            "body": f"Your location qualifies you for: {', '.join(extra)}. These are location-specific and not available to businesses in central/west London.",
            "color": "#34d399",
        })

    # ── 6. Sector peer comparison ─────────────────────────────────────────────
    if sector and rv > 0:
        try:
            peer_rvs = []
            with open(Path(__file__).parent.parent / "data" / "voa_london_index.csv") as f:
                for row in _csv.DictReader(f):
                    if row.get("sector","").lower() == sector:
                        b = row.get("borough","").lower()
                        if borough and b != borough:
                            continue
                        try:
                            peer_rvs.append(float(row["rateable_value"]))
                        except (ValueError, KeyError):
                            pass
                    if len(peer_rvs) >= 5000:
                        break
            if len(peer_rvs) >= 10:
                peer_rvs.sort()
                median = peer_rvs[len(peer_rvs)//2]
                pct = sum(1 for p in peer_rvs if p <= rv) / len(peer_rvs) * 100
                location = borough.title() if borough else "London"
                eligible_in_borough = sum(1 for p in peer_rvs if p <= 15000)
                if rv < median * 0.8:
                    verdict = f"You are in the bottom {pct:.0f}% for your sector by rateable value. Strong position for relief."
                    col = "#4ade80"
                elif rv > median * 1.3:
                    verdict = f"Your RV is above the median. A 2026 revaluation appeal against peers could reduce it."
                    col = "#f97316"
                else:
                    verdict = f"Your RV is near the median for {sector}s in {location}."
                    col = "#60a5fa"
                cards.append({
                    "type": "peer",
                    "icon": "=",
                    "title": f"vs {len(peer_rvs):,} {sector}s in {location}: median RV £{median:,.0f}",
                    "body": (
                        f"Your RV: £{rv:,.0f}. {verdict} "
                        f"{eligible_in_borough:,} of {len(peer_rvs):,} ({eligible_in_borough*100//len(peer_rvs)}%) "
                        f"{sector}s in {location} qualify for SBRR."
                    ),
                    "color": col,
                })
        except Exception:
            pass

    # ── 7. Named peer businesses at same postcode ────────────────────────────
    if postcode and sector and rv > 0:
        try:
            peers = []
            with open(Path(__file__).parent.parent / "data" / "voa_london_index.csv") as f:
                for row in _csv.DictReader(f):
                    if (row.get("postcode","").strip().upper() == postcode and
                            row.get("sector","").lower() == sector):
                        try:
                            prv = float(row["rateable_value"])
                        except (ValueError, KeyError):
                            continue
                        peers.append({
                            "address": row.get("address",""),
                            "rv": prv,
                            "eligible": prv <= 15000,
                            "saving": round(max(0, prv * 0.382 * (1 if prv <= 12000 else max(0, (15000-prv)/3000))), 0),
                        })
            if len(peers) >= 2:
                peers.sort(key=lambda p: p["rv"])
                eligible_peers = [p for p in peers if p["eligible"]]
                unclaimed_total = sum(p["saving"] for p in eligible_peers)
                cards.append({
                    "type":  "peers",
                    "icon":  "#",
                    "title": f"{len(peers)} {sector}s at your postcode, {len(eligible_peers)} SBRR-eligible",
                    "body":  (
                        f"RV range at {postcode}: £{peers[0]['rv']:,.0f} to £{peers[-1]['rv']:,.0f}. "
                        + (f"Estimated £{unclaimed_total:,.0f}/yr unclaimed among eligible businesses here." if eligible_peers else "None qualify for SBRR.")
                    ),
                    "color": "#a78bfa",
                    "peers": peers[:8],
                })
        except Exception:
            pass

    # ── 8. London-wide context ────────────────────────────────────────────────
    cards.append({
        "type": "stat",
        "icon": "*",
        "title": "£536M unclaimed across London",
        "body": (
            "117,188 London properties qualify for SBRR but most owners never applied. "
            "Relief is NOT automatic. Contact your council to claim it. "
            "STELLA has identified your eligibility so you can act today."
        ),
        "color": "#64748b",
    })

    return jsonify({"insights": cards})


@app.route("/api/priority-scan", methods=["POST"])
def priority_scan():
    """Return top unclaimed-money businesses for a borough or area."""
    import csv as _csv
    data    = request.json or {}
    borough = (data.get("borough") or "").strip().lower()
    limit   = min(int(data.get("limit", 20)), 50)

    # Load VOA properties eligible for SBRR in the target area
    eligible = []
    with open(Path(__file__).parent.parent / "data" / "voa_london_index.csv") as f:
        for row in _csv.DictReader(f):
            b = row.get("borough","").lower()
            if borough and b != borough:
                continue
            try:
                rv = float(row.get("rateable_value", 0) or 0)
            except (ValueError, TypeError):
                continue
            if rv <= 0 or rv > 15000:
                continue
            saving = rv * 0.382 if rv <= 12000 else rv * 0.382 * (15000 - rv) / 3000
            if saving <= 0:
                continue
            eligible.append({
                "address":  row.get("address", ""),
                "postcode": row.get("postcode", ""),
                "borough":  row.get("borough", ""),
                "sector":   row.get("sector", ""),
                "rv":       rv,
                "saving":   round(saving, 0),
                "backdated": round(saving * 3, 0),
                "uarn":     row.get("uarn", ""),
            })

    # Sort by saving descending
    eligible.sort(key=lambda x: -x["saving"])

    # Cross-match with CH companies at each postcode
    from data.ingest_companies_local import search_by_postcode
    results = []
    seen_postcodes: set = set()
    for prop in eligible:
        pc = prop["postcode"]
        if not pc:
            continue
        companies = []
        if pc not in seen_postcodes:
            seen_postcodes.add(pc)
            try:
                local = search_by_postcode(pc)
                companies = [{"name": c["name"], "sic": c.get("sic1",""), "number": c["company_number"]}
                             for c in local[:3]]
            except Exception:
                pass
        results.append({**prop, "companies": companies})
        if len(results) >= limit:
            break

    total_saving = sum(r["saving"] for r in results)
    return jsonify({
        "borough":      borough.title() if borough else "London",
        "count":        len(results),
        "total_saving": total_saving,
        "properties":   results,
    })


@app.route("/api/companies-at", methods=["POST"])
def companies_at():
    """Return Companies House records at a postcode. Local DB first, API fallback."""
    data = request.json or {}
    postcode = (data.get("postcode") or "").strip().upper()
    if not postcode:
        return jsonify({"companies": [], "total": 0})

    # ── Local index (offline / DGX Spark mode) ────────────────────────────────
    try:
        from data.ingest_companies_local import search_by_postcode
        local = search_by_postcode(postcode)
        if local:
            companies = [{
                "name":             r["name"],
                "number":           r["company_number"],
                "status":           r["status"],
                "sic_codes":        [s for s in [r.get("sic1",""), r.get("sic2","")] if s],
                "date_of_creation": r.get("date_of_creation", ""),
                "address":          r.get("address", ""),
                "source":           "local",
            } for r in local]
            return jsonify({"companies": companies, "total": len(companies), "source": "local"})
    except (ImportError, Exception):
        pass

    # ── Companies House API fallback ───────────────────────────────────────────
    if not CH_KEY:
        return jsonify({"companies": [], "total": 0, "error": "no_key"})

    import base64, urllib.request, urllib.parse, json as _json
    try:
        url = (
            "https://api.company-information.service.gov.uk/advanced-search/companies"
            f"?location={urllib.parse.quote(postcode)}&items_per_page=20"
        )
        token = base64.b64encode(f"{CH_KEY}:".encode()).decode()
        req = urllib.request.Request(url, headers={"Authorization": f"Basic {token}"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = _json.load(resp)
        companies = []
        for item in raw.get("items", []):
            addr = item.get("registered_office_address", {})
            companies.append({
                "name":             item.get("company_name", ""),
                "number":           item.get("company_number", ""),
                "status":           item.get("company_status", ""),
                "sic_codes":        item.get("sic_codes", []),
                "date_of_creation": item.get("date_of_creation", ""),
                "address": ", ".join(filter(None, [
                    addr.get("address_line_1", ""), addr.get("address_line_2", ""),
                    addr.get("locality", ""), addr.get("postal_code", ""),
                ])),
                "source": "api",
            })
        return jsonify({"companies": companies, "total": raw.get("hits", len(companies)), "source": "api"})
    except Exception as exc:
        return jsonify({"companies": [], "total": 0, "error": str(exc)})


@app.route("/api/grants", methods=["POST"])
def grants():
    data = request.json or {}
    from engines.rules_grants import match_grants
    matched = match_grants(
        sector=data.get("sector", "other"),
        sic_codes=data.get("sic_codes", []),
        borough=data.get("borough", ""),
        rateable_value=float(data.get("rateable_value", 0)),
        company_age_years=data.get("company_age_years"),
        company_type=data.get("company_type", ""),
        company_name=data.get("company_name", ""),
    )
    return jsonify({"grants": matched})


def _static_grants(sector: str, borough: str) -> list[dict]:
    """Curated always-on grants for London small businesses."""
    grants = [
        {
            "name": "UK Shared Prosperity Fund — Small Business Support",
            "value": "Up to £25,000",
            "who": "London small businesses, especially in priority areas",
            "action": "Contact your borough council's economic development team",
            "url": "https://www.gov.uk/government/publications/uk-shared-prosperity-fund-prospectus",
            "confidence": "high",
        },
        {
            "name": "Start Up Loan (British Business Bank)",
            "value": "£500–£25,000 at 6% fixed",
            "who": "Businesses trading under 3 years",
            "action": "Apply at startuploans.co.uk",
            "url": "https://www.startuploans.co.uk/",
            "confidence": "high",
        },
        {
            "name": "GLA Good Growth Fund",
            "value": "£100k–£2M (community/cultural focus)",
            "who": "Businesses in regeneration areas, community benefit",
            "action": "Check current rounds at london.gov.uk/programmes-strategies/arts-culture/funding",
            "url": "https://www.london.gov.uk/programmes-strategies/arts-culture/funding",
            "confidence": "medium",
        },
        {
            "name": "London Growth Hub — Business Support",
            "value": "Free advice + matched funding referral",
            "who": "All London SMBs",
            "action": "Register at londongrowthub.co.uk",
            "url": "https://www.londongrowthub.co.uk/",
            "confidence": "high",
        },
    ]
    if sector in ("cafe", "pub", "hospitality", "retail"):
        grants.append({
            "name": "Hospitality & Retail Energy Efficiency Grant",
            "value": "Up to £5,000 (varies by borough)",
            "who": "Food & drink and retail businesses, energy efficiency works",
            "action": "Contact your borough council's sustainability team",
            "url": "https://www.find-government-grants.service.gov.uk/",
            "confidence": "medium",
        })
    if "hackney" in borough.lower() or "tower hamlets" in borough.lower() or "newham" in borough.lower():
        grants.append({
            "name": "East London Business Place Grant",
            "value": "Up to £10,000",
            "who": "East London SMBs — Hackney, Tower Hamlets, Newham priority",
            "action": "Contact ELBP directly",
            "url": "https://elbp.co.uk/",
            "confidence": "medium",
        })
    return grants


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"STELLA running at http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=False)
