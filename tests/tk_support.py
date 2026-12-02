"""Skip GUI tests only if Tk itself cannot open, including on native Windows."""
from functools import lru_cache
import os
import unittest


@lru_cache(maxsize=1)
def _unavailable_reason():
    try:
        import tkinter
    except ImportError as exc:
        return str(exc)
    try:
        root = tkinter.Tk()
        root.withdraw()
        root.update_idletasks()
        root.destroy()
    except tkinter.TclError as exc:
        return str(exc)
    return ''


def requires_tk(case):
    reason = _unavailable_reason()
    if reason and os.environ.get('GURPS_REQUIRE_TK') == '1':
        raise RuntimeError(f'GUI tests required but Tk is unavailable: {reason}')
    return unittest.skipIf(bool(reason), f'Tk unavailable: {reason}')(case)


def set_test_dpi(case, root, dpi):
    """Apply DPI for this test only; scaling can be shared across Tk roots on X11."""
    original = root.tk.call('tk', 'scaling')
    case.addCleanup(root.tk.call, 'tk', 'scaling', original)
    root.tk.call('tk', 'scaling', dpi / 72)


def size_test_window(window, width, height):
    """Exercise wide/narrow layouts without placing the window beyond a CI desktop."""
    max_w, max_h = window.maxsize()
    min_w, min_h = window.minsize()
    w = max(min_w, min(width, max_w, window.winfo_screenwidth() - 16))
    h = max(min_h, min(height, max_h, window.winfo_screenheight() - 64))
    window.geometry(f'{w}x{h}+0+0')
    window.update()


def assert_visible_target(case, button):
    """Hit-test the actual mapped Tk hierarchy, not unrelated desktop windows.

    Windows' global winfo_containing can return None on unattended runners.
    Checking only ismapped would also accept buttons clipped by a scrolled
    viewport. Walk the rendered child rectangles in Tk stacking order so a
    clipped, covered or unmapped control still fails.
    """
    root = button.winfo_toplevel()
    root.update()
    case.assertTrue(button.winfo_viewable(), f'unmapped: {button}')
    x = button.winfo_rootx() + button.winfo_width() // 2
    y = button.winfo_rooty() + button.winfo_height() // 2

    def contains(widget):
        dx, dy = x - widget.winfo_rootx(), y - widget.winfo_rooty()
        return 0 <= dx < widget.winfo_width() and 0 <= dy < widget.winfo_height()

    case.assertTrue(contains(root), f'{button} center {(x, y)} outside {root.winfo_geometry()}')
    hit = root
    while hit is not button:
        child = next((w for w in reversed(hit.winfo_children())
                      if w.winfo_toplevel() == root and w.winfo_viewable() and contains(w)), None)
        if child is None:
            break
        hit = child
    case.assertIs(hit, button, f'point={(x, y)}, root={root.winfo_geometry()}, button={button.winfo_geometry()}')


def assert_reachable_button(case, layout, button):
    button.update()
    layout.reveal(button)
    assert_visible_target(case, button)
    case.assertFalse(button.instate(['disabled']), f'disabled: {button}')


def assert_workbench_reflow(case, layout, *, wide=None):
    """Check the rendered arrangement, including when the desktop caps a resize."""
    canvas = layout.canvas
    case.assertTrue(canvas.winfo_viewable())
    width = canvas.winfo_width()
    if wide is None:
        wide = width >= layout.WIDE
    case.assertEqual(layout.wide, wide, f'viewport={width}px, breakpoint={layout.WIDE}px')
    case.assertEqual(layout.winfo_width(), width)
    case.assertEqual(canvas.xview(), (0.0, 1.0))
    if wide:
        case.assertEqual(layout.inputs.grid_info()['row'], layout.result.grid_info()['row'])
        case.assertGreater(layout.result.winfo_rootx(), layout.inputs.winfo_rootx())
    else:
        case.assertGreater(layout.result.grid_info()['row'], layout.inputs.grid_info()['row'])
        case.assertGreater(layout.result.winfo_rooty(), layout.inputs.winfo_rooty())
