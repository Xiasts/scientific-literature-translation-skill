---
name: scientific-literature-translator
description: >
  Terminology-locked, paragraph-aligned scientific literature translation skill with deterministic
  multi-format segmentation, first-mention notation rules, complex syntax & negation/scope
  preservation, automated numerical/equation/citation/figure parity checks, and clean bilingual
  Markdown + /app/output/result.json export.
version: 2.0.0
tags: [literature-translation, terminology-consistency, bilingual-alignment, verification, scientific-writing]
---

# Scientific Literature Translator — 术语锁定、语义对齐与可核验双语翻译技能

本 Skill 面向科研文献精准翻译任务，严守**术语稳（全文同一概念零漂移，首现附规范英文/缩写）、段落全（严格 `P001..Pnnn` 一一映射，零漏译跳段）、关系准（长难句逻辑顺畅且否定/条件/数量词零丢失）、可核验（数值/公式/引用/图表编号自动化闭环核查）**四大核心指标。

> **容器路径约定**：评测容器固定于 `/skills/weekly-skill`，脚本通过 `python3 /skills/weekly-skill/scripts/{segment_document,verify_translation}.py` 调用。风格规范与常见失真排查见 [`references/ACADEMIC_TRANSLATION_STYLE_GUIDE.md`](references/ACADEMIC_TRANSLATION_STYLE_GUIDE.md)、[`references/USAGE.md`](references/USAGE.md)、[`references/EXAMPLES.md`](references/EXAMPLES.md) 与 [`references/FALLBACK_PLAYBOOK.md`](references/FALLBACK_PLAYBOOK.md)。

---

## 一、科研翻译四项核心工艺

1. **全篇术语锁定与首现规范**：
   - 先运行分段脚本抽出缩写/高频短语并固定 `/app/work/glossary.json`（含 `term_en`, `term_zh`, `aliases`, `first_seen`）；
   - 中文首现专业缩写一律写清 `中文全称（English Term, ABBR）`（例如 *“图神经网络（Graph Neural Network, GNN）”*），后续全文（含标题、摘要、图注、表头、正文、结论）统一使用同一个锁定中文译名，**严禁前段译“图神经网络”、后段偷懒写成“图网络”**。
2. **长难句学术重构与逻辑关系守恒**：
   - 遇到被动语态、定语从句嵌套、分词状语，先理清**实验主语 → 操作/模型 → 条件状语 → 实测结果**顺序再译为顺畅书面中文，严禁机翻腔；
   - **否定、条件与范围限定零遗漏**：原文中的 `not / without / unless / except / fail to / only / under these conditions` 必须在译文中明确兑现，**绝对禁止把“不依赖人工描述符”反译成“依赖人工描述符”**。
3. **数值、科学计数、公式与交叉编号 100% 等价**：
   - 小数、百分比（如 `28.4%`）、物理单位（如 `0.14 eV`）、科学计数法（如 `1e-4`）、公式号（`Eq. (1)` → `式 (1)`）、图表（`Fig. 1` → `图 1`、`Table 1` → `表 1`）及文献序号 `[1]` 严禁改写数值、四舍五入或丢失序号。
4. **早落盘 + 双交付（JSON 契约 + 可读译文 Markdown）**：
   - 预算 **64 次请求 / 900 秒 / 16384 tokens**。按 `chunks` 分批翻译，每批落盘含 `status="partial"` 与 `output_contract` 全字段的 `/app/output/result.json`，同时输出可直接阅读校对的 `/app/output/translation.md`。

---

## 二、标准执行流程（4 步闭环）

### Step 0 — 读取契约、目标语种与翻译范围
读取 `/input/case.json`、`task.md` 与 `/environment/resources.yaml`（若存在），锁定：`case_id`、输入文件/目录、目标语言（中译英 / 英译中）、要求翻译范围（全文或指定章节）及 **`output_contract` 全字段结构**。

### Step 1 — 版面顺序切段与术语线索抽取（1 条命令）
```bash
python3 /skills/weekly-skill/scripts/segment_document.py /input --out /app/work/segmented_doc.json --max-words-per-chunk 800
```
自动按 XY 阅读顺序拆分双栏 PDF、剥离页眉页脚/侧栏并输出 `paragraphs`（`P001...`）、`chunks` 与 `candidate_terms`。

### Step 2 — 锁定 `glossary`、分批双语翻译并增量落盘
1. 先确立全篇锁定词典 `/app/work/glossary.json`；
2. 逐 chunk 按 `P001...` 精细翻译，逐段附带 `para_id`, `section`, `page`, `original`, `translation`, `back_refs`, `uncertainty`；残缺扫描页或歧义缩写直接写入 `uncertainty` 与 `human_review_list`，绝不靠猜填空；
3. 写入 `/app/output/result.json` 与 `/app/output/translation.md`。

### Step 3 — 术语、数值与否定关系确定性校验（1 条命令收尾）
```bash
python3 /skills/weekly-skill/scripts/verify_translation.py \
  --result /app/output/result.json \
  --segmented /app/work/segmented_doc.json \
  --case /input/case.json
```
核验：`output_contract` 完整性、`bilingual_paragraphs` 覆盖率、术语一致性 `1.0`、以及所有数值/`Eq.`/`Fig.`/`Table`/`[N]`/否定词保真度。修复全部 `errors` 并确认最终诚实 `status` 后收尾。
