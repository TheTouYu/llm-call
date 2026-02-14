from io import BytesIO
from pathlib import Path

import fitz
from PIL import Image
import pytest

from app.services.pdf_processor import (
    PdfPageSpecError,
    build_route_plan,
    merge_page_images,
    render_pdf_pages,
    resolve_page_indices,
)


def _create_sample_pdf(path: Path, pages: int = 3) -> None:
    doc = fitz.open()
    for index in range(pages):
        page = doc.new_page()
        page.insert_text((72, 72), f"page-{index}")
    doc.save(path)
    doc.close()


def test_resolve_page_indices_supports_int_minus_one_and_range() -> None:
    indices = resolve_page_indices(use_pdf_pages=[0, -1, "1-2"], total_pages=3)
    assert indices == [0, 2, 1]


def test_resolve_page_indices_raises_for_out_of_bounds() -> None:
    with pytest.raises(PdfPageSpecError, match="out of range"):
        resolve_page_indices(use_pdf_pages=[4], total_pages=3)


def test_render_pdf_pages_returns_png_bytes(tmp_path: Path) -> None:
    pdf_path = tmp_path / "demo.pdf"
    _create_sample_pdf(pdf_path, pages=3)

    result = render_pdf_pages(pdf_path=pdf_path, use_pdf_pages=[0, "2-3"])

    assert result.page_indices == [0, 1, 2]
    assert len(result.images) == 3
    for image_bytes in result.images:
        image = Image.open(BytesIO(image_bytes))
        assert image.format == "PNG"


def test_merge_page_images_vertical_stack() -> None:
    image1 = Image.new("RGB", (120, 80), "red")
    image2 = Image.new("RGB", (120, 100), "blue")
    buffer1 = BytesIO()
    buffer2 = BytesIO()
    image1.save(buffer1, format="PNG")
    image2.save(buffer2, format="PNG")

    merged = merge_page_images([buffer1.getvalue(), buffer2.getvalue()])
    merged_image = Image.open(BytesIO(merged.image))
    assert merged_image.format == "JPEG"
    assert merged.width == 120
    assert merged.height == 180
    assert not merged.downsampled


def test_merge_page_images_downsamples_when_max_pixels_exceeded() -> None:
    image1 = Image.new("RGB", (300, 300), "white")
    image2 = Image.new("RGB", (300, 300), "white")
    b1 = BytesIO()
    b2 = BytesIO()
    image1.save(b1, format="PNG")
    image2.save(b2, format="PNG")

    merged = merge_page_images([b1.getvalue(), b2.getvalue()], max_pixels=50_000)
    assert merged.width * merged.height <= 50_000
    assert merged.downsampled


def test_build_route_plan_with_rules_and_default() -> None:
    plan = build_route_plan(
        total_pages=4,
        use_pdf_pages=[0, 1, 2, 3],
        route_rules=[
            {"pages": [0, "3-4"], "config": "header"},
            {"pages": [1], "config": "body"},
        ],
        default_config_name="fallback",
    )

    assert len(plan) == 2
    assert plan[0].config_name == "header"
    assert plan[0].page_indices == [0, 2, 3]
    assert plan[1].config_name == "body"
    assert plan[1].page_indices == [1]


def test_build_route_plan_raises_when_unassigned_and_no_default() -> None:
    with pytest.raises(PdfPageSpecError, match="Unassigned pages"):
        build_route_plan(
            total_pages=3,
            use_pdf_pages=[0, 1, 2],
            route_rules=[{"pages": [0], "config": "first"}],
            default_config_name=None,
        )


def test_build_route_plan_without_rules_uses_default_for_all_pages() -> None:
    plan = build_route_plan(
        total_pages=3,
        use_pdf_pages=[0, 2],
        route_rules=None,
        default_config_name="default-model",
    )
    assert len(plan) == 1
    assert plan[0].config_name == "default-model"
    assert plan[0].page_indices == [0, 2]
