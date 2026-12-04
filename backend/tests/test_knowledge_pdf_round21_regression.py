"""Round 21 PDF structure checks using generated, non-corpus fixtures."""

from __future__ import annotations

from knowledge.chunking import chunk
from knowledge.normalize import normalize
from knowledge.parsers import pdf
from tests.fixtures.knowledge import make_pdf


def _chunks(pages):
    return chunk(normalize(pdf.parse(make_pdf(pages))), source_id="round21-fixture",
                 document_id="rice-procedure", document_version="fixture-v1")


def _one(chunks, phrase):
    found = [item for item in chunks if phrase in item.content]
    assert len(found) == 1, (phrase, found)
    return found[0]


def test_three_heading_levels_repeat_numbers_under_a_new_chapter_and_keep_page_locators():
    chunks = _chunks([
        ["CHƯƠNG I CANH TÁC", "1. Quản lý nước tưới", "Nội dung tưới cho lúa được ghi nhận.",
         "1.1. Giai đoạn đầu vụ", "Theo dõi nước ở giai đoạn đầu vụ."],
        ["1.1.1. Theo dõi mực nước", "Đo mực nước mỗi ngày tại thửa ruộng.",
         "CHƯƠNG II THU HOẠCH", "1. Quản lý sau thu hoạch", "Thu gom rơm rạ sau vụ Đông Xuân."],
    ])
    early = _one(chunks, "Đo mực nước")
    later = _one(chunks, "Thu gom rơm rạ")
    assert early.section_path == ("CHƯƠNG I CANH TÁC > 1. Quản lý nước tưới"
                                  " > 1.1. Giai đoạn đầu vụ > 1.1.1. Theo dõi mực nước")
    assert (early.page_from, early.page_to) == (2, 2)
    assert later.section_path == "CHƯƠNG II THU HOẠCH > 1. Quản lý sau thu hoạch"
    assert (later.page_from, later.page_to) == (2, 2)


def test_units_dates_chemical_names_and_vietnamese_diacritics_stay_in_content():
    chunks = _chunks([
        ["KỸ THUẬT CANH TÁC LÚA", "1. Theo dõi phát thải",
         "CH4, N2O và CO2e được ghi trong báo cáo ngày 2.10.2025.",
         "Liều lượng 2.5 kg/ha áp dụng theo phép đo thực tế."],
        ["2. Quản lý phụ phẩm", "Rơm rạ được thu gom tại thửa ruộng.",
         "Không tự diễn giải đơn vị hoặc công thức phát thải."],
    ])
    first = _one(chunks, "CH4")
    assert first.section_path == "KỸ THUẬT CANH TÁC LÚA > 1. Theo dõi phát thải"
    assert "N2O" in first.content and "CO2e" in first.content
    assert "2.10.2025" in first.content and "2.5 kg/ha" in first.content
    assert "Liều lượng" in first.content
    assert _one(chunks, "Rơm rạ").section_path == "KỸ THUẬT CANH TÁC LÚA > 2. Quản lý phụ phẩm"


def test_line_broken_single_word_title_is_not_promoted_as_a_section():
    parsed = pdf.parse(make_pdf([["CHƯƠNG I CANH TÁC", "1. Quản lý", "nước tưới cho lúa.",
                                  "Nội dung giải thích đủ dài cho trang kiểm thử."]]))
    assert not any(block.kind == "heading" and block.text.startswith("1.") for block in parsed.blocks)
