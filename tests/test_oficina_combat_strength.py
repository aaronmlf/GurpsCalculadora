"""Rendering regressions for the combat forms and the reported Strength layout."""
from pathlib import Path
from tempfile import TemporaryDirectory
from tkinter import ttk
import unittest
from unittest.mock import patch

from tests.tk_support import (assert_reachable_button, assert_workbench_reflow, requires_tk,
                              set_test_dpi, size_test_window)
from utils.gui_form_state import descendants
from utils.i18n import t


@requires_tk
class CombatStrengthGeometryTests(unittest.TestCase):
    def setUp(self):
        from main import GURPSCalculator

        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch('main.application_data_dir', return_value=Path(directory)))
        self.app = GURPSCalculator()
        self.addCleanup(self.app.root.destroy)
        self.errors = []
        self.app.root.report_callback_exception = lambda _, error, __: self.errors.append(error)
        self.addCleanup(lambda: self.assertEqual(self.errors, []))

    def button(self, pane, key):
        return next(w for w in descendants(pane)
                    if isinstance(w, ttk.Button) and w.cget('text') == t(key))

    def assert_accessible(self, layout, button):
        assert_reachable_button(self, layout, button)
        self.assertLessEqual(button.winfo_reqwidth(), button.winfo_width())

    def test_melee_and_injury_have_reachable_actions_and_wheel_scrolling(self):
        app = self.app
        set_test_dpi(self, app.root, 120)
        app.ui_preferences['font_size'] = 18
        for language in ('pt_BR', 'en_US'):
            app._change_language(language)
            for index, box, actions in (
                (6, app.melee_result_text, ('common_search', 'melee_resolve', 'grapple_resolve')),
                (7, app.injury_result_text, ('common_search', 'injury_equip_armor', 'injury_resolve_checks')),
            ):
                with self.subTest(language=language, tab=index):
                    app.choose_tool(index)
                    app.root.geometry('800x600')
                    app.root.update()
                    layout = box.oficina_layout
                    assert_workbench_reflow(self, layout, wide=False)
                    if index == 6:
                        toggle = next(w for w in descendants(layout.inputs) if isinstance(w, ttk.Button)
                                      and t('grapple_section') in ' '.join(w.cget('text').split()))
                        self.assert_accessible(layout, toggle)
                        if toggle.cget('text').startswith('▸'):
                            toggle.invoke()
                        app.root.update()
                    layout.canvas.yview_moveto(0)
                    label = next(w for w in descendants(layout.header) if isinstance(w, ttk.Label))
                    label.event_generate('<MouseWheel>', delta=-120)
                    app.root.update()
                    self.assertGreater(layout.canvas.yview()[0], 0)
                    for key in actions:
                        self.assert_accessible(layout, self.button(layout.inputs, key))

    def test_strength_strike_cost_validity_and_optional_collision_hp(self):
        app = self.app
        for lang in ('pt_BR', 'en_US'):
            app._change_language(lang)
            app.choose_tool(9)
            pane = app.strength_result_text.oficina_layout.inputs
            calc = self.button(pane, 'common_calculate')
            app.strength_task.set('striking')
            app.strength_mighty.set(True)
            for fp, allowed in (('10', True), ('0', False)):
                app.strength_fp.set(fp)
                calc.invoke()
                app.root.update()
                text = app.strength_result_text.get('1.0', 'end-1c')
                self.assertIn(t('strength_fp_cost', value=1), text)
                self.assertIn(t('strength_valid', value=t('common_yes' if allowed else 'common_no')), text)
                self.assertIn(t('strength_fp_cost', value=1) if allowed else t('engine_error_insufficient_fp'),
                              app.strength_result_text.summary_label.cget('text'))
            app.strength_task.set('collision')
            app.strength_st.set('20')
            hp = next(w for w in descendants(pane) if isinstance(w, ttk.Entry) and
                      str(w.cget('textvariable')) == str(app.strength_hp))
            for override, expected in (('',20), ('24',24)):
                app.strength_hp.set(override)
                calc.invoke()
                app.root.update()
                self.assertTrue(hp.winfo_ismapped())
                text = app.strength_result_text.get('1.0', 'end-1c')
                self.assertIn(t('strength_collision_result', value=expected), text)
                self.assertNotIn('Swing', text)
            app.strength_hp.set('unusable')
            app.strength_task.set('pull')
            app.strength_st.set('10')
            calc.invoke()
            app.root.update()
            self.assertFalse(hp.winfo_ismapped())
            self.assertIn(t('strength_valid', value=t('common_yes')), app.strength_result_text.get('1.0', 'end-1c'))

    def test_strength_labels_keep_width_after_resize_and_attack_summary_shows_damage(self):
        app = self.app
        for language, size in (('pt_BR', 10), ('en_US', 18), ('pt_BR', 18)):
            with self.subTest(language=language, font=size):
                app.ui_preferences['font_size'] = size
                app._change_language(language)
                app.choose_tool(9)
                layout = app.strength_result_text.oficina_layout
                for width, height in ((1520, 920), (800, 600), (1520, 920)):
                    size_test_window(app.root, width, height)
                    label = next(w for w in descendants(layout.inputs)
                                 if isinstance(w, ttk.Label) and w.cget('text') == t('strength_lifting_st'))
                    self.assertGreaterEqual(label.winfo_width(), 100)
                    self.assertGreaterEqual(int(label.cget('wraplength')), 100)
                    self.assert_accessible(layout, self.button(layout.inputs, 'common_calculate'))
                app.strength_task.set('striking')
                app.strength_st.set('27')
                app.strength_all_out.set(True)
                self.button(layout.inputs, 'common_calculate').invoke()
                app.root.update()
                self.assertIn(t('strength_damage_result', original='5d+1', final='5d+6'),
                              app.strength_result_text.oficina_highlights)


@requires_tk
class FlowButtonGeometryTests(unittest.TestCase):
    def test_long_caption_wraps_inside_one_row_then_regains_its_original_style(self):
        import tkinter as tk
        from utils.ranged_layout import flow_buttons

        root = tk.Tk()
        self.addCleanup(root.destroy)
        set_test_dpi(self, root, 120)
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('Primary.TButton', font=('Arial', 18), width=0)
        root.geometry('720x300+0+0')
        toolbar = ttk.Frame(root)
        toolbar.place(x=0, y=0, width=650, height=240)
        caption = 'Resolver agarramento'
        button = ttk.Button(toolbar, text=caption, style='Primary.TButton')
        flow_buttons(toolbar, [button])
        root.update()
        single_line_height = button.winfo_height()
        required = button.winfo_reqwidth()
        toolbar.place_configure(width=required - 30)
        root.update()
        self.assertEqual(button.cget('text'), caption)
        self.assertLessEqual(button.winfo_reqwidth(), button.winfo_width())
        self.assertGreater(button.winfo_height(), single_line_height)
        toolbar.place_configure(width=required + 30)
        root.update()
        self.assertEqual(button.cget('style'), 'Primary.TButton')
        self.assertEqual(button.winfo_height(), single_line_height)
