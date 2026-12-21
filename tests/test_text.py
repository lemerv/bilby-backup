from datetime import datetime

from pbm.text import duration, plural, short_date, size_text, some


def test_plural():
    assert plural(1, "photo") == "1 photo"
    assert plural(64605, "asset") == "64,605 assets"


def test_size_text():
    assert size_text(1_730_395) == "2 MB"
    assert size_text(60_000_000_000) == "60.0 GB"
    assert size_text(4_000) == "4 KB"


def test_some():
    assert some(["a", "b", "c", "d", "e"]) == "a, b, c and 2 more"


def test_duration():
    assert duration(62) == "1:02"
    assert duration(3723) == "1:02:03"
    assert duration(-5) == "0:00"


def test_short_date():
    now = datetime(2026, 11, 8)
    assert short_date(datetime(2026, 11, 8, 17, 16), now) == "8 Nov"
    assert short_date(datetime(2025, 3, 1), now) == "1 Mar 2025"
    assert short_date(None) == ""
