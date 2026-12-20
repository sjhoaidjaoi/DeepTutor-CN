"""Synthetic fixtures only. Public papers and local answer sheets stay outside Git."""

from string import ascii_uppercase

import pymupdf
import pytest

from deeptutor.services.cn_study import cet_questions as cet


def pdf(text):
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((15, 30), text, fontsize=8)
        return doc.tobytes()


def rows(text):
    return cet.parse(pdf(text), {})


def test_real_pdf_structure_and_answer_boundary():
    # Two columns in the PDF stream and order split across several text blocks.
    source = (
        "Part I Writing (30 minutes)\nDirections: Write a poem.\n"
        "Part II Listening\nQuestions 1 to 3 refer to the recording.\n"
        "1. A) Left C) Up\nB) Right D) Down\n"
        "3.\nA) First\nB)\nSecond\nC) Third\nD) Fourth\n"
        "Part III Reading\nSection C\nPassage One\nAn original paragraph.\n"
        "46. Which fruit?\nA) Apple C) Pear\nB) Cherry D) Plum\n"
        "Passage Two\nAnother paragraph.\n"
        "51. What flower?\nA) Lily B) Rose C) Tulip D) Iris\n"
        "KEYS\nPart II Listening\n1. D\n3. C"
    )
    questions = rows(source)
    assert [q["position"] for q in questions] == [1, 3, 46, 51, 56]
    assert questions[0]["options"] == ["Left", "Right", "Up", "Down"]
    assert questions[1]["options"] == ["First", "Second", "Third", "Fourth"]
    assert questions[2]["options"] == ["Apple", "Cherry", "Pear", "Plum"]
    assert questions[2]["passage"] == "An original paragraph."
    assert questions[3]["passage"] == "Another paragraph."
    assert questions[-1]["stem"] == "Write a poem."
    assert questions[-1]["options"] == []
    assert "KEYS" not in str(questions)
    assert all("answer" not in q and "explanation" not in q for q in questions)


def test_cloze_normalization_and_numeric_content():
    words = "\n".join(f"{k}) word-{k}" for k in ascii_uppercase[:15])
    passage = "26 ___27___ [28] 29 32% and 35% 30 31 32 33 34 35"
    text = f"Part III Reading\nSection A Banked Cloze\n{passage}\nWord Bank: {words}"
    qs = rows(text)
    assert [q["position"] for q in qs] == list(range(26, 36))
    assert all(q["options"][7] == "word-H" and len(q["options"]) == 15 for q in qs)
    assert "___26___ ___27___ ___28___ ___29___ 32% and 35% ___30___" in qs[0]["passage"]
    assert "Word Bank:" not in qs[0]["passage"]
    assert not rows(text.replace("[28]", ""))
    assert not rows(text.replace("O)", "K)"))


@pytest.mark.parametrize("statement_first", [True, False])
def test_matching_before_or_after_passage(statement_first):
    statements = "1. 36. Pick a paragraph.\n2. 37. Pick another."
    paragraphs = "\n".join(f"{k}) Text for {k}." for k in ascii_uppercase[:18])
    pieces = [statements, paragraphs] if statement_first else [paragraphs, statements]
    text = "Part III Reading\nSection B\nExample title\n" + "\n".join(pieces)
    qs = rows(text)
    assert [q["position"] for q in qs] == [36, 37]
    assert qs[0]["options"][-1] == "段落 R"
    assert "Example title\n\nA) Text for A.\n\nB) Text for B." in qs[1]["passage"]
    assert "Pick" not in qs[0]["passage"]
    assert qs[1]["stem"] == "Pick another."
    assert not rows(text.replace("B) Text", "C) Text"))


def test_unreliable_or_mixed_options_do_not_create_questions():
    text = "Part II Listening\n1. A) Left B) Right C) Up D) Down"
    assert rows(text)
    assert not rows(text + "\n1. A) Apple B) Plum C) Cherry D) Orange")
    assert not rows(text.replace("B)", "A)"))
    assert not rows(text.replace("D) Down", "D) Up"))
    assert not rows(text.replace("D) Down", ""))


