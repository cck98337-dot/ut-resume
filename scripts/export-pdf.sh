#!/usr/bin/env bash
# 用 macOS 的 Pages 把可编辑稿（.docx 或 .pages）导出为 PDF，并核验页数和嵌入字体。
# 用法: export-pdf.sh 输入.docx|输入.pages [输出.pdf]
#       export-pdf.sh 输入.pages --docx [输出.docx]   # 把 .pages 导出为 DOCX（供 check-deliverables.py 使用）
# 说明: 首次运行 macOS 可能弹出"允许控制 Pages"的自动化授权提示，需要用户确认。
set -euo pipefail

usage() {
  echo '用法: export-pdf.sh 输入.docx|输入.pages [输出.pdf]' >&2
  echo '      export-pdf.sh 输入.pages --docx [输出.docx]' >&2
  exit 2
}
[[ $# -ge 1 && -f "$1" ]] || usage
[[ "$(uname)" == Darwin ]] || { echo '此脚本依赖 macOS 的 Pages' >&2; exit 2; }
[[ -d /Applications/Pages.app || -d "$HOME/Applications/Pages.app" ]] || { echo '未安装 Pages' >&2; exit 2; }

in="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
case "$in" in *.docx|*.pages) ;; *) usage ;; esac
format=PDF
ext=pdf
if [[ "${2:-}" == "--docx" ]]; then
  [[ "$in" == *.pages ]] || usage
  format='Microsoft Word'; ext=docx; shift
fi
out="${2:-${in%.*}.$ext}"
out="$(cd "$(dirname "$out")" && pwd)/$(basename "$out")"
[[ "$out" == "$in" ]] && { echo '输出文件不能覆盖输入文件' >&2; exit 2; }

tmp="$(mktemp -d "${TMPDIR:-/tmp}/ut-resume-export.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT
result="$tmp/result.$ext"

osascript - "$in" "$result" <<OSA
on run argv
  set src to POSIX file (item 1 of argv)
  set dst to POSIX file (item 2 of argv)
  tell application "Pages"
    set theDoc to open src
    try
      export theDoc to dst as $format
    on error errMsg
      close theDoc saving no
      error errMsg
    end try
    close theDoc saving no
  end tell
end run
OSA

[[ -s "$result" ]] || { echo 'Pages 未生成输出文件' >&2; exit 1; }

if [[ "$ext" == pdf ]]; then
  command -v pdfinfo >/dev/null 2>&1 || { echo '需要 pdfinfo（poppler）才能核验页数' >&2; exit 2; }
  pages="$(pdfinfo "$result" | awk '/^Pages:/ {print $2}')"
  [[ "$pages" =~ ^[0-9]+$ && "$pages" -gt 0 ]] || { echo '无法读取 PDF 页数' >&2; exit 1; }
  if (( pages > 3 )); then echo "共 $pages 页，超过三页，请调整内容后重新导出（未写入输出文件）" >&2; exit 1; fi
fi

cp "$result" "$out"
echo "输出: $out"
if [[ "$ext" == pdf ]]; then
  echo "页数: $pages"
  if command -v pdffonts >/dev/null 2>&1; then echo '--- 嵌入字体 ---'; pdffonts "$out"; fi
fi
