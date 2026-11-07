#!/usr/bin/env bash
P="/mnt/c/Users/32137/Desktop/产品开发实践/playmate-graph/docs/实验报告.pdf"
echo "=== 文件 ==="
ls -lh "$P" | awk '{print "  " $5}'
file "$P" 2>/dev/null | sed 's/^/  /'

echo
echo "=== 页数 ==="
if command -v pdfinfo >/dev/null 2>&1; then
  pdfinfo "$P" 2>/dev/null | grep -E 'Pages|Page size|Title' | sed 's/^/  /'
else
  python3 - "$P" <<'PY'
import sys, re
d = open(sys.argv[1], 'rb').read()
n = len(re.findall(rb'/Type\s*/Page[^s]', d))
print(f"  页数（计数）: {n}")
print(f"  版本: {d[:8].decode('latin1')}")
PY
fi

echo
echo "=== 渲染首页为图片 ==="
if command -v pdftoppm >/dev/null 2>&1; then
  pdftoppm -png -r 110 -f 1 -l 1 "$P" /tmp/rpt 2>/dev/null && ls -lh /tmp/rpt*.png | awk '{print "  " $9 "  " $5}'
elif python3 -c "import fitz" 2>/dev/null; then
  python3 - "$P" <<'PY'
import sys, fitz
d = fitz.open(sys.argv[1])
print(f"  页数: {d.page_count}")
p = d[0].get_pixmap(dpi=110)
p.save('/tmp/rpt-1.png')
print(f"  已渲染 /tmp/rpt-1.png  {p.width}x{p.height}")
PY
else
  echo "  无 pdftoppm / pymupdf"
fi
