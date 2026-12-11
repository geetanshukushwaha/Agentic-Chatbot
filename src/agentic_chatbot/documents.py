"""Document extraction, indexing, and conversation-scoped retrieval."""

import hashlib
import re
import zipfile
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import openpyxl
import xlrd
from docx import Document as WordDocument
from docx.opc.exceptions import PackageNotFoundError
from pypdf import PdfReader
from pypdf.errors import EmptyFileError, FileNotDecryptedError, PdfReadError
from openpyxl.utils.exceptions import InvalidFileException
from sqlalchemy import text
from xlrd.biffh import XLRDError

from .database import (
    DocumentChunk,
    DocumentFile,
    SessionLocal,
    engine,
    utc_now,
)

MAX_FILE_SIZE = 10 * 1024 * 1024
MAX_ARCHIVE_SIZE = 80 * 1024 * 1024
MAX_ARCHIVE_FILES = 2_000
MAX_EXCEL_ROWS = 50_000
CHUNK_SIZE = 1_200
CHUNK_OVERLAP = 180
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".xls", ".txt"}


class DocumentProcessingError(ValueError):
    """Raised when an uploaded document cannot be safely indexed."""


def _check_archive_limits(content: bytes) -> None:
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > MAX_ARCHIVE_FILES:
                raise DocumentProcessingError("Document contains too many internal files.")
            if sum(member.file_size for member in members) > MAX_ARCHIVE_SIZE:
                raise DocumentProcessingError("Document expands beyond the supported size.")
            if any(
                member.file_size > 30 * 1024 * 1024
                or (
                    member.file_size > 0
                    and member.compress_size == 0
                )
                or (
                    member.compress_size > 0
                    and member.file_size / member.compress_size > 200
                )
                for member in members
            ):
                raise DocumentProcessingError("Document has an unsafe compression ratio.")
    except zipfile.BadZipFile as exc:
        raise DocumentProcessingError("This document is corrupted or invalid.") from exc


def _extract_pdf(content: bytes) -> list[str]:
    reader = PdfReader(BytesIO(content))
    sections = [
        f"Page {index}: {page.extract_text() or ''}"
        for index, page in enumerate(reader.pages, start=1)
    ]
    return sections


def _extract_docx(content: bytes) -> list[str]:
    _check_archive_limits(content)
    document = WordDocument(BytesIO(content))
    sections = [
        paragraph.text.strip()
        for paragraph in document.paragraphs
        if paragraph.text.strip()
    ]
    for table_index, table in enumerate(document.tables, start=1):
        rows = [
            " | ".join(cell.text.strip() for cell in row.cells)
            for row in table.rows
        ]
        sections.append(f"Table {table_index}:\n" + "\n".join(rows))
    return sections


def _extract_xlsx(content: bytes) -> list[str]:
    _check_archive_limits(content)
    workbook = openpyxl.load_workbook(
        BytesIO(content),
        read_only=True,
        data_only=True,
    )
    sections: list[str] = []
    row_count = 0
    try:
        for sheet in workbook.worksheets:
            lines: list[str] = []
            for row_number, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                row_count += 1
                if row_count > MAX_EXCEL_ROWS:
                    raise DocumentProcessingError(
                        "Excel document exceeds the 50,000-row processing limit."
                    )
                values = [str(value).strip() for value in row if value is not None]
                if values:
                    lines.append(f"Row {row_number}: " + " | ".join(values))
            if lines:
                sections.append(f"Sheet: {sheet.title}\n" + "\n".join(lines))
    finally:
        workbook.close()
    return sections


def _extract_xls(content: bytes) -> list[str]:
    try:
        workbook = xlrd.open_workbook(file_contents=content, on_demand=True)
    except XLRDError as exc:
        raise DocumentProcessingError("This Excel document is corrupted or invalid.") from exc

    sections: list[str] = []
    row_count = 0
    for sheet in workbook.sheets():
        lines: list[str] = []
        for row_number in range(sheet.nrows):
            row_count += 1
            if row_count > MAX_EXCEL_ROWS:
                raise DocumentProcessingError(
                    "Excel document exceeds the 50,000-row processing limit."
                )
            values = [
                str(value).strip()
                for value in sheet.row_values(row_number)
                if value not in ("", None)
            ]
            if values:
                lines.append(f"Row {row_number + 1}: " + " | ".join(values))
        if lines:
            sections.append(f"Sheet: {sheet.name}\n" + "\n".join(lines))
        workbook.unload_sheet(sheet.name)
    return sections


