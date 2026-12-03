# Copyright (C) 2026 Karol Kędzia
# SPDX-License-Identifier: Apache-2.0
"""An instance-level monkeypatch on the shared session must not outlive its test.

``monkeypatch.setattr(instance, "method", ...)`` undoes itself by storing the
original *bound* method on the instance, which then shadows any later
class-level patch of that method. The two tests below run in order on one
worker (one module, ``--dist loadscope``).
"""

from __future__ import annotations

import pytest


def _refuse(*_args: object, **_kwargs: object) -> None:
    raise AssertionError("instance patch still active")


def _class_patch(*_args: object, **_kwargs: object) -> str:
    return "class patch"


def test_patches_the_shared_reader_instance(
    open_berka_sphere: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypertopos_mcp.server import _state

    monkeypatch.setattr(_state["session"]._reader, "read_points_batch", _refuse)
    monkeypatch.setattr(_state["navigator"], "temporal_hint", _refuse)


def test_a_later_class_patch_reaches_the_shared_instances(
    open_berka_sphere: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hypertopos.navigation.navigator import GDSNavigator
    from hypertopos.storage.reader import GDSReader

    from hypertopos_mcp.server import _state

    monkeypatch.setattr(GDSReader, "read_points_batch", _class_patch)
    monkeypatch.setattr(GDSNavigator, "temporal_hint", _class_patch)

    assert _state["session"]._reader.read_points_batch() == "class patch"
    assert _state["navigator"].temporal_hint() == "class patch"
