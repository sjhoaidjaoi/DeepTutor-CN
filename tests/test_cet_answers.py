"""Synthetic layouts only. The real papers stay outside the repository."""
import pytest

from deeptutor.services.cn_study import cet_answers as keys
from deeptutor.services.cn_study import cet_nju

PAPER = {"subject": "英语六级", "year": 2026, "month": 6, "paper": 2}
FOLDER = "六级真题/2026.06/答案解析/"
PDF = FOLDER + "cet6_2026_06_2_ans.pdf"
MD = FOLDER + "2026年6月六级参考答案（卷面对照校对版）.md"
TITLE = "2026 年 6 月大学英语六级试题（第二套）\n"


def question(n, options="ABCD", **kwargs):
    return dict(position=n, options=list(options), stem="How did they find the trees?", **kwargs)


def test_selects_matching_single_document_only():
    others = [
        FOLDER + "cet4_2026_06_2_ans.pdf",
        FOLDER + "cet6_2025_06_2_ans.pdf",
        FOLDER + "cet6_2026_06_2-3_ans.pdf",
        FOLDER + "第1套英语六级真题解析.pdf",
        "六级真题/2026.05/答案解析/第2套英语六级真题解析.pdf",
    ]
    assert not keys.choose(others, PAPER)
    assert keys.choose([*others, PDF], PAPER) == [PDF]
    assert keys.choose([PDF, MD], PAPER) == [MD]
    assert not keys.choose([PDF], dict(PAPER, combined="1–3"))


@pytest.mark.parametrize("bad", ["第五套", "第一套", "2025 年 6 月六级第二套", "2026 年 6 月四级第二套"])
def test_requires_identity_before_join(monkeypatch, bad):
    monkeypatch.setattr(keys, "_pdf", lambda _: bad + "\nKEYS\n1.\nB\n")
    assert keys.parse({PDF: b"scan"}, PAPER, [question(1)], b"wrong") == {}


def test_grouped_answers_are_atomic(monkeypatch):
    monkeypatch.setattr(
        keys, "_pdf", lambda _: TITLE + "KEYS\n1 \n2\nA\nB\nPart III\n26\n27\n28\nA\nC\n"
    )
    result = keys.parse({}, PAPER, [question(n) for n in (1, 2, 26, 27, 28)], b"sample")
    assert {n: row["answer"] for n, row in result.items()} == {1: "A", 2: "B"}
    assert "复盘" in result[1]["explanation"]


def test_pair_conflict_and_incomplete_options_are_ungraded(monkeypatch):
    docs = {
        b"orig": TITLE + "答案速查（第2套）\n1.\nB\n2.\nA\n3.\nD\n",
        b"key": TITLE + "1\nB\n2\nC\n3\nD\n1. B — News about the trees.\nPart III Reading",
    }
    monkeypatch.setattr(keys, "_pdf", docs.get)
    result = keys.parse(
        {PDF: b"key"}, PAPER, [question(1), question(2), question(3, "ABC")], b"orig"
    )
    assert result[1]["answer"] == "B"
    assert result[1]["explanation"].endswith("News about the trees.")
    assert result[2]["answer"] == ""
    assert "冲突" in result[2]["explanation"]
    assert result[2]["conflict_source"] == "原卷与配套答案汇总"
    assert 3 not in result


def test_rejects_speculative_listening_without_dropping_reading(monkeypatch):
    text = TITLE + "录音缺失\n1\nD\n1. D — guessed.\n26\nC\n26. oak (C) — A tree.\n"
    monkeypatch.setattr(keys, "_pdf", lambda data: text if data else "")
    rows = keys.parse({PDF: b"key"}, PAPER, [question(1), question(26)])
    assert set(rows) == {26}
    assert "oak" in rows[26]["explanation"]
    assert "A tree." in rows[26]["explanation"]


def test_markdown_no_cross_suite_fallback():
    data = (
        "## 听力\n| 第 1 套 |" + " A A B C D |" * 5
        + "\n## 阅读\n| 第 2 套 |" + " B C A D D |" * 6
        + "\n## 第 2 套：学习示例\n### 写作：校内树木\nThe garden trees behind the college are old.\n"
        + "## 第 3 套：学习示例\n### 翻译：交通\nWe walked all the way to the library.\n"
    )
    rows = keys.parse({MD: data.encode()}, PAPER, [question(n) for n in (1, 26, 55, 56, 57)])
    assert set(rows) == {26, 55, 56}
    assert rows[26]["answer"] == "B" and rows[55]["answer"] == "D"
    assert rows[56]["answer"].endswith("are old.")