def extract_document_text(filename: str, content: bytes) -> list[str]:
    """Extract searchable text from a supported document format."""
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise DocumentProcessingError(
            "Unsupported file type. Upload PDF, DOCX, XLSX, XLS, or TXT files."
        )
    if not content:
        raise DocumentProcessingError("The uploaded file is empty.")
    if len(content) > MAX_FILE_SIZE:
        raise DocumentProcessingError("Each document must be 10 MB or smaller.")

    try:
        if extension == ".pdf":
            sections = _extract_pdf(content)
        elif extension == ".docx":
            sections = _extract_docx(content)
        elif extension == ".xlsx":
            sections = _extract_xlsx(content)
        elif extension == ".xls":
            sections = _extract_xls(content)
        else:
            sections = [content.decode("utf-8-sig")]
    except UnicodeDecodeError as exc:
        raise DocumentProcessingError("Text files must use UTF-8 encoding.") from exc
    except (
        EmptyFileError,
        FileNotDecryptedError,
        InvalidFileException,
        PackageNotFoundError,
        PdfReadError,
        zipfile.BadZipFile,
    ) as exc:
        raise DocumentProcessingError(
            "This document is corrupted, encrypted, or invalid."
        ) from exc

    if not any(section.strip() for section in sections):
        raise DocumentProcessingError(
            "No searchable text was found in the document. Scanned PDFs need OCR first."
        )
    return sections


def chunk_sections(sections: list[str]) -> list[str]:
    """Split extracted sections into overlapping chunks for retrieval."""
    chunks: list[str] = []
    for section in sections:
        clean_section = section.strip()
        if not clean_section:
            continue
        if len(clean_section) <= CHUNK_SIZE:
            chunks.append(clean_section)
            continue
        stride = CHUNK_SIZE - CHUNK_OVERLAP
        chunks.extend(
            clean_section[start : start + CHUNK_SIZE]
            for start in range(0, len(clean_section), stride)
        )
    return chunks


def index_document(
    conversation_id: str,
    filename: str,
    sections: list[str],
) -> DocumentFile:
    """Save file metadata and searchable chunks; duplicate uploads are idempotent."""
    chunks = chunk_sections(sections)
    if not chunks:
        raise DocumentProcessingError("No searchable text was found in the document.")
    content_hash = hashlib.sha256("\n".join(sections).encode("utf-8")).hexdigest()

    with SessionLocal() as db:
        existing = (
            db.query(DocumentFile)
            .filter(
                DocumentFile.conversation_id == conversation_id,
                DocumentFile.content_hash == content_hash,
            )
            .first()
        )
        if existing:
            return existing

        document = DocumentFile(
            id=str(uuid4()),
            conversation_id=conversation_id,
            filename=Path(filename).name[:255],
            content_hash=content_hash,
            chunk_count=len(chunks),
            uploaded_at=utc_now(),
        )
        db.add(document)
        db.flush()
        db.add_all(
            DocumentChunk(
                document_id=document.id,
                conversation_id=conversation_id,
                content=chunk,
            )
            for chunk in chunks
        )
        db.commit()
        db.refresh(document)
        return document


def list_documents(conversation_id: str) -> list[DocumentFile]:
    with SessionLocal() as db:
        return list(
            db.query(DocumentFile)
            .filter(DocumentFile.conversation_id == conversation_id)
            .order_by(DocumentFile.uploaded_at, DocumentFile.filename)
        )


def delete_document(conversation_id: str, document_id: str) -> bool:
    with SessionLocal() as db:
        document = (
            db.query(DocumentFile)
            .filter(
                DocumentFile.id == document_id,
                DocumentFile.conversation_id == conversation_id,
            )
            .first()
        )
        if document is None:
            return False
        db.query(DocumentChunk).filter(
            DocumentChunk.document_id == document_id
        ).delete(synchronize_session=False)
        db.delete(document)
        db.commit()
    return True


def retrieve_document_chunks(
    conversation_id: str,
    query: str,
    limit: int = 5,
) -> list[tuple[str, str]]:
    """Return top matching snippets and filenames from this conversation only."""
    terms = list(dict.fromkeys(re.findall(r"[\w'-]+", query, flags=re.UNICODE)))[:12]
    if not terms:
        return []
    match_query = " OR ".join(f'"{term}"' for term in terms)

    with engine.connect() as connection:
        results = connection.execute(
            text(
                "SELECT document_files.filename, "
                "snippet(document_chunks_fts, 0, '', '', ' … ', 32) AS excerpt "
                "FROM document_chunks_fts "
                "JOIN document_chunks ON document_chunks.id = document_chunks_fts.rowid "
                "JOIN document_files ON document_files.id = document_chunks.document_id "
                "WHERE document_chunks_fts MATCH :match_query "
                "AND document_chunks.conversation_id = :conversation_id "
                "ORDER BY bm25(document_chunks_fts) LIMIT :limit"
            ),
            {
                "match_query": match_query,
                "conversation_id": conversation_id,
                "limit": limit,
            },
        ).all()
    return [(row.filename, row.excerpt) for row in results]
