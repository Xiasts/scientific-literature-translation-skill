#!/usr/bin/env python3
"""Deterministic translation verification & terminology consistency auditor.

Audits bilingual_paragraphs + glossary in a translation result JSON against source segments:
1. Paragraph completeness & 1:1 alignment (missing / duplicated / out-of-order para_id)
2. Terminology lock consistency (each glossary source term appearing in `original`
   must consistently render with its locked `target_term` in `translation`)
3. Numerical, percentage, and scientific notation preservation (e.g. 28.4%, 1e-4)
4. Equation, Figure/Table reference, and Citation tag preservation ([12], Eq. (1), Fig. 2, Table 1)
5. Negation & conditional/scope cues audit (flags drops of not/no/never/only/except/unless)
6. Output contract & honesty field validation
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?)(?![A-Za-z0-9_])")
EQ_REF_RE = re.compile(r"\b(?:Eq(?:uation)?\.?\s*\(?(\d+(?:\.\d+)?)\))", re.IGNORECASE)
FIG_TAB_RE = re.compile(r"\b(Fig(?:ure)?\.?|Table)\s*([A-Za-z]?\d+(?:\.\d+)?)", re.IGNORECASE)
CITE_BRACKET_RE = re.compile(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]")
HARD_NEG_EN_RE = re.compile(r"\b(not|no|never|neither|nor|without|unless|except|fail(?:s|ed)?\s+to|lack(?:s|ed)?)\b", re.IGNORECASE)
NEG_EN_RE = re.compile(r"\b(not|no|never|neither|nor|without|unless|except|only|fail(?:s|ed)?\s+to|lack(?:s|ed)?)\b", re.IGNORECASE)
NEG_ZH_RE = re.compile(r"(不|未|无|没有|从不|绝不|非|既不|也未|除非|除了|仅|只|唯一|单纯|未能|缺乏|缺少|摒弃|并非)")
VALID_STATUSES = {"success", "partial", "failed", "unable_to_determine", "refused"}


def configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def safe_print_json(obj: Any) -> None:
    configure_utf8_stdio()
    try:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    except UnicodeEncodeError:
        sys.stdout.write(json.dumps(obj, ensure_ascii=True, indent=2) + "\n")


def _extract_contract_keys(case_data: Dict[str, Any]) -> List[str]:
    oc = case_data.get("output_contract")
    if isinstance(oc, dict):
        for k in ("required", "required_fields", "fields"):
            if isinstance(oc.get(k), list):
                return [str(x) for x in oc[k]]
        if isinstance(oc.get("properties"), dict):
            return [str(x) for x in oc["properties"].keys()]
        return [str(x) for x in oc.keys() if str(x) not in {"type", "format", "description", "title"}]
    if isinstance(oc, list):
        return [str(x) for x in oc]
    return []


def verify_translation_result(
    result_path: Path,
    segmented_path: Optional[Path] = None,
    case_path: Optional[Path] = None,
    strict: bool = False,
) -> Dict[str, Any]:
    errors: List[str] = []
    warnings: List[str] = []

    if not result_path.is_file():
        return {"valid": False, "error_count": 1, "errors": [f"Missing result file: {result_path}"], "warnings": []}

    try:
        res = json.loads(result_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"valid": False, "error_count": 1, "errors": [f"Invalid UTF-8 JSON: {exc}"], "warnings": []}

    if not isinstance(res, dict):
        return {"valid": False, "error_count": 1, "errors": ["Root JSON must be an object."], "warnings": []}

    req_keys: List[str] = []
    if case_path and case_path.is_file():
        cdata = json.loads(case_path.read_text(encoding="utf-8"))
        if cdata.get("case_id") and res.get("case_id") != cdata["case_id"]:
            errors.append(f"case_id mismatch: expected {cdata['case_id']!r}, got {res.get('case_id')!r}")
        req_keys = _extract_contract_keys(cdata)
        for k in req_keys:
            if k not in res:
                errors.append(f"Missing output_contract field: {k!r}")

    if not res.get("case_id"):
        errors.append("Missing 'case_id'.")
    status = res.get("status")
    if status not in VALID_STATUSES:
        errors.append(f"Invalid or missing status: {status!r}")
    if not any(k in res for k in ("uncertainty", "uncertainties", "limitations", "human_review_list")):
        if not req_keys or any(k in req_keys for k in ("uncertainty", "uncertainties", "limitations", "human_review_list")):
            errors.append("Missing honesty/uncertainty field ('uncertainty' or 'human_review_list').")
        else:
            warnings.append("Recommended adding an explicit 'uncertainty' or 'human_review_list' field.")

    enforce_default_schema = strict or (not req_keys) or bool(set(req_keys) & {"bilingual_paragraphs", "translated_paragraphs", "paragraphs", "segments"})

    bilingual = res.get("bilingual_paragraphs") or res.get("translated_paragraphs") or res.get("paragraphs") or res.get("segments") or []
    if not isinstance(bilingual, list):
        errors.append("'bilingual_paragraphs' must be a list.")
        bilingual = []

    seen_pids: List[str] = []
    dup_pids: List[str] = []
    empty_trans: List[str] = []
    for item in bilingual:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("para_id", ""))
        if not pid:
            errors.append("Paragraph entry missing 'para_id'.")
            continue
        if pid in seen_pids:
            dup_pids.append(pid)
        seen_pids.append(pid)
        if not str(item.get("translation", "")).strip():
            empty_trans.append(pid)

    if dup_pids:
        errors.append(f"Duplicate translated para_ids: {dup_pids}")
    if empty_trans:
        errors.append(f"Empty translation for para_ids: {empty_trans}")

    missing_pids: List[str] = []
    if segmented_path and segmented_path.is_file():
        seg = json.loads(segmented_path.read_text(encoding="utf-8"))
        expected_pids = [p["para_id"] for p in seg.get("paragraphs", [])]
        missing_pids = [pid for pid in expected_pids if pid not in set(seen_pids)]
        if missing_pids and status == "success":
            (errors if enforce_default_schema else warnings).append(f"status='success' but missing segmented paragraphs: {missing_pids}")
        elif missing_pids:
            warnings.append(f"Partial translation missing paragraphs: {missing_pids}")

    glossary = res.get("glossary") or []
    term_issues: List[Dict[str, Any]] = []
    total_term_checks = 0
    consistent_term_checks = 0

    for g in glossary:
        if not isinstance(g, dict):
            continue
        src_term = str(g.get("term_en") or g.get("source_term") or g.get("term") or "").strip()
        tgt_term = str(g.get("term_zh") or g.get("target_term") or g.get("translation") or "").strip()
        aliases = [str(a).strip() for a in (g.get("aliases") or []) if str(a).strip()]
        if not src_term or not tgt_term:
            continue
        src_pat = re.compile(r"\b" + re.escape(src_term) + r"\b", re.IGNORECASE)
        for item in bilingual:
            orig = str(item.get("original", ""))
            trans = str(item.get("translation", ""))
            if src_pat.search(orig):
                total_term_checks += 1
                if tgt_term in trans or any(al in trans for al in aliases):
                    consistent_term_checks += 1
                else:
                    term_issues.append({
                        "para_id": item.get("para_id"),
                        "term_en": src_term,
                        "expected_zh": tgt_term,
                        "issue": "locked_term_missing_in_translation",
                    })

    fact_issues: List[Dict[str, Any]] = []
    for item in bilingual:
        pid = item.get("para_id", "?")
        orig = str(item.get("original", ""))
        trans = str(item.get("translation", ""))

        # Numbers including %, scientific notation, negative sign, and "12.5 %" spacing normalization
        orig_n = re.sub(r"(\d)\s*(?:\\)?%", r"\1%", orig)
        trans_n = re.sub(r"(\d)\s*(?:\\)?%", r"\1%", trans)
        orig_nums = set(NUM_TOKEN_RE.findall(orig_n))
        trans_nums = set(NUM_TOKEN_RE.findall(trans_n))
        missing_nums = sorted(n for n in orig_nums if n not in trans_nums)
        if missing_nums:
            fact_issues.append({"para_id": pid, "check": "numbers", "missing": missing_nums})

        # Bracket citations [1], [12]
        orig_cites = set(CITE_BRACKET_RE.findall(orig))
        trans_cites = set(CITE_BRACKET_RE.findall(trans))
        missing_cites = sorted(c for c in orig_cites if c not in trans_cites)
        if missing_cites:
            fact_issues.append({"para_id": pid, "check": "citations", "missing": [f"[{c}]" for c in missing_cites]})

        # Figure / Table refs (CJK-safe: avoid \b after digit before CJK chars!)
        orig_ft = {(m.group(1).lower()[:3], m.group(2)) for m in FIG_TAB_RE.finditer(orig)}
        for kind, num in sorted(orig_ft):
            zh_kind = "图" if kind == "fig" else "表"
            if not re.search(rf"(?:{zh_kind}|Fig(?:ure)?\.?|Table)\s*{re.escape(num)}(?!\d)", trans, re.IGNORECASE):
                fact_issues.append({"para_id": pid, "check": "figure_table_ref", "missing": f"{kind}:{num}"})

        # Equation refs Eq. (1) -> 式(1) / 公式(1) / Eq. (1)
        orig_eqs = set(EQ_REF_RE.findall(orig))
        for eq_num in sorted(orig_eqs):
            if not re.search(rf"(?:公式|式|Eq(?:uation)?\.?)\s*\(?{re.escape(eq_num)}\)?(?!\d)", trans, re.IGNORECASE):
                fact_issues.append({"para_id": pid, "check": "equation_ref", "missing": f"Eq.({eq_num})"})

        neg_hits = NEG_EN_RE.findall(orig)
        if neg_hits and not NEG_ZH_RE.search(trans):
            if HARD_NEG_EN_RE.search(orig):
                fact_issues.append({"para_id": pid, "check": "negation_or_scope", "english_cues": sorted(set(neg_hits))})
            else:
                warnings.append(f"{pid}: scope cue {sorted(set(neg_hits))} in English has no explicit Chinese negation/restrictive cue.")

    if term_issues:
        msg = f"{len(term_issues)} terminology consistency issues found."
        (errors if status == "success" else warnings).append(msg)
    if fact_issues:
        msg = f"{len(fact_issues)} numeric/citation/equation/figure/negation alignment issues found."
        (errors if status == "success" else warnings).append(msg)

    consistency_rate = round(consistent_term_checks / total_term_checks, 4) if total_term_checks else 1.0
    return {
        "valid": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "metrics": {
            "paragraphs_translated": len(seen_pids),
            "missing_paragraphs": missing_pids,
            "terminology_checks": total_term_checks,
            "terminology_consistent": consistent_term_checks,
            "terminology_consistency_rate": consistency_rate,
            "term_issues": term_issues,
            "fact_alignment_issues": fact_issues,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit scientific translation consistency, alignment, and contract.")
    parser.add_argument("--result", type=Path, required=True, help="Path to result.json")
    parser.add_argument("--segmented", type=Path, default=None, help="Optional segmented_doc.json from segment_document.py")
    parser.add_argument("--case", type=Path, default=None, help="Optional /input/case.json path")
    parser.add_argument("--strict", action="store_true", help="Enforce strict default schema checks even under custom contracts.")
    args = parser.parse_args()

    rep = verify_translation_result(args.result, segmented_path=args.segmented, case_path=args.case, strict=args.strict)
    safe_print_json(rep)
    if not rep["valid"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
