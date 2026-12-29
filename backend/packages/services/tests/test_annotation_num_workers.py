"""How many worker processes the annotation app starts (story 183-backend-image, criterion 8)."""

import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

from lang3s.services.apps import annotation as annotation_app


@pytest.mark.usefixtures("fake_redis", "restore_signal_handlers")
@pytest.mark.parametrize(
    ("args", "expected"),
    [
        pytest.param([], 4, id="uses-the-setting"),
        pytest.param(["--num-workers", "2"], 2, id="option-wins-over-the-setting"),
    ],
)
def test_worker_count_comes_from_the_setting_unless_given_on_the_command_line(
    monkeypatch: pytest.MonkeyPatch, args: list[str], expected: int
):
    manager_class = MagicMock()
    manager_class.return_value.__enter__.return_value.imap.return_value = iter([])
    monkeypatch.setattr(annotation_app, "MultiprocessingManager", manager_class)
    monkeypatch.setattr(annotation_app, "_prepare_for_fork", AsyncMock())
    monkeypatch.setattr(annotation_app.config, "annotation_num_workers", 4)
    monkeypatch.setattr(sys, "argv", ["annotation", *args])

    annotation_app.main()

    manager_class.assert_called_once_with(workers=expected)
