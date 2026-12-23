# ut-resume

根据具体职位描述（JD）定制已有简历的 AI Agent Skill：完成可复核的岗位匹配评分与差距分析，在严格事实守恒的前提下生成岗位专属简历，并交付 **PDF** 与 **Pages 可打开的可编辑文件（DOCX / Pages）**。

> 适用于“按 JD 改简历”“简历岗位匹配”“简历评分”“针对这个岗位优化简历”等场景；不用于从零编造无素材简历，也不自动投递。

## 核心特性

- **事实守恒与可追溯**：绝不编造或夸大经历、职务、日期、技能、业绩或年限；所有改写须对应原简历原文或用户明确确认，交付前通过事实审计表逐条复核。
- **可复核的匹配评分与 JD 覆盖校验**：将 JD 拆解为原子要求清单，按权重（`core=2` / `general=1` / `bonus=0.5`）计算确定性启发式匹配分；明确区分「证据不足（`unknown`）」与「明确不满足（`not_met`）」，并校验 JD 覆盖率与近似重复项。
- **保留原稿风格与版式**：支持探测 DOCX 原稿各段样式、字体与字重分布，保留多字体混用关系；通过精简冗余而非缩小字号来控制页数（1–3 页）。
- **端到端交付核查**：主路径通过 macOS Pages 从最终可编辑稿导出 PDF，并用脚本逐字符比对 DOCX 与 PDF 的正文内容、字体族与字重，结合 `pdftoppm` 逐页渲染目视检查。

## 目录结构

```text
ut-resume/
├── SKILL.md                       # Skill 入口规范、硬性约束与 7 步工作流
├── references/
│   ├── scoring.md                 # JD 覆盖、评分规则、状态语义与去重规范
│   ├── writing.md                 # 事实守恒的改写、排序、精简与命名规范
│   ├── format.md                  # 页数、字体/字重保留与 DOCX/Pages/LaTeX 导出
│   ├── verification.md            # 交付前核查清单与脚本能力边界
│   └── report-template.md         # 最终结构化汇报模板（含事实审计表）
├── scripts/
│   ├── score.py                   # 确定性岗位匹配分与 JD 覆盖校验脚本
│   ├── export-pdf.sh              # 调用 macOS Pages 导出 PDF / DOCX 并校验页数
│   ├── build-pdf.sh               # 备选：LaTeX 编译脚本（tectonic/xelatex/latexmk）
│   └── check-deliverables.py      # DOCX 样式探测与 DOCX/PDF 逐字符一致性检查
├── examples/
│   └── score-input.json           # 评分脚本输入示例
└── tests/
    ├── test_score.py              # score.py 单元测试
    └── test_check_deliverables.py # check-deliverables.py 单元测试
```

## 安装与使用

将本仓库克隆到你的 Agent Skills 目录（例如 Codex 的 `~/.codex/skills/ut-resume`）：

```bash
git clone https://github.com/cck98337-dot/ut-resume.git ~/.codex/skills/ut-resume
```

在支持 Skill 的 Agent 中提供原简历与目标 JD，即可触发 `ut-resume` 工作流。

## 脚本用法

### 1. 岗位匹配评分与 JD 覆盖检查

```bash
python3 scripts/score.py examples/score-input.json --strict
```

### 2. 探测原稿 DOCX 字体与样式分布

```bash
python3 scripts/check-deliverables.py --inspect-docx 原稿.docx
```

### 3. 通过 macOS Pages 导出 PDF（主路径）

```bash
./scripts/export-pdf.sh 新版.docx 新版.pdf
# 或将 .pages 转为 .docx 以便核查：
./scripts/export-pdf.sh 原稿.pages --docx 原稿.docx
```

### 4. 校验 DOCX 与 PDF 一致性

```bash
python3 scripts/check-deliverables.py 新版.docx 新版.pdf
```

### 5. LaTeX 编译（备选路径）

```bash
./scripts/build-pdf.sh 简历.tex
```

## 环境依赖

- **主路径**：macOS + Apple Pages + `python3`（脚本零第三方依赖）+ `poppler`（`brew install poppler`，提供 `pdfinfo` / `pdffonts` / `pdftotext` / `pdftohtml` / `pdftoppm`）
- **可选**：编辑 DOCX 时可使用 `python-docx`；走 LaTeX 备选路径时需要 `tectonic`、`xelatex` 或 `latexmk`。

## 运行测试

```bash
python3 -m unittest discover -s tests
```
