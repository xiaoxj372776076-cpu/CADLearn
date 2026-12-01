"""Extract published links and drawing-page candidates from downloaded PDFs."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from pypdf import PdfReader


def inspect_pdf(record: dict, root: Path) -> dict:
    path = root / record["relative_path"]
    reader = PdfReader(path)
    links = []
    drawing_pages = []
    for index, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        if any(term in text for term in ("外形尺寸", "安装尺寸", "Dimensions", "dimensional", "尺寸图")):
            drawing_pages.append(index)
        for annotation in page.get("/Annots", []):
            annotation = annotation.get_object()
            action = annotation.get("/A")
            if action:
                action = action.get_object()
                uri = action.get("/URI")
                if uri:
                    links.append({"page": index, "url": str(uri), "kind": "published_pdf_hyperlink"})
        for url in re.findall(r"https?://[^\s<>\"\)]+", text):
            links.append({"page": index, "url": url.rstrip(".,;"), "kind": "visible_pdf_text"})
    distinct = []
    seen = set()
    for link in links:
        key = (link["page"], link["url"])
        if key not in seen:
            seen.add(key)
            distinct.append(link)
    return {
        "title": record.get("title"),
        "source_url": record["download_url"],
        "sha256": record["sha256"],
        "path": str(path.resolve()),
        "pages": len(reader.pages),
        "drawing_page_candidates": drawing_pages,
        "published_links": distinct,
        "training_permission": record.get("training_permission", "unverified"),
        "note": "PDF hyperlinks are leads, not evidence of downloadable or licensed CAD models",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    records = []
    for name in ("manifest.jsonl", "extracted_manifest.jsonl"):
        manifest = args.root / name
        if manifest.exists():
            records.extend(json.loads(line) for line in manifest.read_text(encoding="utf-8").splitlines() if line.strip())
    records = {r["sha256"]: r for r in records if r.get("status") in {"downloaded", "extracted"} and r.get("format") == "pdf"}
    results = []
    for record in records.values():
        try:
            results.append(inspect_pdf(record, args.root))
        except Exception as error:
            results.append({"sha256": record["sha256"], "error": f"{type(error).__name__}: {error}"})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
