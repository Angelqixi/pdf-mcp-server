"""MCP server for PDF reading and retrieval from Obsidian vault."""

import os
import json
from pathlib import Path
from typing import Optional

import fitz  # PyMuPDF
from fastmcp import FastMCP, Context

VAULT_PATH = os.environ.get("PDF_MCP_VAULT_PATH", r"D:\claude code\Angel")

mcp = FastMCP(
    "pdf-reader",
    instructions=(
        "PDF reading tools for an Obsidian vault. "
        "Always call get_pdf_toc first to understand structure before reading content. "
        "Use read_pdf_chapter for section-based reading, read_pdf_pages for precise ranges. "
        "Search results include page numbers — use those with read_pdf_pages for full context."
    ),
)


def _resolve_path(path: str) -> Path:
    """Resolve a path relative to the vault if not absolute."""
    p = Path(path)
    if p.is_absolute():
        return p
    return Path(VAULT_PATH) / p


def _find_pdfs(directory: Path, recursive: bool) -> list[Path]:
    """Find all PDF files in a directory."""
    pattern = "**/*.pdf" if recursive else "*.pdf"
    return sorted(directory.glob(pattern))


# ── Tools ─────────────────────────────────────────────────────────────


@mcp.tool(annotations={"readOnlyHint": True})
def list_pdfs(
    directory: str = "",
    recursive: bool = True,
) -> str:
    """List all PDF files in a directory within the Obsidian vault.

    Returns relative paths from the vault root. Use recursive=True (default)
    to search subdirectories, or recursive=False for top-level only.
    """
    base = _resolve_path(directory) if directory else Path(VAULT_PATH)
    if not base.is_dir():
        return f"Error: Directory not found: {base}"

    pdfs = _find_pdfs(base, recursive)
    if not pdfs:
        return f"No PDF files found in {base}"

    vault = Path(VAULT_PATH)
    results = []
    for pdf in pdfs:
        try:
            rel = pdf.relative_to(vault)
        except ValueError:
            rel = pdf
        size_mb = pdf.stat().st_size / (1024 * 1024)
        results.append(f"{rel}  ({size_mb:.1f} MB)")

    return "\n".join(results)


@mcp.tool(annotations={"readOnlyHint": True})
def get_pdf_info(path: str) -> str:
    """Get metadata and basic info about a PDF file.

    Returns page count, title, author, subject, keywords, and file size.
    Use this before reading to understand the document structure.
    """
    pdf_path = _resolve_path(path)
    if not pdf_path.is_file():
        return f"Error: File not found: {pdf_path}"

    doc = fitz.open(str(pdf_path))
    meta = doc.metadata or {}
    size_mb = pdf_path.stat().st_size / (1024 * 1024)

    info = {
        "file": str(pdf_path.name),
        "pages": doc.page_count,
        "size_mb": round(size_mb, 2),
        "title": meta.get("title", ""),
        "author": meta.get("author", ""),
        "subject": meta.get("subject", ""),
        "keywords": meta.get("keywords", ""),
        "creator": meta.get("creator", ""),
        "producer": meta.get("producer", ""),
    }
    doc.close()
    return json.dumps(info, indent=2, ensure_ascii=False)


@mcp.tool(annotations={"readOnlyHint": True})
def get_pdf_toc(path: str) -> str:
    """Extract the table of contents (bookmarks/outline) from a PDF.

    Returns a hierarchical list of sections with page numbers.
    Essential for understanding document structure before reading content.
    Returns an empty list if the PDF has no TOC.
    """
    pdf_path = _resolve_path(path)
    if not pdf_path.is_file():
        return f"Error: File not found: {pdf_path}"

    doc = fitz.open(str(pdf_path))
    toc = doc.get_toc()
    doc.close()

    if not toc:
        return json.dumps({"toc": [], "message": "No table of contents found in this PDF."})

    result = []
    for level, title, page in toc:
        indent = "  " * (level - 1)
        result.append(f"{indent}[p.{page}] {title}")

    return "\n".join(result)


