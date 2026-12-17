"""Grants made by major Jewish-giving foundations, read from their IRS e-filed returns.

Foundations list their grants on Form 990-PF (Part XV) or, for public charities, on
Schedule I of Form 990. The IRS posts the e-filed XML months after the year ends, so
these are gifts that were usually never announced. This script finds each foundation's
latest return in the IRS yearly indexes, pulls just that XML out of the IRS zip batches
(HTTP range requests, not the multi-GB zips), and writes every grant to irs_grants.json.

Usage: python irs_grants.py foundations.tsv out.json [--years 2025 2026]
foundations.tsv: EIN <tab> display name, one per line.
"""
import csv, io, json, sys, time, urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict

import zipfile_deflate64  # noqa: F401  (IRS zips use Deflate64)
from remotezip import RemoteZip

BASE = "https://apps.irs.gov/pub/epostcard/990/xml"
NS = {"i": "http://www.irs.gov/efile"}


def text(el, path):
    x = el.find(path, NS)
    return " ".join("".join(x.itertext()).split()) if x is not None else ""


def load_index(year):
    req = urllib.request.Request(f"{BASE}/{year}/index_{year}.csv", headers={"User-Agent": "Mozilla/5.0"})
    raw = urllib.request.urlopen(req, timeout=300).read().decode("latin-1")
    return csv.DictReader(io.StringIO(raw))


def grants_from(xml_bytes):
    root = ET.fromstring(xml_bytes)
    out = []
    # 990-PF, Part XV: grants paid during the year
    for g in root.findall(".//i:GrantOrContributionPdDurYrGrp", NS):
        name = text(g, "i:RecipientBusinessName") or text(g, "i:RecipientPersonNm")
        out.append({"recipient": name, "amount": int(float(text(g, "i:Amt") or 0)),
                    "purpose": text(g, "i:GrantOrContributionPurposeTxt"),
                    "city": text(g, ".//i:CityNm"), "state": text(g, ".//i:StateAbbreviationCd") or text(g, ".//i:CountryCd")})
    # Form 990, Schedule I: grants to organizations
    for g in root.findall(".//i:RecipientTable", NS):
        out.append({"recipient": text(g, "i:RecipientBusinessName"),
                    "amount": int(float(text(g, "i:CashGrantAmt") or 0)) + int(float(text(g, "i:NonCashAssistanceAmt") or 0)),
                    "purpose": text(g, "i:PurposeOfGrantTxt"),
                    "city": text(g, ".//i:CityNm"), "state": text(g, ".//i:StateAbbreviationCd") or text(g, ".//i:CountryCd")})
    return out


def main():
    ftsv, out_path = sys.argv[1], sys.argv[2]
    years = [int(y) for y in sys.argv[sys.argv.index("--years") + 1:]] if "--years" in sys.argv else [2025, 2026]
    names = {}
    for line in open(ftsv):
        if line.strip() and not line.startswith("#"):
            ein, name = line.rstrip("\n").split("\t")[:2]
            names[ein.lstrip("0")] = name.strip()
    best = {}
    for y in years:
        for r in load_index(y):
            e = r["EIN"].lstrip("0")
            if e in names and r["RETURN_TYPE"] in ("990PF", "990"):
                if e not in best or r["TAX_PERIOD"] > best[e]["TAX_PERIOD"]:
                    best[e] = dict(r, INDEX_YEAR=y)
    by_batch = defaultdict(list)
    for e, r in best.items():
        by_batch[(r["INDEX_YEAR"], r["XML_BATCH_ID"])].append(r)
    rows = []
    for (y, batch), filings in sorted(by_batch.items()):
        url = f"{BASE}/{y}/{batch}.zip"
        for attempt in range(3):
            try:
                with RemoteZip(url) as z:
                    members = {n.split("_")[0]: n for n in z.namelist()}
                    for r in filings:
                        m = members.get(r["OBJECT_ID"])
                        if not m:
                            print("missing in zip", r["TAXPAYER_NAME"], r["OBJECT_ID"], file=sys.stderr)
                            continue
                        for g in grants_from(z.read(m)):
                            rows.append(dict(g, foundation=names[r["EIN"].lstrip("0")], ein=r["EIN"],
                                             tax_period=r["TAX_PERIOD"], form=r["RETURN_TYPE"],
                                             filed=r["SUB_DATE"], object_id=r["OBJECT_ID"]))
                break
            except Exception as ex:  # network hiccup: retry the batch
                print("retry", batch, ex, file=sys.stderr)
                time.sleep(5)
    json.dump({"generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "filings": len(best), "grants": rows}, open(out_path, "w"), indent=0)
    print(f"{len(best)} filings, {len(rows)} grants, ${sum(g['amount'] for g in rows):,}")


if __name__ == "__main__":
    main()