def test_instruction_fragment_does_not_leak_into_hearing_option():
    text = (
        "Part II Listening\n6. A) First B) Second C) Third D) The last item.\n"
        "four questions. Both the passage and the questions appear here.\n"
        "7. A) East B) North C) West D) South"
    )
    qs = rows(text)
    assert [q["position"] for q in qs] == [6, 7]
    assert qs[0]["options"][-1] == "The last item."


def test_grouped_columns_require_exact_paired_options():
    text = (
        "Part II Listening\n"
        "8. A) First B) Second\n9. A) East B) North\n"
        "C) Third D) Fourth\nC) West D) South"
    )
    qs = rows(text)
    assert [q["position"] for q in qs] == [8, 9]
    assert qs[0]["options"] == ["First", "Second", "Third", "Fourth"]
    assert qs[1]["options"] == ["East", "North", "West", "South"]
    assert not rows(text.replace("D) South", ""))
    assert not rows(text.replace("9.", "10."))
    assert not rows(text.replace("9.", "Questions 9 to 10 refer to another group.\n9."))


def test_ocr_headers_are_not_questions():
    assert cet._PAGE_HEADING.fullmatch("• 2023年12月四级真题（第二套）•")
    assert cet._PAGE_HEADING.fullmatch("2024 年12 月英语六级真题第1 套 第1 页，共9 页")
    assert not cet._PAGE_HEADING.fullmatch("2024 年12 月英语六级真题第1 套 阅读文章内容")
    text = (
        "Part UI\nReading Comprehension\nSection C\nPassage Two\nThe text goes here.\n"
        "51. Which letter?\nA) Alpha B) Beta C) Gamma D) Delta"
    )
    assert rows(text)[0]["position"] == 51


def test_article_numbers_do_not_truncate_reading():
    text = (
        "Part III Reading\nSection C\nPassage One\nStudents regarded\n"
        "30 July as a holiday.\n46. Which month?\nA) March B) May C) July D) August\n"
        "47 Which date?\nA) 1st B) 2nd C) 3rd D) 30th"
    )
    qs = rows(text)
    assert [q["position"] for q in qs] == [46, 47]
    assert qs[0]["passage"] == "Students regarded 30 July as a holiday."


def test_skip_combined_blank_oversized_and_invalid():
    text = "Part II Listening\n1. A) Left B) Right C) Up D) Down"
    assert not cet.parse(pdf(text), {"combined": "1–3"})
    assert not rows("")
    assert not cet.parse(b"invalid", {})
    assert not cet.parse(b"%PDF-broken", {})
    with pymupdf.open() as doc:
        for _ in range(61):
            doc.new_page()
        doc[0].insert_text((15, 30), text)
        assert not cet.parse(doc.tobytes(), {})


@pytest.mark.parametrize("wrong", [dict(year=2020), dict(month=6), dict(subject="英语六级"), dict(paper=2)])
def test_title_mismatch(wrong):
    title = "大学英语四级考试2025 年12 月真题 (第一套)\nPart I\n"
    assert cet._matches_title(title, dict(subject="英语四级", year=2025, month=12, paper=1))
    assert not cet._matches_title(title, wrong)


def test_translation_and_writing_hints_keep_answers_out(monkeypatch):
    text = (
        "Part I Writing (30 minutes)\nWrite about cooking.\n✍ 写作提示\n"
        "Part IV Translation\n【中文原文】\n请看图书 馆。\n"
        "答案速查（第一套）\nPart II Listening\n1. B"
    )
    monkeypatch.setattr(cet, "_read_pdf", lambda *_: text)
    qs = cet.parse(b"", {})
    assert [q["position"] for q in qs] == [56, 57]
    assert qs[0]["stem"] == "Write about cooking."
    assert qs[1]["stem"].endswith("请看图书馆。")
    assert "答案" not in str(qs)


PAPER = dict(subject="英语六级", year=2025, month=6, paper=1)


