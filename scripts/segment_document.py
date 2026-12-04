#!/usr/bin/env python3
"""Segment scientific documents (PDF, Markdown, TXT, JSON) into stable numbered
paragraphs with section/page provenance, chunking batches with overlap context
and extracting candidate domain terminology for translation consistency.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SECTION_RE = re.compile(r"^(?:#{1,4}\s+\S+|(?:\d+(?:\.\d+){0,3}\.?|[IVXLCDM]+\.)\s+[A-Z\u4e00-\u9fff]\S*|Abstract\b|References\b|Appendix\b)", re.IGNORECASE)
ABBREV_PAIR_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9\- ]{3,50}?)\s*\(([A-Z][A-Za-z0-9\-]{1,12})\)")
ACRONYM_RE = re.compile(r"\b[A-Z]{2,}(?:-[A-Z0-9]+)?\b")
PAGE_NUM_RE = re.compile(r"^(?:-?\s*\d{1,4}\s*-?|page\s+\d+(?:\s+of\s+\d+)?)$", re.IGNORECASE)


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


def _extract_pdf_paragraphs(pdf_path: Path) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Extract reading-order paragraphs from PDF using fitz or pdftotext -bbox-layout."""
    anomalies: List[Dict[str, Any]] = []
    if importlib.util.find_spec("pymupdf") is not None or importlib.util.find_spec("fitz") is not None:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore

        doc = fitz.open(str(pdf_path))
        if doc.is_encrypted and not doc.authenticate(""):
            raise PermissionError("PDF is password-encrypted.")
        paras: List[Dict[str, Any]] = []
        for pno in range(len(doc)):
            page = doc[pno]
            rot_mat = page.rotation_matrix if page.rotation % 360 != 0 else None
            w = float(page.rect.width)
            blocks = page.get_text("blocks", sort=True)
            # Group column-wise left then right when 2-column blocks exist
            text_blocks = []
            for b in blocks:
                if len(b) >= 7 and b[6] == 0:
                    r = fitz.Rect(b[:4])
                    if rot_mat is not None:
                        r = r * rot_mat
                    if (r.y1 - r.y0) > 2.5 * max(1.0, r.x1 - r.x0) and (r.x1 <= 0.09 * w or r.x0 >= 0.91 * w):
                        continue
                    txt = re.sub(r"\s+", " ", (b[4] or "").replace("-\n", "").replace("\n", " ")).strip()
                    if txt:
                        text_blocks.append((float(r.x0), float(r.y0), float(r.x1), float(r.y1), txt))
            if not text_blocks:
                anomalies.append({"type": "low_text_or_scanned_page", "page": pno + 1})
                continue
            mid = w * 0.5
            # Simple column split for blocks not crossing midline
            ordered = _order_blocks_xy(text_blocks, w)
            for x0, y0, x1, y1, txt in ordered:
                paras.append({"page": pno + 1, "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)], "text": txt})
        doc.close()
        return paras, {"backend": "fitz", "anomalies": anomalies}

    if shutil.which("pdftotext"):
        proc = subprocess.run(
            ["pdftotext", "-bbox-layout", "-enc", "UTF-8", str(pdf_path), "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )
        if proc.returncode != 0:
            err = (proc.stderr or "").strip()
            if "encrypted" in err.lower() or "password" in err.lower():
                raise PermissionError(err)
            raise RuntimeError(err)
        root = ET.fromstring(ILLEGAL_XML_RE.sub("", proc.stdout))
        paras = []
        for pno, page_el in enumerate((el for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "page"), 1):
            w = float(page_el.attrib.get("width", "612"))
            h = float(page_el.attrib.get("height", "792"))
            raw_blocks: List[Tuple[float, float, float, float, str]] = []
            for blk_el in page_el.iter():
                if blk_el.tag.rsplit("}", 1)[-1] != "block":
                    continue
                lines_txt: List[str] = []
                bx0 = float(blk_el.attrib.get("xMin", "0"))
                by0 = float(blk_el.attrib.get("yMin", "0"))
                bx1 = float(blk_el.attrib.get("xMax", "0"))
                by1 = float(blk_el.attrib.get("yMax", "0"))
                for ln_el in blk_el:
                    if ln_el.tag.rsplit("}", 1)[-1] != "line":
                        continue
                    ws = ["".join(wd.itertext()).strip() for wd in ln_el if wd.tag.rsplit("}", 1)[-1] == "word"]
                    lt = " ".join(x for x in ws if x)
                    if lt:
                        lines_txt.append(lt)
                if not lines_txt:
                    continue
                joined = lines_txt[0]
                for nxt in lines_txt[1:]:
                    if joined.endswith("-") and len(joined) >= 2 and joined[-2].isalpha() and nxt[0].islower():
                        joined = joined[:-1] + nxt
                    else:
                        joined += " " + nxt
                if (by0 <= 0.08 * h or by1 >= 0.92 * h) and PAGE_NUM_RE.match(joined):
                    continue
                raw_blocks.append((bx0, by0, bx1, by1, joined))
            if not raw_blocks:
                anomalies.append({"type": "low_text_or_scanned_page", "page": pno})
                continue
            for x0, y0, x1, y1, txt in _order_blocks_xy(raw_blocks, w):
                paras.append({"page": pno, "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)], "text": txt})
        return paras, {"backend": "pdftotext_bbox", "anomalies": anomalies}

    raise RuntimeError("No PDF extraction tool (fitz or pdftotext) available.")


def _order_blocks_xy(blocks: List[Tuple[float, float, float, float, str]], page_w: float) -> List[Tuple[float, float, float, float, str]]:
    mid = page_w * 0.5
    narrow_l = [b for b in blocks if b[2] < mid + 8]
    narrow_r = [b for b in blocks if b[0] > mid - 8]
    if len(narrow_l) < 2 or len(narrow_r) < 2:
        return sorted(blocks, key=lambda b: (b[1], b[0]))
    # Split around full-width spanning blocks by y
    ordered: List[Tuple[float, float, float, float, str]] = []
    cur_col_pool: List[Tuple[float, float, float, float, str]] = []
    for b in sorted(blocks, key=lambda x: (x[1], x[0])):
        is_span = b[0] < page_w * 0.38 and b[2] > page_w * 0.62
        if is_span:
            if cur_col_pool:
                left = sorted([x for x in cur_col_pool if (x[0] + x[2]) / 2.0 < mid], key=lambda x: x[1])
                right = sorted([x for x in cur_col_pool if (x[0] + x[2]) / 2.0 >= mid], key=lambda x: x[1])
                ordered.extend(left)
                ordered.extend(right)
                cur_col_pool = []
            ordered.append(b)
        else:
            cur_col_pool.append(b)
    if cur_col_pool:
        left = sorted([x for x in cur_col_pool if (x[0] + x[2]) / 2.0 < mid], key=lambda x: x[1])
        right = sorted([x for x in cur_col_pool if (x[0] + x[2]) / 2.0 >= mid], key=lambda x: x[1])
        ordered.extend(left)
        ordered.extend(right)
    return ordered


def _extract_docx_paragraphs(docx_path: Path) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    paras: List[Dict[str, Any]] = []
    with zipfile.ZipFile(docx_path) as zf:
        if "word/document.xml" not in zf.namelist():
            return [], {"backend": "docx_xml", "anomalies": [{"type": "empty_docx"}]}
        root = ET.fromstring(zf.read("word/document.xml"))
    for idx, p_el in enumerate(root.iter(), 1):
        if p_el.tag.rsplit("}", 1)[-1] == "p":
            txt = "".join(t.text or "" for t in p_el.iter() if t.tag.rsplit("}", 1)[-1] == "t").strip()
            if txt:
                paras.append({"page": None, "text": txt, "source_ref": f"docx_{idx}"})
    return paras, {"backend": "docx_xml", "anomalies": []}


def _extract_text_paragraphs(path: Path) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if path.suffix.lower() == ".docx":
        return _extract_docx_paragraphs(path)
    raw = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".json":
        obj = json.loads(raw)
        paras: List[Dict[str, Any]] = []
        if isinstance(obj, dict) and not (obj.get("paragraphs") or obj.get("sections")):
            for tk in ("source_text", "text", "manuscript", "paper", "document", "body", "abstract", "prompt"):
                v = obj.get(tk)
                if isinstance(v, str) and v.strip():
                    for c in re.split(r"\r?\n\s*\r?\n", v.strip()):
                        if c.strip():
                            paras.append({"page": None, "section": tk, "text": re.sub(r"\s*\r?\n\s*", " ", c).strip(), "source_ref": f"case_{tk}"})
            if paras:
                return paras, {"backend": "json_input", "anomalies": []}
        items = obj if isinstance(obj, list) else obj.get("paragraphs") or obj.get("sections") or []
        for idx, it in enumerate(items, 1):
            if isinstance(it, str) and it.strip():
                paras.append({"page": None, "text": it.strip(), "source_ref": f"item_{idx}"})
            elif isinstance(it, dict) and str(it.get("text", "")).strip():
                paras.append({
                    "page": it.get("page"),
                    "section": it.get("section"),
                    "text": str(it["text"]).strip(),
                    "source_ref": it.get("para_id") or it.get("block_id") or f"item_{idx}",
                })
        return paras, {"backend": "json_input", "anomalies": []}

    chunks = re.split(r"\r?\n\s*\r?\n", raw.strip())
    paras = [{"page": None, "text": re.sub(r"\s*\r?\n\s*", " ", c).strip()} for c in chunks if c.strip()]
    return paras, {"backend": "plain_text", "anomalies": []}


def extract_candidate_terms(paragraphs: List[Dict[str, Any]], max_terms: int = 80) -> List[Dict[str, Any]]:
    """Extract high-signal scientific terminology candidates (abbreviations + recurring noun phrases)."""
    abbr_map: Dict[str, Dict[str, Any]] = {}
    phrase_counts: Counter[str] = Counter()
    phrase_first: Dict[str, str] = {}

    for p in paragraphs:
        pid = p["para_id"]
        txt = p["text"]
        for m in ABBREV_PAIR_RE.finditer(txt):
            full_term = re.sub(r"\s+", " ", m.group(1)).strip()
            abbr = m.group(2).strip()
            # Filter out noise words at start
            full_term = re.sub(r"^(?:the|a|an|our|this|such|both|these)\s+", "", full_term, flags=re.I)
            key = f"{full_term} ({abbr})"
            if key not in abbr_map:
                abbr_map[key] = {"term": full_term, "abbreviation": abbr, "first_seen": pid, "occurrences": 0, "kind": "defined_abbreviation"}
            abbr_map[key]["occurrences"] += 1

        for acr in ACRONYM_RE.findall(txt):
            if len(acr) >= 2 and acr not in ("PDF", "II", "III", "IV", "VI", "USA", "URL"):
                phrase_counts[acr] += 1
                phrase_first.setdefault(acr, pid)

        # Bigram/trigram technical phrases (lowercase or Title Case hyphenated/multi-word)
        for m in re.finditer(r"\b([A-Za-z]+-[A-Za-z]+(?:-[A-Za-z]+)?)\b", txt):
            ph = m.group(1).lower()
            if len(ph) >= 6:
                phrase_counts[ph] += 1
                phrase_first.setdefault(ph, pid)

    # Count actual occurrences of defined abbreviations across full text
    all_texts = [p["text"] for p in paragraphs]
    out: List[Dict[str, Any]] = []
    seen_terms = set()
    for info in abbr_map.values():
        abr_pat = re.compile(r"\b" + re.escape(info["abbreviation"]) + r"\b")
        cnt = sum(len(abr_pat.findall(t)) for t in all_texts)
        info["occurrences"] = max(info["occurrences"], cnt)
        out.append(info)
        seen_terms.add(info["abbreviation"].lower())
        seen_terms.add(info["term"].lower())

    for term, cnt in phrase_counts.most_common(max_terms):
        if term.lower() in seen_terms or cnt < 2:
            continue
        out.append({"term": term, "abbreviation": None, "first_seen": phrase_first[term], "occurrences": cnt, "kind": "recurring_term"})
        if len(out) >= max_terms:
            break
    return out


def _resolve_input_source(input_path: Path) -> Optional[Path]:
    if input_path.is_file():
        return input_path
    if input_path.is_dir():
        for ext in (".pdf", ".docx", ".md", ".txt", ".tex", ".json"):
            cands = sorted(p for p in input_path.rglob(f"*{ext}") if p.is_file() and p.name not in ("case.json", "task.md", "resources.yaml"))
            if cands:
                return cands[0]
        if (input_path / "case.json").is_file():
            ps, _ = _extract_text_paragraphs(input_path / "case.json")
            if ps:
                return input_path / "case.json"
        if (input_path / "task.md").is_file():
            return input_path / "task.md"
    return None


def segment_document(
    input_path: Path,
    max_words_per_chunk: int = 800,
) -> Dict[str, Any]:
    resolved = _resolve_input_source(input_path)
    if resolved is None:
        return {"status": "missing_file", "error": f"File not found: {input_path}"}
    input_path = resolved

    if input_path.suffix.lower() == ".pdf":
        try:
            raw_paras, meta = _extract_pdf_paragraphs(input_path)
        except PermissionError as exc:
            return {"status": "encrypted", "error": str(exc)}
        except Exception as exc:
            return {"status": "parse_failed", "error": str(exc)}
    else:
        raw_paras, meta = _extract_text_paragraphs(input_path)

    current_section = "Front Matter"
    paragraphs: List[Dict[str, Any]] = []
    for idx, rp in enumerate(raw_paras, 1):
        txt = rp["text"].strip()
        if not txt:
            continue
        if SECTION_RE.match(txt) and len(txt.split()) <= 16:
            current_section = txt.lstrip("# ").strip()
        pid = f"P{idx:03d}"
        paragraphs.append(
            {
                "para_id": pid,
                "page": rp.get("page"),
                "bbox": rp.get("bbox"),
                "section": rp.get("section") or current_section,
                "word_count": len(txt.split()),
                "text": txt,
            }
        )

    # Build contiguous translation chunks respecting section/word budgets
    chunks: List[Dict[str, Any]] = []
    cur_pids: List[str] = []
    cur_words = 0
    for p in paragraphs:
        if cur_pids and cur_words + p["word_count"] > max_words_per_chunk:
            chunks.append({"chunk_id": f"C{len(chunks)+1:02d}", "para_ids": cur_pids, "word_count": cur_words})
            cur_pids = []
            cur_words = 0
        cur_pids.append(p["para_id"])
        cur_words += p["word_count"]
    if cur_pids:
        chunks.append({"chunk_id": f"C{len(chunks)+1:02d}", "para_ids": cur_pids, "word_count": cur_words})

    terms = extract_candidate_terms(paragraphs)
    return {
        "status": "ok" if not meta.get("anomalies") else "ok_with_anomalies",
        "source_file": str(input_path),
        "backend": meta.get("backend"),
        "anomalies": meta.get("anomalies", []),
        "total_paragraphs": len(paragraphs),
        "total_words": sum(p["word_count"] for p in paragraphs),
        "chunks": chunks,
        "candidate_terms": terms,
        "paragraphs": paragraphs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Segment literature file into numbered paragraphs, chunks, and candidate terms.")
    parser.add_argument("input_file", type=Path, help="Input PDF, Markdown, TXT, or JSON path")
    parser.add_argument("--out", type=Path, required=True, help="Output segmented JSON path")
    parser.add_argument("--max-words-per-chunk", type=int, default=800)
    args = parser.parse_args()

    res = segment_document(args.input_file, max_words_per_chunk=args.max_words_per_chunk)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    safe_print_json({"status": res.get("status"), "total_paragraphs": res.get("total_paragraphs", 0), "chunks": len(res.get("chunks", [])), "candidate_terms": len(res.get("candidate_terms", []))})


if __name__ == "__main__":
    main()
