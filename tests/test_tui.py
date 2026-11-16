from __future__ import annotations

import re

import pytest
from prompt_toolkit.input.base import DummyInput
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.styles import Style

import fzp.tui as tui

from fzp.tui import (
    MAX_VISIBLE_RESULTS,
    NO_MATCH,
    PROMPT,
    STYLE,
    Picker,
    status_text,
)


@pytest.fixture(autouse=True)
def dummy_terminal(monkeypatch):
    """这些单元测试不需要真实终端，在 Windows CI 中也不能访问控制台。"""
    monkeypatch.setattr(tui, "create_input", lambda **kwargs: DummyInput())
    monkeypatch.setattr(tui, "create_output", lambda *args, **kwargs: DummyOutput())

CJK = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")


def _rule(style: Style, class_name: str) -> str:
    for name, value in style.style_rules:
        if name == class_name:
            return value
    raise AssertionError(f"missing style rule: {class_name}")


def test_ui_texts_are_english():
    for text in (PROMPT, NO_MATCH, status_text(1, 3, 10), status_text(0, 0, 10)):
        assert not CJK.search(text), text


def test_status_text():
    assert status_text(1, 3, 10) == "  1/3  (10 items)"
    assert status_text(0, 0, 10) == "  0/10  (10 items)"


def test_status_text_with_multi_select():
    assert status_text(1, 3, 10, 2) == "  1/3  (2 selected)  (10 items)"
    assert status_text(0, 0, 10, 1) == "  0/10  (1 selected)  (10 items)"


def test_picker_is_inline_and_erased_on_exit():
    """Ctrl-T 场景必须保留 shell 屏幕，在光标下方展开，而不是全屏清屏。"""
    picker = Picker(["a", "b"])
    assert picker.app is not None
    assert picker.app.full_screen is False
    assert picker.app.erase_when_done is True
    assert picker._visible_rows() == 2


def test_visible_results_are_capped():
    picker = Picker([str(i) for i in range(50)])
    assert picker._visible_rows() == MAX_VISIBLE_RESULTS


def test_match_is_foreground_highlight_not_background():
    """命中字符只换文字颜色，不使用背景色 / 反显。"""
    for class_name in ("match", "current match", "current", "pointer"):
        rule = _rule(STYLE, class_name)
        assert "reverse" not in rule, (class_name, rule)
        assert "bg:" not in rule and "bgcolor" not in rule, (class_name, rule)
        assert "fg:" in rule, (class_name, rule)


def test_match_uses_a_distinct_color_from_current_line():
    match_rule = _rule(STYLE, "match")
    current_rule = _rule(STYLE, "current")
    assert "ansibrightgreen" in match_rule
    assert "ansibrightgreen" not in current_rule


def test_pick_async_hosts_into_a_running_application():
    """嵌入模式：换宿主的 layout / 键位 / 样式，复用宿主的事件循环与输入。"""
    import asyncio

    from prompt_toolkit.application import Application
    from prompt_toolkit.layout import Layout, Window

    host = Application(layout=Layout(Window()), input=DummyInput(), output=DummyOutput())
    saved_layout, saved_keys, saved_style = host.layout, host.key_bindings, host.style
    picker = Picker(["alpha", "beta"])

    async def scenario():
        task = asyncio.ensure_future(picker.pick_async(host=host))
        await asyncio.sleep(0)  # let the picker swap in
        assert host.layout is picker.app.layout
        assert host.key_bindings is picker.app.key_bindings
        assert host.style is picker.app.style
        # The picker's key bindings call app.exit(), which resolves our future.
        picker._exit("beta")
        return await task

    assert asyncio.run(scenario()) == "beta"
    assert host.layout is saved_layout
    assert host.key_bindings is saved_keys
    assert host.style is saved_style
    assert picker.app.future is None
    assert picker._host is None