def test_review_hints_use_source_words_and_correct_paragraph():
    blank = question(30, ["some", "trees"], passage="The old ___30___ in our garden fell.")
    assert "old 【trees】 in" in keys.explain(blank, "B")
    match = question(36, passage="A) Trees are everywhere.\n\nB) Maple trees grew here.")
    hint = keys.explain(match, "B")
    assert "Maple trees" in hint and "everywhere" not in hint
    assert not keys.explain(match, "Y")


def test_bad_or_image_only_documents_do_not_create_answers():
    assert not keys.parse({PDF: b"%PDF-invalid"}, PAPER, [question(1)], b"")


def _html(n, answer, body, kind="q"):
    return (
        f'<title>2026年6月 第2套 · 六级自测</title>'
        f'<div class="{kind}" data-no="{n}" data-ans="{answer}">{body}</div>'
    ).encode()


def test_html_listening_match_requires_every_option_in_order():
    opts = ["Tom's", "Oak City", "Big Trees", "New Garden"]
    body = "".join(
        f'<label class="opt" data-key="{k}"><input type="radio" value="{k}">'
        f'<span class="okey">{k}</span><span class="otext">{v}</span></label>'
        for k, v in zip("ABCD", opts, strict=True)
    ).replace("Tom's", "Tom&#x27;s")
    raw = _html(1, "B", body)
    qs = [question(1, opts)]
    assert cet_nju.parse(raw, PAPER, qs)[1]["answer"] == "B"
    assert not cet_nju.parse(raw, PAPER, [question(1, opts[::-1])])
    assert not cet_nju.parse(raw, dict(PAPER, paper=1), qs)
    assert not cet_nju.parse(raw + raw, PAPER, qs)
    assert not cet_nju.parse(_html(1, "E", body), PAPER, qs)


def test_html_cloze_requires_the_same_word_bank():
    opts = "ABCDEFGHIJKLMNO"
    body = "".join(f'<option value="{k}">{k}. {k}</option>' for k in opts)
    raw = _html(26, "F", body, "blank")
    assert cet_nju.parse(raw, PAPER, [question(26, opts)])[26]["answer"] == "F"
    assert not cet_nju.parse(raw, PAPER, [question(26, opts[::-1])])


def test_html_matching_checks_statement_and_answer_paragraph():
    body = '<span class="qno">36.</span> How did they find the trees?</div>'
    body += '<div class="para" data-key="B"><b class="pkey">B</b> Old trees.</div>'
    raw = _html(36, "B", body, "mstmt")
    qs = [question(36, passage="A) New trees.\n\nB) Old trees.")]
    assert cet_nju.parse(raw, PAPER, qs)[36]["answer"] == "B"
    assert not cet_nju.parse(raw.replace(b"Old", b"New"), PAPER, qs)
    assert not cet_nju.parse(raw.replace(b"find", b"ignore"), PAPER, qs)


def test_detailed_pdf_is_reading_only_and_needs_consistent_word_bank(monkeypatch):
    paper = dict(PAPER, subject="英语四级")
    text = (
        TITLE.replace("六", "四")
        + "1. A — Sample distractor.\nPart III Reading\n"
        + "26. A (sun) — First.\n27. air (B) — Second.\n28. C (tree) — Third.\n"
        + "29. river (D) — Fourth.\n30. E (snow) — Fifth.\n"
        + "36. B — A related paragraph.\n46. C — Reading example.\nPart IV Translation\n"
    )
    monkeypatch.setattr(keys, "_pdf", lambda _: text)
    opts = ["sun", "air", "tree", "river", "snow"]
    qs = [question(n, opts) for n in (1, 26, 27, 28, 29, 30, 36, 46)]
    result = cet_nju.parse_pdf(b"sample", paper, qs)
    assert set(result) == {26, 27, 28, 29, 30, 36, 46}
    assert result[26]["answer"] == "A"
    assert "Reading example" in result[46]["explanation"]
    assert not cet_nju.parse_pdf(b"sample", dict(paper, paper=1), qs)
    qs[1]["options"].reverse()
    assert not cet_nju.parse_pdf(b"sample", paper, qs)


