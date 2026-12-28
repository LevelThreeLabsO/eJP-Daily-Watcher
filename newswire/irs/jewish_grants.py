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

# A rough type of cause, by the recipient's name and the stated purpose, so the dashboard can be
# filtered. First match wins; "Other Jewish causes" catches the rest. Name-based, so a few land oddly.
CATEGORIES = [
    ("JCCs", r"(?i)\bjcc\b|jewish community center|community centers association"),
    ("Overseas Jewish communities", r"(?i)joint distribution|\bjdc\b|european jewish|federation of jewish communities|\bfjc\b|kiev|kyiv|dnipro|odessa|kharkov|world jewish relief|hias|chabad of the cis"),
    ("Campus", r"(?i)hillel(?! yaffe| day| torah| academy)|on campus|chabad on campus|israel on campus|campus|college|student"),
    ("Israeli universities and research", r"(?i)hebrew univ|technion|weizmann|bar[- ]ilan|tel aviv univ|ben[- ]gurion|haifa univ|reichman|ariel univ|shalem|science foundation|research"),
    ("Hospitals and health", r"(?i)hospital|medical|hadassah|sheba|shaare zedek|ichilov|sourasky|magen david|health|laniado|rambam"),
    ("Federations and community funds", r"(?i)federation|jewish united fund|uja|combined jewish|community foundation|communal fund|jewish foundation|endowment fund|pef israel|keshet|donor advised"),
    ("Day schools and education", r"(?i)day school|yeshiv|school|academy|torah|talmud|kollel|jewish education|prizmah|sefaria|pardes|hartman|education"),
    ("Synagogues and Chabad", r"(?i)congregation|synagog|temple|chabad|lubavitch|shul|beth |beit "),
    ("Camps and youth", r"(?i)camp|ramah|youth|bbyo|birthright|moishe|honeymoon israel|scouts|maccabi|ncsy"),
    ("Antisemitism and advocacy", r"(?i)anti-defamation|\badl\b|american jewish committee|aipac|american israel education|standwithus|israel emergency|christians united|antisemit|jewish council for public|jcrc|community relations"),
    ("Holocaust and memory", r"(?i)holocaust|shoah|yad vashem|claims conference|museum of jewish|jewish heritage|jewish history|memorial"),
    ("Social services and aging", r"(?i)family service|family & children|children's services|human service|poverty|aged|elder|senior|housing|free loan|hias|jewish family|seniorlife|latet|rape crisis"),
    ("Israel: other", r"(?i)israel|jerusalem|tel aviv|haifa|negev|galilee|jewish agency|jnf|keren"),
]
CAT_RES = [(name, re.compile(rx)) for name, rx in CATEGORIES]
US_STATES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR".split())


def category(name, purpose):
    for cat, rx in CAT_RES:
        if rx.search(name) or (cat not in ("Synagogues and Chabad",) and rx.search(purpose or "")):
            return cat
    return "Other Jewish causes"


def region(state, name):
    s = (state or "").upper()
    if s == "IS" or s == "IL" and not name:
        return "Israel"
    if s in US_STATES:
        return "In Israel, via a U.S. group" if re.search(r"(?i)israel|jerusalem|tel aviv|technion|weizmann|bar[- ]ilan|hebrew univ|ben[- ]gurion|shaare zedek|sheba|hadassah|magen david|pef israel", name) else "United States"
    return "Israel" if s == "IS" else ("Elsewhere" if s else "Not stated")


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
            # Paid in: the foundation's fiscal year in which it paid the grant. Made public: the year the
            # IRS processed and posted the return, usually 6 to 18 months after that fiscal year ends.
            "Paid in": f"FY ending {calendar.month_abbr[int(tp[4:])]} {tp[:4]}", "Made public": str(g.get("filed") or ""),
            "Category": category(name, g.get("purpose")), "Region": region(g.get("state"), name),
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
