"""Render PDF pages to PNG for proofreading.  Usage: python proof_pages.py <score.pdf> <out_dir> [dpi]"""
import sys, os, pymupdf
d = pymupdf.open(sys.argv[1]); os.makedirs(sys.argv[2], exist_ok=True)
dpi = int(sys.argv[3]) if len(sys.argv) > 3 else 100
for i, p in enumerate(d, 1): p.get_pixmap(dpi=dpi).save(os.path.join(sys.argv[2], f"page{i}.png"))
print(len(d), "pages")
