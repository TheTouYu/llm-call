from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Iterable

import fitz
from PIL import Image


class PdfPageSpecError(Exception):
    """Raised when use_pdf_pages contains invalid page spec."""


@dataclass(frozen=True)
class PdfRenderResult:
    total_pages: int
    page_indices: list[int]
    images: list[bytes]


@dataclass(frozen=True)
class MergeImageResult:
    image: bytes
    width: int
    height: int
    downsampled: bool


@dataclass(frozen=True)
class RoutePlanItem:
    config_name: str
    page_indices: list[int]


def resolve_page_indices(use_pdf_pages: list[int | str] | None, total_pages: int) -> list[int]:
    if total_pages <= 0:
        raise PdfPageSpecError("PDF has no pages")

    specs: list[int | str]
    if not use_pdf_pages:
        specs = list(range(total_pages))
    else:
        specs = use_pdf_pages

    resolved: list[int] = []
    seen: set[int] = set()
    for spec in specs:
        parsed_indices = _expand_page_spec(spec, total_pages=total_pages)
        for page_index in parsed_indices:
            if page_index not in seen:
                seen.add(page_index)
                resolved.append(page_index)
    return resolved


def render_pdf_pages(
    pdf_path: Path,
    use_pdf_pages: list[int | str] | None,
    dpi: int = 150,
) -> PdfRenderResult:
    if dpi <= 0:
        raise PdfPageSpecError("dpi must be positive")

    with fitz.open(pdf_path) as doc:
        total_pages = doc.page_count
        page_indices = resolve_page_indices(use_pdf_pages=use_pdf_pages, total_pages=total_pages)
        scale = dpi / 72.0
        matrix = fitz.Matrix(scale, scale)
        images = []
        for page_index in page_indices:
            page = doc.load_page(page_index)
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            images.append(pix.tobytes("png"))
    return PdfRenderResult(total_pages=total_pages, page_indices=page_indices, images=images)


def merge_page_images(
    images: list[bytes],
    max_pixels: int = 20_000_000,
    jpeg_quality: int = 90,
) -> MergeImageResult:
    if not images:
        raise PdfPageSpecError("No page images to merge")
    if max_pixels <= 0:
        raise PdfPageSpecError("max_pixels must be positive")

    pil_images = [Image.open(BytesIO(data)).convert("RGB") for data in images]
    try:
        merged_width = max(image.width for image in pil_images)
        merged_height = sum(image.height for image in pil_images)
        canvas = Image.new("RGB", (merged_width, merged_height), "white")

        offset_y = 0
        for image in pil_images:
            canvas.paste(image, (0, offset_y))
            offset_y += image.height

        downsampled = False
        if merged_width * merged_height > max_pixels:
            ratio = (max_pixels / float(merged_width * merged_height)) ** 0.5
            new_size = (
                max(1, int(merged_width * ratio)),
                max(1, int(merged_height * ratio)),
            )
            canvas = canvas.resize(new_size, Image.Resampling.LANCZOS)
            downsampled = True

        output = BytesIO()
        canvas.save(output, format="JPEG", quality=jpeg_quality, optimize=True)
        image_data = output.getvalue()
        return MergeImageResult(
            image=image_data,
            width=canvas.width,
            height=canvas.height,
            downsampled=downsampled,
        )
    finally:
        for image in pil_images:
            image.close()


def build_route_plan(
    total_pages: int,
    use_pdf_pages: list[int | str] | None,
    route_rules: list[dict[str, object]] | None,
    default_config_name: str | None,
) -> list[RoutePlanItem]:
    selected_pages = resolve_page_indices(use_pdf_pages=use_pdf_pages, total_pages=total_pages)
    if not route_rules:
        if not default_config_name:
            raise PdfPageSpecError("default_config_name is required when route_rules is empty")
        return [RoutePlanItem(config_name=default_config_name, page_indices=selected_pages)]

    plan: list[RoutePlanItem] = []
    covered: set[int] = set()
    for rule in route_rules:
        config_name = str(rule.get("config", "")).strip()
        raw_pages = rule.get("pages")
        if not config_name:
            raise PdfPageSpecError("route rule config is required")
        if not isinstance(raw_pages, list):
            raise PdfPageSpecError("route rule pages must be a list")
        parsed_rule_pages = resolve_page_indices(use_pdf_pages=raw_pages, total_pages=total_pages)
        rule_selected_pages = [page for page in selected_pages if page in parsed_rule_pages]
        if not rule_selected_pages:
            continue
        plan.append(RoutePlanItem(config_name=config_name, page_indices=rule_selected_pages))
        covered.update(rule_selected_pages)

    unassigned_pages = [page for page in selected_pages if page not in covered]
    if unassigned_pages:
        if not default_config_name:
            raise PdfPageSpecError(f"Unassigned pages in route plan: {unassigned_pages}")
        plan.append(RoutePlanItem(config_name=default_config_name, page_indices=unassigned_pages))
    return plan


def _expand_page_spec(spec: int | str, total_pages: int) -> Iterable[int]:
    if isinstance(spec, int):
        return [_normalize_int_page(spec=spec, total_pages=total_pages)]
    if isinstance(spec, str):
        return _normalize_range_page(spec=spec, total_pages=total_pages)
    raise PdfPageSpecError(f"Unsupported page spec type: {spec!r}")


def _normalize_int_page(spec: int, total_pages: int) -> int:
    if spec == -1:
        return total_pages - 1
    if spec < -1:
        raise PdfPageSpecError(f"Negative page index not supported: {spec}")
    if spec >= total_pages:
        raise PdfPageSpecError(f"Page index out of range: {spec}")
    return spec


def _normalize_range_page(spec: str, total_pages: int) -> list[int]:
    clean_spec = spec.strip()
    if "-" not in clean_spec:
        try:
            single = int(clean_spec)
        except ValueError as exc:
            raise PdfPageSpecError(f"Invalid page spec: {spec}") from exc
        return [_normalize_int_page(single, total_pages)]

    chunks = clean_spec.split("-", maxsplit=1)
    if len(chunks) != 2 or not chunks[0] or not chunks[1]:
        raise PdfPageSpecError(f"Invalid range page spec: {spec}")
    try:
        start = int(chunks[0])
        end = int(chunks[1])
    except ValueError as exc:
        raise PdfPageSpecError(f"Invalid range page spec: {spec}") from exc

    # Range format uses human-friendly 1-based page numbers.
    if start <= 0 or end <= 0:
        raise PdfPageSpecError(f"Range must use positive 1-based pages: {spec}")
    if end < start:
        raise PdfPageSpecError(f"Range start cannot be greater than end: {spec}")

    zero_based_start = start - 1
    zero_based_end = end - 1
    if zero_based_end >= total_pages:
        raise PdfPageSpecError(f"Range page out of bounds: {spec}")
    return list(range(zero_based_start, zero_based_end + 1))
