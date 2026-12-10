"""MusicXML -> print-quality PDF (Verovio engraving, printed by headless Edge/Chrome).
Usage: python engrave.py <score.musicxml> <out.pdf> <config.json>
config: {"title", "subtitle", "credit_left", "credit_right", "footer", "paper": "letter"|"a4"}
credits may hold two lines ("
"): e.g. composer above performer, as published arrangements do.
"""
import sys, os, json, subprocess, tempfile, html, pathlib
import verovio

xml, out_pdf, cfg_path = sys.argv[1:4]
cfg = json.load(open(cfg_path, encoding="utf-8"))
letter = cfg.get("paper", "letter") == "letter"
W, H = (2159, 2794) if letter else (2100, 2970)   # tenths of a millimetre
TOP1 = 480                                          # extra room on page 1 for the title block

def make_tk(first_page_margin):
    tk = verovio.toolkit()
    tk.setOptions({
        "pageWidth": W, "pageHeight": H, "scale": 42,
        "pageMarginTop": first_page_margin, "pageMarginBottom": 170,
        "pageMarginLeft": 150, "pageMarginRight": 150,
        "header": "none", "footer": "none", "breaks": "auto",
        "justifyVertically": True, "spacingSystem": 7, "spacingStaff": 9,
        "spacingLinear": 0.28, "spacingNonLinear": 0.62,
        "font": "Leipzig", "smuflTextFont": "embedded",
        "svgViewBox": True, "svgRemoveXlink": True,
        "lyricTopMinMargin": 2, "harmDist": 3,
        "condenseFirstPage": False,
    })
    tk.loadData(open(xml, encoding="utf-8").read())
    return tk

# Page 1 needs a tall top margin for the title; later pages do not. Render the whole score with the
# small margin for the page breaks, then re-render with a tall first page by laying out page 1 separately.
tk = make_tk(170)
tk_first = make_tk(TOP1)
n_first_layout = tk_first.getPageCount()
# use the tall-margin layout for page 1 only and the normal layout for the rest:
# find where page 1 of the tall layout ends, and start the normal layout from that measure.
mei = tk_first.getMEI({"pageNo": 1})
import re
first_page_measures = len(re.findall(r"<measure ", mei))
svgs = [tk_first.renderToSVG(1)]
full_mei = tk.getMEI()
# Re-render remaining measures: select measures after page 1 via the 'select' option
total_measures = len(re.findall(r"<measure ", full_mei))
if first_page_measures < total_measures:
    rest = make_tk(170)
    rest.select({"measureRange": f"{first_page_measures + 1}-end"})
    rest.redoLayout()
    for i in range(1, rest.getPageCount() + 1):
        svg = rest.renderToSVG(i)
        if i == 1:  # continuation page: no repeated time signature (only the opening one, once per
            # staff; a real meter change later on the page, a 2/4 bar from "bar_beats", stays)
            _xml_ms = re.findall(r"<measure\b.*?</measure>", open(xml, encoding="utf-8").read(), flags=re.S)
            _starts_with_change = first_page_measures < len(_xml_ms) and "<time" in _xml_ms[first_page_measures]
            if not _starts_with_change:
                svg = re.sub(r'<g id="[^"]*" class="meterSig">.*?</g>', '', svg, count=2, flags=re.S)
        svgs.append(svg)
print("pages:", len(svgs), "measures on p1:", first_page_measures, "total:", total_measures)

e = html.escape
pw, ph = ("8.5in", "11in") if letter else ("210mm", "297mm")
pages = []
for i, svg in enumerate(svgs, 1):
    head = ""
    if i == 1:
        head = f"""<div class="title">{e(cfg['title'])}</div>
<div class="subtitle">{e(cfg.get('subtitle', ''))}</div>
<div class="credits"><span>{e(cfg.get('credit_left', '')).replace(chr(10), '<br>')}</span><span style="text-align:right">{e(cfg.get('credit_right', '')).replace(chr(10), '<br>')}</span></div>"""
    else:
        head = f"""<div class="runhead"><span>{e(cfg['title'])}</span><span>{e(cfg.get('credit_right_short', ''))}</span></div>"""
    pages.append(f"""<section class="page">{head}<div class="music">{svg}</div>
<div class="footer"><span>{e(cfg.get('footer', ''))}</span><span>{i}</span></div></section>""")

doc = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
@page {{ size: {pw} {ph}; margin: 0; }}
html, body {{ margin: 0; padding: 0; }}
.page {{ position: relative; width: {pw}; height: {ph}; page-break-after: always; overflow: hidden; }}
.page:last-child {{ page-break-after: auto; }}
.music {{ position: absolute; inset: 0; }}
.music svg {{ width: 100%; height: 100%; }}
.title {{ position: absolute; top: 0.55in; width: 100%; text-align: center;
  font: 600 30pt 'Palatino Linotype', 'Book Antiqua', Georgia, serif; letter-spacing: 0.5pt; }}
.subtitle {{ position: absolute; top: 1.12in; width: 100%; text-align: center;
  font: italic 12pt 'Palatino Linotype', Georgia, serif; color: #222; }}
.credits {{ position: absolute; top: 1.5in; left: 0.6in; right: 0.6in; display: flex; justify-content: space-between;
  font: 10.5pt 'Palatino Linotype', Georgia, serif; }}
.runhead {{ position: absolute; top: 0.32in; left: 0.6in; right: 0.6in; display: flex; justify-content: space-between;
  font: italic 9pt 'Palatino Linotype', Georgia, serif; color: #444; }}
.footer {{ position: absolute; bottom: 0.3in; left: 0.6in; right: 0.6in; display: flex; justify-content: space-between;
  font: 8.5pt 'Palatino Linotype', Georgia, serif; color: #444; }}
</style></head><body>{''.join(pages)}</body></html>"""

tmp = tempfile.mkdtemp()
html_path = os.path.join(tmp, "score.html")
open(html_path, "w", encoding="utf-8").write(doc)
out_abs = os.path.abspath(out_pdf)
if os.path.exists(out_abs): os.remove(out_abs)
for browser in [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium"]:
    if not os.path.exists(browser): continue
    subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    f"--user-data-dir={os.path.join(tmp, 'profile_' + os.path.basename(browser))}",
                    f"--print-to-pdf={out_abs}", pathlib.Path(html_path).as_uri()],
                   capture_output=True, timeout=180)
    if os.path.exists(out_abs): break
print("wrote", out_abs, os.path.getsize(out_abs), "bytes")
