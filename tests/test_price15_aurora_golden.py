"""Every real Aurora fixture record keeps its price 1.4 class (or exclusion) under the
current method. The golden file is only read here; see tests/price15_aurora_golden.py."""

from __future__ import annotations

import json

import pytest

from .price15_aurora_golden import GOLDEN, capture, main

GOLDEN_VIEWS = json.loads(GOLDEN.read_text(encoding="utf-8"))
ACTUAL = capture()


def test_golden_views_and_record_ids_are_unchanged():
    assert sorted(ACTUAL) == sorted(GOLDEN_VIEWS)
    for view, groups in GOLDEN_VIEWS.items():
        assert sorted(ACTUAL[view]) == sorted(groups), view
        for g, outcomes in groups.items():
            assert sorted(ACTUAL[view][g]) == sorted(outcomes), (view, g)


@pytest.mark.parametrize("view,group,award_id", [
    (v, g, a) for v, groups in GOLDEN_VIEWS.items() for g, outcomes in groups.items()
    for a in outcomes])
def test_aurora_record_keeps_its_class(view, group, award_id):
    assert ACTUAL[view][group][award_id] == GOLDEN_VIEWS[view][group][award_id]


def test_golden_helper_refuses_without_write(capsys):
    before = GOLDEN.read_bytes()
    assert main([]) == 2
    assert "refusing" in capsys.readouterr().err
    assert GOLDEN.read_bytes() == before