def test_split_a_lost_matching_item_only_on_full_topic_agreement():
    letters = "ABCDEFGHIJ"
    paragraphs = {k: f"Little trees grow on island {k}." for k in letters}
    passage = "\n\n".join(f"[{k}] {v}" for k, v in paragraphs.items())
    html = "".join(
        f'<div class="para" data-key="{k}"><b class="pkey">{k}</b> {v}</div>'
        for k, v in paragraphs.items()
    )
    questions = []
    for n, k in enumerate(letters, start=36):
        text = f"It is said that there are trees on island {k}."
        html += (
            f'<div class="mstmt" data-no="{n}" data-ans="{k}">'
            f'<div class="qhead"><span class="qno">{n}.</span> {text}</div></div>'
        )
        if n == 41:
            questions[-1]["stem"] += " 41." + text.replace("It", "1t")
        else:
            questions.append(dict(position=n, section="段落匹配", stem=text,
                                  options=list(letters), passage=passage))
    raw = ("<title>2026年6月 第2套 · 六级自测</title>" + html).encode()
    before = questions[4]["stem"]
    assert not cet_nju.supplement(raw.replace(b"Little", b"Big"), PAPER, questions)
    assert not cet_nju.supplement(raw.replace(b"island F.", b"island Z."), PAPER, questions)
    assert not cet_nju.supplement(raw.replace(b"are trees on island F", b"are birds on island F"), PAPER, questions)
    assert questions[4]["stem"] == before
    extras = cet_nju.supplement(raw, PAPER, questions)
    assert len(extras) == 1
    assert extras[0]["position"] == 41 and extras[0]["answer"] == "F"
    assert extras[0]["stem"].startswith("It is said")
    assert questions[4]["stem"].endswith("island E.")
    assert not cet_nju.supplement(raw, PAPER, questions + extras)


@pytest.mark.parametrize("level,positions", [
    ("四", [8, 11, 13, 19, 20]),
    ("六", [1, 2, 3, 4, 7]),
])
def test_appended_suite_cannot_supply_missing_keys(monkeypatch, level, positions):
    paper = dict(PAPER, subject=f"英语{level}级", year=2024, month=12)
    title = f"2024年12月英语{level}级第二套\nKEYS 第2套\n"
    prefix = title + "25. B\n" + "header " * 32
    for n in positions:
        for marker, expected in [("第三套", {25}), ("第 2 套", {25, n})]:
            text = f"{prefix}\n{marker}\n{n}. A\n"
            monkeypatch.setattr(keys, "_pdf", lambda _: text)
            rows = keys.parse({}, paper, [question(25), question(n)], b"mock")
            assert set(rows) == expected
            assert rows[25]["answer"] == "B"


def test_ambiguous_header_rejects_entire_key():
    assert not list(keys._embedded("KEYS 第2套\n1. A\n第三套\n2. B", 2))


def test_missing_number_cannot_shift_later_answers():
    assert list(keys._table("1 3 4 A B C")) == []
    assert list(keys._table("1. A\n3. C\n4. D")) == [(1, "A"), (3, "C"), (4, "D")]
    assert list(keys._table("12 1314 A B C")) == []


@pytest.mark.parametrize("paired", [False, True])
@pytest.mark.parametrize("marker, same", [
    ("说明：请勿参照第三套", True),
    ("第三套", False),
    ("第?套", False),
    ("第 ？ 套", False),
    ("第�套", False),
    ("第 2 套", True),
])
def test_continuation_requires_reliable_edition(monkeypatch, paired, marker, same):
    text = TITLE + ("" if paired else "KEYS 第2套\n") + "25. B\n" + "header " * 32
    text += f"\n{marker}\n26. A\n"
    monkeypatch.setattr(keys, "_pdf", lambda data: text if data else "")
    rows = keys.parse({PDF: b"mock"} if paired else {}, PAPER, [question(25), question(26)],
                      b"" if paired else b"mock")
    assert rows[25]["answer"] == "B"
    assert (26 in rows) == same
    if same:
        assert rows[26]["answer"] == "A"
