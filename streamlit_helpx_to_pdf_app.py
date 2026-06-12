#!/usr/bin/env python3
"""
Streamlit UI for converting Adobe Helpx pages to PDF.

Uses helpx_to_pdf.py (article extraction, images, Helpx styling).

Run:
    python -m streamlit run streamlit_helpx_to_pdf_app.py
"""

from __future__ import annotations

import io
import time
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

import requests
import streamlit as st

from helpx_to_pdf import (
    URL_COLUMN_NAMES,
    convert_helpx_url_to_pdf,
    read_urls_from_csv,
    url_to_pdf_stem,
)

EXAMPLE_URL = (
    "https://helpx.adobe.com/adobe-connect/using/meeting-room-templates.html"
)


def _zip_output_dir(root: Path) -> bytes:
    """Zip all PDFs and *_images folders under root."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                zf.write(path, arcname=path.relative_to(root).as_posix())
    return buf.getvalue()


def _package_single_result(pdf_path: Path) -> tuple[bytes, str, str]:
    """
    Return download bytes, download filename, and mime type.

    When an images folder exists next to the PDF, returns a ZIP.
    """
    stem = pdf_path.stem
    images_dir = pdf_path.parent / f"{stem}_images"
    if images_dir.is_dir() and any(images_dir.iterdir()):
        return (
            _zip_output_dir(pdf_path.parent),
            f"{stem}.zip",
            "application/zip",
        )
    return (
        pdf_path.read_bytes(),
        pdf_path.name,
        "application/pdf",
    )


def convert_helpx_url_to_download(
    url: str,
    session: requests.Session,
    *,
    no_images: bool = False,
) -> tuple[bytes, str, str]:
    """Convert one Helpx URL; return (bytes, download_name, mime_type)."""
    with TemporaryDirectory() as td:
        root = Path(td)
        pdf_path = root / f"{url_to_pdf_stem(url)}.pdf"
        convert_helpx_url_to_pdf(url, pdf_path, session, no_images=no_images)
        return _package_single_result(pdf_path)


def convert_helpx_csv_to_zip(
    csv_bytes: bytes,
    session: requests.Session,
    *,
    url_column: str | None = None,
    no_images: bool = False,
    delay: float = 0.5,
    progress_cb=None,
) -> tuple[bytes, list[tuple[str, str]], list[tuple[str, str]]]:
    """
    Convert URLs from a CSV upload.

    Returns (zip_bytes, successes, failures) where successes/failures are
    lists of (url, message) tuples.
    """
    with TemporaryDirectory() as td:
        root = Path(td)
        csv_path = root / "urls.csv"
        csv_path.write_bytes(csv_bytes)
        urls = read_urls_from_csv(csv_path, url_column)
        if not urls:
            raise ValueError(
                "No URLs found in CSV. Use a column named "
                + ", ".join(URL_COLUMN_NAMES)
                + ", or put URLs in the first column."
            )

        out_dir = root / "output"
        out_dir.mkdir()
        ok: list[tuple[str, str]] = []
        failed: list[tuple[str, str]] = []

        for i, url in enumerate(urls):
            if progress_cb:
                progress_cb(i, len(urls), url)
            pdf_path = out_dir / f"{url_to_pdf_stem(url)}.pdf"
            try:
                convert_helpx_url_to_pdf(
                    url, pdf_path, session, no_images=no_images
                )
                ok.append((url, pdf_path.name))
            except Exception as e:
                failed.append((url, str(e)))

            if i < len(urls) - 1 and delay > 0:
                time.sleep(delay)

        if not ok:
            raise RuntimeError("All conversions failed.")

        return _zip_output_dir(out_dir), ok, failed


def main() -> None:
    st.set_page_config(page_title="Helpx to PDF", layout="centered")
    st.title("Helpx to PDF")
    st.caption(
        "Convert Adobe Helpx documentation pages to PDF with images, "
        "numbered steps, and Helpx-style formatting."
    )

    mode = st.radio(
        "Mode",
        ("Single URL", "Batch CSV"),
        horizontal=True,
    )

    no_images = st.checkbox(
        "Skip images",
        value=False,
        help="Do not download embedded images (smaller output, no figures in PDF).",
    )

    if mode == "Single URL":
        st.subheader("Single Helpx page")
        url = st.text_input(
            "Helpx URL",
            value=EXAMPLE_URL,
            placeholder="https://helpx.adobe.com/...",
        )
        if st.button("Convert to PDF", type="primary", key="single_convert"):
            url = url.strip()
            if not url:
                st.error("Enter a Helpx URL.")
                return
            if "helpx.adobe.com" not in url and "helpx" not in url.lower():
                st.warning("This does not look like a Helpx URL.")

            with st.spinner("Fetching page and building PDF…"):
                try:
                    session = requests.Session()
                    data, filename, mime = convert_helpx_url_to_download(
                        url,
                        session,
                        no_images=no_images,
                    )
                except Exception as e:
                    st.error(f"Conversion failed: {e}")
                    return

            st.success("Conversion complete.")
            st.download_button(
                "Download" if filename.endswith(".pdf") else "Download ZIP (PDF + images)",
                data=data,
                file_name=filename,
                mime=mime,
            )

    else:
        st.subheader("Batch from CSV")
        st.info(
            "Upload a CSV with one URL per row. Column headers such as "
            "`url`, `helpx_url`, or `loc` are detected automatically."
        )
        csv_file = st.file_uploader("CSV file", type=["csv"], key="helpx_csv")
        url_column = st.text_input(
            "URL column name (optional)",
            value="",
            placeholder="Leave blank to auto-detect",
        )
        delay = st.slider(
            "Delay between requests (seconds)",
            min_value=0.0,
            max_value=5.0,
            value=0.5,
            step=0.1,
        )

        if csv_file and st.button("Convert batch", type="primary", key="batch_convert"):
            progress = st.progress(0, text="Starting…")
            status = st.empty()

            def _progress(i: int, total: int, url: str) -> None:
                pct = (i + 1) / total
                progress.progress(pct, text=f"Converting {i + 1}/{total}…")
                status.caption(url)

            try:
                session = requests.Session()
                zip_bytes, ok, failed = convert_helpx_csv_to_zip(
                    csv_file.getvalue(),
                    session,
                    url_column=url_column.strip() or None,
                    no_images=no_images,
                    delay=delay,
                    progress_cb=_progress,
                )
            except Exception as e:
                st.error(f"Batch conversion failed: {e}")
                return

            progress.progress(1.0, text="Done")
            status.empty()

            st.success(f"Converted {len(ok)} of {len(ok) + len(failed)} page(s).")
            if failed:
                st.warning(f"{len(failed)} URL(s) failed:")
                for u, err in failed:
                    st.markdown(f"- `{u}` — {err}")

            with st.expander("Successful conversions", expanded=False):
                for u, name in ok:
                    st.markdown(f"- `{name}` ← {u}")

            st.download_button(
                "Download ZIP (PDFs + images)",
                data=zip_bytes,
                file_name="helpx_pdfs.zip",
                mime="application/zip",
            )


if __name__ == "__main__":
    main()
