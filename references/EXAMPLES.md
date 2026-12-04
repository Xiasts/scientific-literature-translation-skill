# 最小调用示例（仅作接口与流程示意）

> **声明**：以下全部输入与输出均为**自备构造示例（EXAMPLE）**，仅说明接口与数据结构，**不冒充任何平台正式测试案例**。

## 1. 示例输入 `/input/case.json`（【示例】）
```json
{
  "case_id": "trans-example-001",
  "input_file": "/input/demo_paper.md",
  "target_language": "zh-CN",
  "output_contract": {
    "required_fields": [
      "case_id",
      "status",
      "glossary",
      "bilingual_paragraphs",
      "verification_report",
      "uncertainty",
      "change_log"
    ]
  }
}
```

## 2. 调用命令
```bash
python3 /skills/weekly-skill/scripts/segment_document.py /input/demo_paper.md --out /app/work/segmented_doc.json
# 翻译并写入 /app/output/result.json 后校验：
python3 /skills/weekly-skill/scripts/verify_translation.py \
  --result /app/output/result.json \
  --segmented /app/work/segmented_doc.json \
  --case /input/case.json
```

## 3. 示例输出 `/app/output/result.json`（【示例 / EXAMPLE】）
```json
{
  "case_id": "trans-example-001",
  "status": "success",
  "glossary": [
    {
      "term_en": "attention mechanism",
      "term_zh": "注意力机制",
      "aliases": [],
      "first_seen": "P001",
      "source": "auto_extracted"
    }
  ],
  "bilingual_paragraphs": [
    {
      "para_id": "P001",
      "section": "Abstract",
      "page": 1,
      "original": "The model relies solely on the attention mechanism and does not use recurrence [1]. As shown in Fig. 1, BLEU reaches 28.4.",
      "translation": "该模型仅依赖注意力机制，并未采用循环结构 [1]。如图 1 所示，BLEU 达到 28.4。",
      "back_refs": ["[1]", "Fig. 1 -> 图 1"],
      "translation_notes": ["solely -> 仅；does not use -> 并未采用（保持否定限定关系）"],
      "uncertainty": "低"
    }
  ],
  "verification_report": {
    "terminology_consistency_rate": 1.0,
    "fact_alignment_issues": []
  },
  "uncertainty": [],
  "change_log": [
    "Segmented source via segment_document.py (1 paragraph).",
    "Locked glossary term 'attention mechanism' -> '注意力机制'.",
    "Verified via verify_translation.py (0 errors, 0 warnings)."
  ]
}
```
