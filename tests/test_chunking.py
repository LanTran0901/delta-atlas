from optibot.articles import Article
from optibot.chunking import MAX_WORDS, chunks


def guide(body):
    return Article(7, "Guide", "https://support.optisigns.com/hc/en-us/articles/7", body)


def test_break_before_heading_and_anchor_instead_of_after():
    section = '<a id="video"></a>\n\n## Video\n\n### Add a video\n\n' + "step " * 50
    doc = guide("first " * 410 + "\n\n---\n\n" + section + "\n\n---")
    before, after = chunks(doc)
    assert before.strip().endswith("first")
    assert section in after and not after.strip().endswith("---")


def test_blank_lines_inside_fence_are_preserved_and_not_used_as_boundaries():
    sample = "```python\ndef login():\n    a = 1\n\n    # Keep comments\n    return a\n```"
    doc = guide("one " * 426 + "\n\n" + sample)
    assert chunks(doc)[-1] == doc.header + sample + "\n"


def test_overlong_code_reopens_fences_with_language_and_retains_lines():
    code = "\n".join(f"    value = {n}" for n in range(420))
    doc = guide(f"## Example\n\n```python\n{code}\n```")
    pieces = chunks(doc)
    assert len(pieces) > 1
    assert all(p.count("```") == 2 and len(p.split()) <= MAX_WORDS for p in pieces)
    assert "\n".join(p.split("```python\n")[1].split("\n```")[0] for p in pieces) == code


def test_long_tables_repeat_header_without_splitting_rows():
    header = "| Col | Data |\n| --- | --- |\n"
    rows = [f"| {n} | row |" for n in range(240)]
    doc = guide(header + "\n".join(rows))
    pieces = chunks(doc)
    assert all(p.startswith(doc.header + header) and len(p.split()) <= MAX_WORDS for p in pieces)
    assert [
        line for p in pieces for line in p.removeprefix(doc.header + header).splitlines()
    ] == rows
