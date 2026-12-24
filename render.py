"""Inject data/dashboard.json into template.html -> index.html.

index.html is the page GitHub Pages serves. Exact GPS start coordinates are
dropped here: the page never uses them, and on a public site they would show
where your runs start (often home).
"""
import json, os
BASE = os.path.dirname(os.path.abspath(__file__))
PRIVATE_FIELDS = ("lat", "lon")

tpl = open(os.path.join(BASE, "template.html")).read()
data = json.load(open(os.path.join(BASE, "data", "dashboard.json")))
for a in data.get("activities", []):
    for k in PRIVATE_FIELDS:
        a.pop(k, None)
# escape < so a stray sequence can't close the inline <script>
blob = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
out = os.path.join(BASE, "index.html")
open(out, "w").write(tpl.replace("__DASHBOARD_DATA__", blob))
print(f"Wrote {out} ({os.path.getsize(out)/1024:.0f} KB) "
      f"-- {len(data['activities'])} activities"
      f"{' [SAMPLE DATA]' if data.get('sample') else ''}")
