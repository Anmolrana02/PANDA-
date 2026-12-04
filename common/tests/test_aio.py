"""Tests for run_async (spec 02c Part A): the Windows-safe way to start async code."""

import asyncio

import pytest

from common.aio import _loop_factory, run_async


def test_a1_windows_uses_the_selector_loop() -> None:
    assert _loop_factory("win32") is asyncio.SelectorEventLoop


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_a2_other_platforms_use_the_default_loop(platform: str) -> None:
    assert _loop_factory(platform) is None


def test_a3_returns_the_result() -> None:
    async def answer() -> int:
        return 42

    assert run_async(answer()) == 42


def test_a4_an_error_reaches_the_caller_as_the_same_type() -> None:
    async def fail() -> None:
        raise KeyError("x")

    with pytest.raises(KeyError, match="x"):
        run_async(fail())
