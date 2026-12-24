"""Inject data/dashboard.json into the page templates.

  template.html           -> index.html     (the ledger: calendar, load, weekly totals)
  workouts_template.html  -> workouts.html  (detected repeat workouts)

The workouts page reuses the ledger's stylesheet (copied from template.html's
<style> block) so the two pages always match. Exact GPS start coordinates are
dropped here: the pages never use them, and on a public site they would show
where your runs start (often home).
"""
import json, os, re
BASE = os.path.dirname(os.path.abspath(__file__))
PRIVATE_FIELDS = ("lat", "lon")

data = json.load(open(os.path.join(BASE, "data", "dashboard.json")))
for a in data.get("activities", []):
    for k in PRIVATE_FIELDS:
        a.pop(k, None)
# escape < so a stray sequence can't close the inline <script>
blob = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")

main_tpl = open(os.path.join(BASE, "template.html")).read()
base_style = re.search(r"<style>(.*?)</style>", main_tpl, re.S).group(1)

pages = [("template.html", "index.html"), ("workouts_template.html", "workouts.html")]
for src, dst in pages:
    tpl = open(os.path.join(BASE, src)).read()
    html = tpl.replace("__BASE_STYLE__", base_style).replace("__DASHBOARD_DATA__", blob)
    out = os.path.join(BASE, dst)
    open(out, "w").write(html)
    print(f"Wrote {out} ({os.path.getsize(out)/1024:.0f} KB)")

print(f"{len(data['activities'])} activities, {len(data.get('workouts', []))} workouts"
      f"{' [SAMPLE DATA]' if data.get('sample') else ''}")