def page(writing="", translation=""):
    def section(name, part, title, prompt, rubric):
        return (
            f'<section class="part" id="{name}"><h2><span class="tag">Part {part}</span> '
            f'{title} <span class="score">主观题</span></h2><div class="subjective"><h3>题目</h3>'
            f'<div class="passage">{prompt}</div><div class="rubric"><h3>评分</h3>'
            f'<pre class="rubrictxt">{rubric}</pre></div></div></section>'
        )

    return (
        "<title>2025年6月 第1套 · 六级自测</title><h1>2025年6月 第1套 自测练习</h1>"
        + section("writing", "I", "写作", "Directions: Write an essay.", writing)
        + section("translation", "IV", "翻译", "【中文原文】\n世 界很大。\n本资源根据页面整理", translation)
    ).encode()


def test_subjective_fields_keep_hints_out_of_student_prompt():
    result = cet.parse_subjective(
        page("写作思路：自拟观点\n参考范文：Today&#x27;s a test.",
             "题目原文：测试\n参考译文：A big world.\n翻译要点：注意时态\n全真试题整理"),
        PAPER,
    )
    writing, translation = result
    assert [q["position"] for q in result] == [56, 57]
    assert writing["stem"] == "Write an essay."
    assert writing["answer"] == "Today's a test."
    assert writing["explanation"] == "自拟观点"
    assert translation["stem"] == "请将下面的段落翻译成英文。\n世界很大。"
    assert translation["answer"] == "A big world."
    assert translation["explanation"] == "注意时态"


def test_empty_reference_keeps_question_available():
    rows = cet.parse_subjective(page(), PAPER)
    assert [q["kind"] for q in rows] == ["写作", "翻译"]
    assert all(not q["answer"] and not q["explanation"] for q in rows)


def test_alt_rubric_layout_keeps_notes_and_essay_separate():
    raw = page("📄 范文\nOriginal sample.\n📌 写作亮点：举例",
               "参考译文：An example.\n📌 关键译点：简洁\n📚 仅供参考")
    source = raw.decode().replace("Directions: Write an essay.", "Suppose you teach. 写作方法")
    writing, translation = cet.parse_subjective(source.replace("【中文原文】", "").encode(), PAPER)
    assert writing["stem"] == "Suppose you teach."
    assert writing["answer"] == "Original sample."
    assert writing["explanation"] == "举例"
    assert translation["answer"] == "An example."
    assert translation["explanation"] == "简洁"
    assert translation["stem"].endswith("世界很大。")


def test_page_editor_metadata_and_footer_do_not_change_questions():
    source = page().decode()
    source = source.replace("<title>", '<title data-page-node-id="example">')
    source = source.replace("Directions:", "Directions").replace("本资源根据", "全真试题整理")
    source = source.replace("【中文原文】", "【原文】")
    assert cet.parse_subjective(source.encode(), PAPER) == cet.parse_subjective(page(), PAPER)


def test_outline_does_not_become_a_reference_answer():
    writing, translation = cet.parse_subjective(
        page("参考立意与思路：请先举例", "参考译文：An example.\n翻译要点解析：简洁"), PAPER
    )
    assert not writing["answer"]
    assert "请先举例" in writing["explanation"]
    assert translation["answer"] == "An example."
    assert translation["explanation"] == "简洁"


@pytest.mark.parametrize("wrong", [dict(year=2026), dict(month=12), dict(subject="英语四级"), dict(paper=3)])
def test_subjective_rejects_wrong_paper(wrong):
    assert not cet.parse_subjective(page(), dict(PAPER, **wrong))
    assert not cet.parse_subjective(page().replace(b"<h1>", b"<h1>Other"), PAPER)


def test_unsafe_or_leaked_prompt_excluded():
    for injection in [b"<script>test</script>", "参考范文：sample".encode(), b"&lt;b&gt;"]:
        raw = page().replace(b"Write an essay.", injection)
        assert [q["position"] for q in cet.parse_subjective(raw, PAPER)] == [57]
