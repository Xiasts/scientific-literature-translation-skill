# 使用与方法说明（USAGE）

## 1. 适用场景与核心能力
- **聚焦方向**：术语全篇锁定 + 段落级双语严格对齐 + 数值/单位/公式/引用/否定词确定性审计。
- **适用输入**：支持 `.pdf`（单栏/双栏自动 XY 重排、去页眉页脚、修复断行连字符）、`.docx`（内置 `word/document.xml` 解析）、`.md`、`.txt`、`.tex` 与结构化 `.json`，或直接传入 `/input` 目录自动扫描。
- **双交付产物**：写入 `/app/output/result.json`（保留 `/input/case.json` `output_contract` 全字段），并同步输出可读 Markdown 双语/译文稿至 `/app/output/`。

## 2. 依赖与环境探测
- **零外部包强依赖**：仅依赖 Python ≥ 3.8 标准库即可完成 `.docx`/`.md`/`.txt`/`.json` 切段抽词与全部核验逻辑。
- **PDF 后端自动选择**：处理 `.pdf` 时优先探测容器内 `pymupdf` (`fitz`)，缺失时无缝回退至 Poppler `pdftotext -bbox-layout`。

## 3. 标准调用步骤与自查门禁
1. **切段与抽词**：
   ```bash
   python3 /skills/weekly-skill/scripts/segment_document.py /input --out /app/work/segmented_doc.json --max-words-per-chunk 800
   ```
   获取 `para_id` 段落清单、翻页/跨栏重排结果、`chunks` 批次与自动抽取的 `candidate_terms`。
2. **锁定全局术语表**：建立 `/app/work/glossary.json`（`term_en`, `term_zh`, `aliases`, `first_seen`），覆盖标题、摘要、正文与图表题注。
3. **分批翻译与增量落盘**：每译完 1–2 个 chunk 更新 `/app/output/result.json`（先标 `status="partial"`），严格保持 `para_id`、`Eq.(N) -> 式(N)`、`Fig. N -> 图 N`、科学计数法（如 `1e-4`）与否定限定词。
4. **一致性与事实核验**：
   ```bash
   python3 /skills/weekly-skill/scripts/verify_translation.py \
     --result /app/output/result.json \
     --segmented /app/work/segmented_doc.json \
     --case /input/case.json
   ```
   确认 `"valid": true`、`error_count == 0`、`terminology_consistency_rate == 1.0` 且 `fact_alignment_issues == []` 后交付。

## 4. 限制说明
- 规则核验器不理解跨句深层专业修辞；遇到图像型复杂公式或扫描模糊区域，须结合原文页码在 `human_review_list` 与 `uncertainty` 明示人工复核边界。
