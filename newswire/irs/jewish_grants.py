"""Keep the grants that went to Jewish or Israeli recipients, $100K and up.

Input: irs_grants.json from irs_grants.py. Output: {rows, meta} JSON for the eJP gifts
dashboard. A recipient counts when its name matches the pattern below (Jewish, Israeli,
Hebrew, Hillel, Chabad, Israeli universities and hospitals, "American Friends of", ...),
minus US hospitals whose names only sound Jewish (Mount Sinai, Cedars-Sinai, Beth Israel
Deaconess). Name matching misses recipients with neutral names and can let a few
non-Jewish ones through; the tracker's rules, not this list, decide what gets posted.

Usage: python jewish_grants.py irs_grants.json jewish_grants.json
"""
import calendar, json, re, sys

JEWISH = re.compile(
    r"(?i)jewish|hebrew|\bisrael|hillel|yeshiv|chabad|lubavitch|torah|talmud|synagog|\bcongregation\b"
    r"|\bkehil|\bbeth?\b|\bbeit\b|birthright|hadassah|technion|weizmann|bar[- ]ilan|tel aviv|ben[- ]gurion"
    r"|joint distribution|\bjdc\b|yad vashem|holocaust|shoah|aipac|anti-defamation|\bjcc\b|moishe|kollel"
    r"|agudath|b ?nai b|bnai|mitzvah|tzedak|sefaria|hartman|kosher|jerusalem|haifa|magen david|zion|rabbin"
    r"|\brabbi|keshet|\buja\b|uja |kehillah|mikvah|prizmah|limmud|tikvah|shaare|zedek|sheba|ichilov|sourasky"
    r"|hazon|yiddish|sephard|maccabi|ramah|\bjnf\b|jewish federations|american jewish|bnei|\bfidf\b"
    r"|friends of the israel|shalem|reichman|ariel univ|negev|american friends of")
NOT_JEWISH = re.compile(r"(?i)beth israel deaconess|beth israel lahey|mount sinai|cedars[- ]sinai")
MIN_AMOUNT = 100_000


def tidy(s):
    s = " ".join(str(s or "").split())
    return s.title() if s.isupper() else s


def main():
    src, out = sys.argv[1], sys.argv[2]
    d = json.load(open(src))
    rows = []
    for g in d["grants"]:
        name = g.get("recipient") or ""
        if g["amount"] < MIN_AMOUNT or not JEWISH.search(name) or NOT_JEWISH.search(name):
            continue
        tp = g["tax_period"]
        rows.append({
            "Foundation": g["foundation"], "Recipient": tidy(name), "Amount": g["amount"],
            "Purpose": tidy(g.get("purpose"))[:300], "City": tidy(g.get("city")), "State": g.get("state") or "",
            "Fiscal year": f"FY ending {calendar.month_abbr[int(tp[4:])]} {tp[:4]}", "Year end": f"{tp[:4]}-{tp[4:]}",
            "Form": g["form"], "Foundation EIN": g["ein"], "IRS filing ID": g["object_id"],
            # The foundation's page on ProPublica Nonprofit Explorer lists this return and its PDF.
            "Filing URL": f"https://projects.propublica.org/nonprofits/organizations/{g['ein'].lstrip('0')}",
        })
    rows.sort(key=lambda r: -r["Amount"])
    for i, r in enumerate(rows):
        r["Grant ID"] = f"{r['IRS filing ID']}-{i}"
    meta = [
        {"label": "jewish_grants.py", "value": open(__file__).read(), "type": "code", "lang": "python"},
        {"label": "irs_grants.py", "value": open(__file__.replace("jewish_grants.py", "irs_grants.py")).read(), "type": "code", "lang": "python"},
        {"label": "Input", "value": f"{src}: {d['filings']} IRS returns, {len(d['grants'])} grants, built {d['generated']}"},
        {"label": "Source", "value": "IRS Form 990-PF Part XV and Form 990 Schedule I e-file XML, apps.irs.gov/pub/epostcard/990/xml"},
    ]
    json.dump({"rows": rows, "meta": meta}, open(out, "w"))
    print(len(rows), "grants,", f"${sum(r['Amount'] for r in rows):,}")


if __name__ == "__main__":
    main()