def test_toggle_is_a_no_op_without_multi():
    """单选模式不响应多选切换，回车行为保持不变。"""
    picker = Picker(["a", "b"])
    picker._toggle(1)
    assert picker.selected == {}
    assert picker._accept_result() == "a"


def test_multi_toggle_and_untoggle():
    picker = Picker(["a", "b"], multi=True)
    picker._toggle(0)
    assert list(picker.selected) == ["a"]
    picker._toggle(0)
    assert list(picker.selected) == []


def test_multi_tab_toggles_and_moves_down():
    """fzf 的 Tab：切换选中当前项并下移指针；Shift-Tab 切换并上移。"""
    picker = Picker(["a", "b", "c"], multi=True)
    picker._toggle(+1)  # toggle "a", move to "b"
    picker._toggle(+1)  # toggle "b", move to "c"
    assert list(picker.selected) == ["a", "b"]
    assert picker.pointer == 2
    picker._toggle(-1)  # toggle "c" (now selected), move back to "b"
    assert list(picker.selected) == ["a", "b", "c"]
    assert picker.pointer == 1
    picker._toggle(-1)  # untoggle "b", move back to "a"
    assert list(picker.selected) == ["a", "c"]
    assert picker.pointer == 0


def test_multi_bindings_exist_only_in_multi_mode():
    multi_picker = Picker(["a"], multi=True)
    single_picker = Picker(["a"])
    # prompt_toolkit 把 Tab 解析为 c-i（ControlI）
    assert multi_picker.app.key_bindings.get_bindings_for_keys(("c-i",))
    assert multi_picker.app.key_bindings.get_bindings_for_keys(("s-tab",))
    assert not single_picker.app.key_bindings.get_bindings_for_keys(("tab",))


def test_multi_marks_selected_items_in_rendering():
    """已选项（非当前行）用 * 标记 + selected 样式；当前行仍是 > 。"""
    picker = Picker(["apple", "banana"], multi=True)
    picker._toggle(1)  # select "apple", pointer moves to "banana"
    lines = picker._render_results()
    assert lines.count(("class:selected class:pointer", "* ")) == 1
    assert ("class:current class:pointer", "> ") in lines
    # 当前行优先于已选标记：不重复打 *
    assert ("class:selected class:pointer", "* ") not in lines[lines.index(("class:current class:pointer", "> ")) :]


def test_multi_current_selected_row_keeps_pointer_in_yellow():
    """当前行已选中时不换成 * ，而是 > 用 selected 颜色，和普通当前行区分。"""
    picker = Picker(["apple", "banana"], multi=True)
    picker._toggle(0)  # select "apple" without moving
    lines = picker._render_results()
    assert ("class:selected class:pointer", "> ") in lines
    assert ("class:selected class:pointer", "* ") not in lines


def test_multi_selection_survives_query_change():
    """像 fzf 一样，修改查询不清空已选项。"""
    picker = Picker(["apple", "apricot", "banana"], multi=True)
    picker._toggle(1)
    picker.query_buffer.text = "banana"
    assert list(picker.selected) == ["apple"]


def test_multi_accept_result():
    """回车：有已选返回全部（按切换顺序），无已选回退当前项，空结果视为取消。"""
    picker = Picker(["a", "b", "c"], multi=True)
    picker._toggle(+1)  # select "a"
    picker._move(1)  # skip "b"
    picker._toggle(0)  # select "c"
    assert picker._accept_result() == ["a", "c"]

    fallback = Picker(["a", "b"], multi=True)
    fallback._move(1)
    assert fallback._accept_result() == ["b"]

    empty = Picker(["a", "b"], multi=True, query="zzz")
    assert empty._accept_result() is None


def test_pick_async_without_host_runs_its_own_app(monkeypatch):
    import asyncio

    picker = Picker(["alpha"])

    async def fake_run_async():
        return "alpha"

    monkeypatch.setattr(picker.app, "run_async", fake_run_async)
    assert asyncio.run(picker.pick_async()) == "alpha"
