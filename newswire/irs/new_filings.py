"""List grants from IRS returns that weren't in the previous jewish_grants.json.

Usage: python new_filings.py old.json new.json out.json
Writes {"checked", "new_filings": [...foundation names], "grants": [...rows, biggest first]}.
"""
import json, sys, time

old = {r["IRS filing ID"] for r in json.load(open(sys.argv[1]))["rows"]} if sys.argv[1] != "-" else set()
new = json.load(open(sys.argv[2]))["rows"]
fresh = [r for r in new if r["IRS filing ID"] not in old]
json.dump({"checked": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "new_filings": sorted({r["Foundation"] for r in fresh}),
           "grants": sorted(fresh, key=lambda r: -r["Amount"])}, open(sys.argv[3], "w"), indent=0)
print(len(fresh), "grants in", len({r["IRS filing ID"] for r in fresh}), "new filings")
