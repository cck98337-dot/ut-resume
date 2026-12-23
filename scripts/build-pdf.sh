#!/usr/bin/env bash
# 编译 LaTeX 简历为 PDF（备选路径；主路径见 SKILL.md 的 DOCX → PDF）。
# 用法: build-pdf.sh 文件.tex [tectonic|xelatex|latexmk]
# 行为:
#   - 先在临时目录编译并核验页数（1–3 页），通过后才覆盖目标 PDF；失败时保留原有 PDF。
#   - 成功后清理临时目录；失败时保留并打印路径，便于排查。
#   - 不再支持 pdflatex（无法正常处理中文）；latexmk 使用 -xelatex。
#   - 成功后用 pdffonts 列出嵌入字体，供字体核查使用。
set -euo pipefail

usage() { echo '用法: build-pdf.sh 文件.tex [tectonic|xelatex|latexmk]' >&2; exit 2; }
[[ $# -ge 1 && $# -le 2 && -f "$1" && "$1" == *.tex ]] || usage

dir="$(cd "$(dirname "$1")" && pwd)"
file="$(basename "$1")"
base="${file%.tex}"
engine="${2:-}"

if [[ -z "$engine" ]]; then
  for candidate in tectonic xelatex latexmk; do
    if command -v "$candidate" >/dev/null 2>&1; then engine="$candidate"; break; fi
  done
fi
case "$engine" in
  tectonic|xelatex|latexmk) ;;
  *) echo '未找到可用的 LaTeX 引擎（tectonic/xelatex/latexmk），或引擎参数无效。可改用 DOCX → PDF 主路径。' >&2; exit 2 ;;
esac
command -v "$engine" >/dev/null 2>&1 || { echo "找不到引擎: $engine" >&2; exit 2; }
command -v pdfinfo >/dev/null 2>&1 || { echo '需要 pdfinfo（poppler）才能核验页数' >&2; exit 2; }

tmp="$(mktemp -d "${TMPDIR:-/tmp}/ut-resume-build.XXXXXX")"
fail() { echo "$1（临时文件保留在 $tmp）" >&2; exit 1; }

cd "$dir"
case "$engine" in
  tectonic) tectonic --outdir "$tmp" "$file" || fail '编译失败' ;;
  xelatex)  # 跑两遍以解析交叉引用
    for _ in 1 2; do
      xelatex -interaction=nonstopmode -halt-on-error -output-directory="$tmp" "$file" >"$tmp/build.log" 2>&1 \
        || { tail -n 30 "$tmp/build.log" >&2; fail '编译失败'; }
    done ;;
  latexmk)  latexmk -xelatex -interaction=nonstopmode -halt-on-error -outdir="$tmp" "$file" || fail '编译失败' ;;
esac

[[ -f "$tmp/$base.pdf" ]] || fail '编译未生成 PDF'
pages="$(pdfinfo "$tmp/$base.pdf" | awk '/^Pages:/ {print $2}')"
[[ "$pages" =~ ^[0-9]+$ && "$pages" -gt 0 ]] || fail '无法读取 PDF 页数'
if (( pages > 3 )); then fail "共 $pages 页，超过三页，请调整内容后重新编译（未覆盖原有 PDF）"; fi

cp "$tmp/$base.pdf" "$dir/$base.pdf"
printf 'PDF: %s\n页数: %s\n引擎: %s\n' "$dir/$base.pdf" "$pages" "$engine"
if command -v pdffonts >/dev/null 2>&1; then
  echo '--- 嵌入字体 ---'
  pdffonts "$dir/$base.pdf"
fi
rm -rf "$tmp"