@mcp.tool(annotations={"readOnlyHint": True})
def read_pdf_pages(
    path: str,
    start_page: int,
    end_page: Optional[int] = None,
) -> str:
    """Read text content from specific pages of a PDF.

    Pages are 1-indexed. If end_page is omitted, reads only start_page.
    Returns extracted text with page markers. For large ranges (>20 pages),
    consider using search_pdf first to locate relevant pages.
    """
    pdf_path = _resolve_path(path)
    if not pdf_path.is_file():
        return f"Error: File not found: {pdf_path}"

    doc = fitz.open(str(pdf_path))
    total = doc.page_count

    if start_page < 1 or start_page > total:
        doc.close()
        return f"Error: start_page must be between 1 and {total}"

    if end_page is None:
        end_page = start_page
    end_page = min(end_page, total)

    if end_page - start_page > 20:
        doc.close()
        return (
            f"Error: Requested {end_page - start_page + 1} pages. "
            f"Limit is 20 pages per call. Use search_pdf to find relevant pages first, "
            f"then read smaller ranges."
        )

    parts = []
    for pg in range(start_page - 1, end_page):
        page = doc[pg]
        text = page.get_text()
        if text.strip():
            parts.append(f"── Page {pg + 1} ──\n{text.strip()}")

    doc.close()

    if not parts:
        return f"No extractable text on pages {start_page}-{end_page}."

    return "\n\n".join(parts)


@mcp.tool(annotations={"readOnlyHint": True})
def search_pdf(
    path: str,
    query: str,
    max_results: int = 20,
) -> str:
    """Search for a keyword or phrase within a PDF.

    Returns matching pages with surrounding context (snippet).
    Results include page numbers — use read_pdf_pages for full page content.
    Case-insensitive. Supports plain text only (no regex).
    """
    pdf_path = _resolve_path(path)
    if not pdf_path.is_file():
        return f"Error: File not found: {pdf_path}"

    doc = fitz.open(str(pdf_path))
    results = []

    for pg in range(doc.page_count):
        page = doc[pg]
        instances = page.search_for(query)
        if instances:
            text = page.get_text()
            # Find context around each match
            lower_text = text.lower()
            lower_query = query.lower()
            idx = 0
            for inst in instances[:3]:  # max 3 snippets per page
                pos = lower_text.find(lower_query, idx)
                if pos == -1:
                    break
                start = max(0, pos - 80)
                end = min(len(text), pos + len(query) + 80)
                snippet = text[start:end].replace("\n", " ").strip()
                if start > 0:
                    snippet = "..." + snippet
                if end < len(text):
                    snippet = snippet + "..."
                results.append(f"[p.{pg + 1}] {snippet}")
                idx = pos + len(query)

        if len(results) >= max_results:
            break

    doc.close()

    if not results:
        return f"No matches found for '{query}'."

    header = f"Found {len(results)} match(es) for '{query}':\n"
    return header + "\n".join(results[:max_results])


@mcp.tool(annotations={"readOnlyHint": True})
def read_pdf_chapter(
    path: str,
    chapter: str,
) -> str:
    """Read a chapter/section by name from the PDF's table of contents.

    Uses the TOC to locate the chapter, then reads from its start page
    to the start of the next chapter (or end of document).
    The chapter name must match (or be a substring of) a TOC entry.
    """
    pdf_path = _resolve_path(path)
    if not pdf_path.is_file():
        return f"Error: File not found: {pdf_path}"

    doc = fitz.open(str(pdf_path))
    toc = doc.get_toc()

    if not toc:
        doc.close()
        return "Error: This PDF has no table of contents. Use read_pdf_pages instead."

    # Find matching chapter
    match_idx = None
    for i, (level, title, page) in enumerate(toc):
        if chapter.lower() in title.lower():
            match_idx = i
            break

    if match_idx is None:
        available = [title for _, title, _ in toc[:30]]
        doc.close()
        return (
            f"Error: Chapter '{chapter}' not found in TOC.\n"
            f"Available chapters:\n" + "\n".join(f"  - {t}" for t in available)
        )

    start_page = toc[match_idx][2]

    # Find end: next entry at same or higher level
    end_page = doc.page_count
    match_level = toc[match_idx][0]
    for i in range(match_idx + 1, len(toc)):
        if toc[i][0] <= match_level:
            end_page = toc[i][2] - 1
            break

    # Cap at 50 pages for safety
    if end_page - start_page > 50:
        end_page = start_page + 50

    doc.close()

    # Reuse read_pdf_pages logic
    return read_pdf_pages(path, start_page, end_page)


# ── Entry point ───────────────────────────────────────────────────────


def main():
    mcp.run()


if __name__ == "__main__":
    main()
