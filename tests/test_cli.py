import pytest

from evals.generate import make_pair
from remeasure.cli import _cell, main, read_text


@pytest.fixture
def pdf(tmp_path):
    path = tmp_path / "a.pdf"
    path.write_bytes(make_pair(3, "plate").old)
    return path


def test_same_file_has_nothing_to_verify(pdf, tmp_path, capsys):
    assert main([str(pdf), str(pdf), "--csv", str(tmp_path / "plan.csv")]) == 0
    assert capsys.readouterr().out.startswith("0 to verify, 0 to check by eye, 0 retired")
    assert (tmp_path / "plan.csv").read_text(encoding="utf-8-sig").startswith("balloon,")


def test_bad_input_gets_a_message_not_a_traceback(pdf, tmp_path, capsys):
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf")
    for args in ([broken, pdf], [pdf, tmp_path / "missing.pdf"], [pdf, pdf, "--results", tmp_path / "missing.csv"]):
        with pytest.raises(SystemExit) as stop:
            main([str(a) for a in args])
        assert stop.value.code == 2
        assert "broken.pdf could not be opened" in (err := capsys.readouterr().err) or "cannot read" in err


def test_hidden_change_is_counted_and_exported(tmp_path, capsys):
    pair = make_pair(3, "plate", kinds=["geometry"])
    (tmp_path / "a.pdf").write_bytes(pair.old)
    (tmp_path / "b.pdf").write_bytes(pair.new)
    main([str(tmp_path / "a.pdf"), str(tmp_path / "b.pdf"), "--csv", str(tmp_path / "plan.csv")])
    out = capsys.readouterr().out
    assert " 0 to check by eye" not in out
    assert "not explained by any listed change" in out
    assert "not explained by any listed change" in (tmp_path / "plan.csv").read_text(encoding="utf-8-sig")


def test_files_saved_by_excel_on_windows(tmp_path):
    path = tmp_path / "m.csv"
    path.write_bytes("balloon;requirement;value\n10;Ø40 H8;40,031\n".encode("cp1252"))
    assert "Ø40 H8" in read_text(path)


def test_drawing_text_cannot_become_a_formula():
    assert _cell("=1+1") == "'=1+1"
    assert _cell("-0.1") == "-0.1"
