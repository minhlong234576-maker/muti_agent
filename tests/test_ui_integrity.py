from pathlib import Path
import re


UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def test_all_js_get_element_by_id_exist_in_html():
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")
    html_ids = set(re.findall(r'id="([^"]+)"', html))
    assert len(html_ids) >= 25

    missing: list[tuple[str, str]] = []
    for js_file in sorted((UI_DIR / "js").glob("*.js")):
        src = js_file.read_text(encoding="utf-8")
        for ref in re.findall(r"getElementById\(['\"]([^'\"]+)['\"]\)", src):
            if ref not in html_ids:
                missing.append((js_file.name, ref))
    assert missing == [], f"JS references missing HTML IDs: {missing}"


def test_html_form_validation_and_accessibility_invariants():
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")

    # Every <dialog> must have aria-labelledby
    dialogs = re.findall(r"<dialog\b[^>]*>", html)
    assert len(dialogs) == 2
    for dlg in dialogs:
        assert "aria-labelledby=" in dlg

    # maxTokensInput default value must satisfy min/step (no stepMismatch)
    m = re.search(r'<input[^>]*id="maxTokensInput"[^>]*>', html)
    assert m is not None
    tag = m.group(0)
    val = int(re.search(r'value="(\d+)"', tag).group(1))
    min_v = int(re.search(r'min="(\d+)"', tag).group(1))
    step_v = int(re.search(r'step="(\d+)"', tag).group(1))
    assert val >= min_v
    assert (val - min_v) % step_v == 0

    # Canvas has accessible role and label
    assert 'id="officeCanvas"' in html
    assert 'role="img"' in html
    assert 'aria-label=' in html
