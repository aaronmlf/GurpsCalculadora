from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from calculators.injury import StateDelta
from calculators.injury import CombatantState, DamagePacket
from tests.tk_support import requires_tk
from utils.gui_hub import session_window
from utils.i18n import t
from utils.ranged_handoff import RangedHitDraft


@requires_tk
class TableWorkflowGuiTests(unittest.TestCase):
    def setUp(self):
        from main import GURPSCalculator
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        patcher = patch.dict("os.environ", {"GURPS_CALCULADORA_DATA_DIR": folder.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = GURPSCalculator()
        self.addCleanup(self._close)
        self.app.root.update()

    def _close(self):
        for form in self.app._form_states:
            form.close()
        for binding in self.app._unit_bindings:
            binding.close()
        self.app.root.destroy()

    def _sheet(self, name, identifier, hp=15, current_hp=13, speed=6):
        fields = dict(st=13, dx=12, iq=11, ht=12, basic_speed=speed, hp=hp, fp=12, er_magic=5)
        current = dict(hp=current_hp, fp=9, er_magic=4)
        document = {"version": 5, "id": identifier, "profile": {"name": name},
                    "settings": {"attributes": [{"id": "er_magic", "type": "pool",
                                                  "name": "ER", "full_name": "Energy Reserve (Magic)"}]},
                    "attributes": [{"attr_id": key, "calc": dict(value=value, **(
                        {"current": current[key]} if key in current else {}))}
                                   for key, value in fields.items()]}
        path = self.folder / (identifier + ".gcs")
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def test_conflicting_ids_are_not_imported_until_selected_explicitly(self):
        window = session_window(self.app)
        first = self._sheet("One", "fixture-id", speed=5)
        copy = first.with_name("copy.gcs")
        data = json.loads(first.read_text(encoding='utf-8'))
        data['profile']['name'] = 'Two'
        copy.write_text(json.dumps(data), encoding='utf-8')
        with patch('utils.combat_prep_ui.messagebox.showwarning') as warning:
            report = window.import_paths((first, copy))
            self.assertEqual([r.error for r in report], ['encounter_import_conflict'] * 2)
            self.assertFalse(self.app.combat_library.imported)
            warning.assert_called_once()
            window.import_paths((first,))
            with patch('utils.combat_prep_ui.messagebox.askyesno', return_value=False):
                self.assertEqual(window.import_paths((copy,))[0].error, 'encounter_import_kept')
            self.assertEqual(self.app.combat_library.imported['fixture-id'].name, 'One')
            with patch('utils.combat_prep_ui.messagebox.askyesno', return_value=True):
                self.assertIsNone(window.import_paths((copy,))[0].error)
            self.assertEqual(self.app.combat_library.imported['fixture-id'].name, 'Two')

    def test_import_roster_edit_encounter_and_reopen_without_rewriting_sheets(self):
        app = self.app
        app.choose_tool("home")
        window = session_window(app)
        paths = (self._sheet("Batedor", "fixture-a", speed=6),
                 self._sheet("Guarda", "fixture-b", speed=5))
        original = {path: path.read_bytes() for path in paths}
        window.import_paths(paths)
        self.assertEqual(len(app.combat_library.imported), 2)
        self.assertEqual(app.combat_session.combatants["combatant_a"].max_hp, 10)
        window.copies.set("2")
        ids = window._add_selected()
        self.assertEqual(len(ids), 4)
        self.assertEqual(len(app.combat_session.combatants), 4)
        scouts = [key for key in ids if app.combat_session.combatants[key].name == "Batedor"]
        guards = [key for key in ids if app.combat_session.combatants[key].name == "Guarda"]
        self.assertEqual(len(scouts), 2)
        app._select_encounter_role("target", scouts[0])
        self.assertEqual(app.melee_target_hp.get(), "13")
        self.assertEqual(app.melee_defense_score.get(), "")
        with self.assertRaises(ValueError) as error:
            app._session_defense(app.combat_session.combatants[scouts[0]])
        self.assertIn(t("melee_defense_dodge"), str(error.exception))
        editor = window.edit_resources(scouts[0])
        editor.current_hp.set("7")
        editor.current_fp.set("6")
        editor.currents["er_magic"].set("1")
        editor.apply_changes()
        injured = app.combat_session.combatants[scouts[0]]
        self.assertEqual((injured.current_hp, injured.current_fp, injured.resource_pools["er_magic"]["current"]),
                         (7, 6, 1))
        self.assertEqual(app.combat_session.combatants[scouts[1]].current_hp, 13)
        self.assertEqual(app.combat_library.imported[injured.source_id].current_hp, 13)
        app.combat_session.edit_combatant_state(guards[0], group="Vigias")
        app.combat_session.move_combatant(guards[0], 0)
        app._session_changed()
        order = app.combat_session.combatant_order.copy()
        window.session_name.set("Ponte")
        window._save_session()
        app.combat_session.apply(guards[1], scouts[0], StateDelta(hp_change=-2))
        with patch("utils.combat_prep_ui.messagebox.askyesno", return_value=True):
            window._open_session()
        self.assertEqual(app.combat_session.combatants[scouts[0]].current_hp, 7)
        self.assertEqual(app.combat_session.combatants[guards[0]].group, "Vigias")
        self.assertEqual(app.combat_session.combatant_order, order)
        self.assertTrue(Path(app.combat_session.autosave_path).is_file())
        app._select_encounter_role("actor", scouts[0])
        app._swap_encounter_roles()
        self.assertEqual(app.session_target_key, scouts[0])
        self.assertIn("Batedor", app.session_target.get())
        self.assertEqual({path: path.read_bytes() for path in paths}, original)
        app._change_language("en_US")
        self.assertFalse(window.winfo_exists())
        self.assertEqual(session_window(app).title(), "Prepare session")

    def test_hit_handoff_confirms_only_once_with_real_target(self):
        app = self.app
        app.ranged_damage.set("2d")
        app.ranged_damage_type.set("pi")
        app.ranged_armor_divisor.set("2")
        app.ranged_distance.set("2")
        app.ranged_half_damage.set("1")
        app.ranged_skill.set("16")
        app.ranged_dr.set("99")
        app.ranged_dodge.set("")
        app.combat_session.combatants[app.session_target_key].armor.natural_dr = 2
        resolve = app.ranged_calc.resolve
        with patch.object(app.ranged_calc, "resolve", side_effect=lambda attack, **opts: resolve(
            attack, attack_roll=8, damage_rolls=[8], **opts,
        )):
            app._run_ranged("resolve")
        self.assertEqual(app._ranged_drafts[1].packet.basic_damage, 4)
        app._open_ranged_draft()
        self.assertEqual(app._current_tool, 7)
        self.assertEqual(app._last_injury_result.injury, 3)
        self.assertEqual(app.combat_session.combatants[app.session_target_key].current_hp, 10)
        with patch("main.messagebox.showinfo") as notice:
            app._apply_injury_result()
            notice.assert_called_once()
        app._run_injury("resolve")
        with patch("utils.gui_hub.messagebox.askyesno", return_value=True):
            app._apply_injury_result()
        self.assertEqual(app.combat_session.combatants[app.session_target_key].current_hp, 7)
        self.assertFalse(app._ranged_drafts)
        self.assertIsNone(app._injury_ranged_draft)

    def test_map_cannot_retarget_an_already_rolled_injury_draft(self):
        app = self.app
        actor, target = app.combat_session.selected_pair()
        reserve = app.combat_session.add_combatant(CombatantState(identifier="reserve", name="Reserva"))
        model = app.combat_session.battle_map
        app.combat_session.set_battle_map(model.with_token(actor, 0, 0).with_token(target, 2, 0)
                                          .with_token(reserve, 3, 0))
        app._send_map_distance_to_ranged(actor, target, 2)
        app.ranged_damage.set("2d")
        app.ranged_damage_type.set("pi")
        app.ranged_half_damage.set("")
        app.ranged_skill.set("16")
        app.ranged_dodge.set("")
        resolve = app.ranged_calc.resolve
        with patch.object(app.ranged_calc, "resolve", side_effect=lambda attack, **opts: resolve(
            attack, attack_roll=8, damage_rolls=[4], **opts,
        )):
            app._run_ranged("resolve")
        app.root.update()
        app._open_ranged_draft()
        self.assertEqual(app._injury_ranged_draft.encounter_pair, (actor, target))
        app.choose_tool(16)
        app.battle_map_panel.select_token(reserve)
        app.battle_map_panel.set_role("target")
        app.choose_tool(7)
        self.assertIn(t("handoff_pair_changed"), app._injury_handoff_message["text"])
        with patch("main.messagebox.showerror") as error, patch("main.messagebox.showwarning") as warning:
            app._run_injury("resolve")
            error.assert_called_once_with(t("common_error_title"), t("handoff_pair_changed"))
            app._apply_injury_result()
            warning.assert_called_once_with(t("session_title"), t("handoff_pair_changed"))
        self.assertEqual([app.combat_session.combatants[key].current_hp for key in (target, reserve)], [10, 10])

        app._select_encounter_role("target", target)
        app._run_injury("resolve")
        app.root.update()
        with patch("utils.gui_hub.messagebox.askyesno", return_value=True):
            app._apply_injury_result()
        self.assertEqual([app.combat_session.combatants[key].current_hp for key in (target, reserve)], [6, 10])

    def test_ranged_ammunition_edit_and_malfunction_are_shown_in_both_languages(self):
        app = self.app
        for language in ("pt_BR", "en_US"):
            with self.subTest(language=language):
                app._change_language(language)
                app.ranged_skill.set("16")
                app.ranged_distance.set("1")
                app.ranged_rof.set("10")
                app.ranged_shots_stat.set("1+1(3i)")
                app.ranged_shots_fired.set("3")
                app._run_ranged("calculate")
                text = app.ranged_result_text
                self.assertIn(t("ranged_error_shots_exceed_capacity"), text.get("1.0", "end"))
                app.ranged_shots_fired.set("2")
                app.ranged_malf.set("15")
                with patch("calculators.ranged_combat.roll_3d6", return_value=(15, [5, 5, 5])):
                    app._run_ranged("resolve")
                self.assertIn(t("ranged_malfunction"), text.get("1.0", "end"))
                self.assertFalse(app._ranged_drafts)

    def test_localized_catalogs_powers_validation_and_vehicle_controls(self):
        app = self.app
        for language in ("pt_BR", "en_US"):
            with self.subTest(language=language):
                app._change_language(language)
                self.assertTrue(any(t("catalog_status_requires_parameters") in label for label in app._magic_map))
                self.assertTrue(any(t("catalog_status_reference_only") in label for label in app._psi_map))
                app.power_levels.set("0")
                app._run_ability()
                result = app.powers_result_text.get("1.0", "end")
                self.assertNotIn(t("summary_final_cost"), result)
                self.assertIn(t("engine_error_invalid_ability_cost"), result)
                self.assertEqual(app.social_skill.get(), "diplomacy")
                app.vehicle_combat_speed_first.set("15")
                app.vehicle_combat_speed_second.set("5")
                app.result_units.set("imperial" if language == "en_US" else "metric")
                app._change_units()
                app.vehicle_combat_panel.collision()
                result = app.vehicles_result_text.get("1.0", "end")
                self.assertIn("yd/s" if language == "en_US" else "m/s", result)
                self.assertIn("Basic Set", result)

    def test_magic_confirmation_spends_fp_and_heals_and_psi_shows_timing(self):
        app = self.app
        actor, target = app.session_actor_key, app.session_target_key
        app.combat_session.apply(actor, target, StateDelta(hp_change=-4), advance_action=False)
        app.magic_spell.set(next(label for label, spell in app._magic_map.items() if spell.identifier == "spell.minor-healing"))
        app.magic_cost_override.set("2")
        app.magic_use_session.set(True)
        with patch("calculators.magic.roll_3d6", return_value=(10, [3, 3, 4])):
            app._run_magic(True)
        self.assertEqual(app.combat_session.combatants[target].current_hp, 6)
        with patch("main.messagebox.askyesno", return_value=True):
            app._apply_supernatural("magic")
        self.assertEqual(app.combat_session.combatants[target].current_hp, 8)
        self.assertEqual(app.combat_session.combatants[actor].current_fp, 8)
        self.assertTrue(app.combat_session.undo())
        self.assertEqual(app.combat_session.combatants[target].current_hp, 6)
        app.combat_session.edit_combatant_state(actor, resource_pools={
            "er_magic": {"label": "ER (Magic)", "current": 3, "maximum": 5},
        })
        app._session_changed()
        app.magic_session_reserve.set(next(label for label, identifier in app._session_reserve_maps["magic"].items()
                                           if identifier == "er_magic"))
        with patch("calculators.magic.roll_3d6", return_value=(10, [3, 3, 4])):
            app._run_magic(True)
        app.root.update()
        with patch("main.messagebox.askyesno", return_value=True):
            app._apply_supernatural("magic")
        self.assertEqual(app.combat_session.combatants[actor].current_fp, 10)
        self.assertEqual(app.combat_session.combatants[actor].resource_pools["er_magic"]["current"], 1)
        app.power_psi.set(next(label for label, record in app._psi_map.items() if record.operational_model == "mental_surgery"))
        app.power_target_willing.set(True)
        app.power_level.set("3")
        app._run_psi(False)
        result = app.powers_result_text.get("1.0", "end")
        self.assertIn("60s", result)
        self.assertIn(t("psi_point_cost", points=33), result)

    def test_dead_caster_can_preview_but_cannot_apply_magic_or_psi_including_to_disk(self):
        app = self.app
        actor, target = app.session_actor_key, app.session_target_key
        app.combat_session.apply(target, actor, StateDelta(hp_change=-60, set_dead=True,
                                 add_conditions=["dead"]), advance_action=False)
        app.combat_session.apply(actor, target, StateDelta(hp_change=-4), advance_action=False)
        app._session_changed()
        original = app.combat_session.to_dict()
        path = app.combat_session.autosave_path
        disk = path.read_bytes()
        app.magic_spell.set(next(k for k,v in app._magic_map.items() if v.identifier == "spell.minor-healing"))
        app.magic_cost_override.set("2")
        app.magic_use_session.set(True)
        app.power_psi.set(next(k for k,v in app._psi_map.items() if v.operational_model == "mental_surgery"))
        app.power_level.set("3")
        app.power_target_willing.set(True)
        app.power_use_session.set(True)
        for prefix, run, module in (("magic", app._run_magic, "magic"), ("power", app._run_psi, "powers")):
            with self.subTest(prefix=prefix), patch("calculators." + module + ".roll_3d6", return_value=(10,[3,3,4])):
                run(True)
                app.root.update()
                self.assertIn(prefix, app._supernatural_drafts)
                with patch("main.messagebox.showwarning") as warning, patch("main.messagebox.askyesno") as confirm:
                    app._apply_supernatural(prefix)
                    warning.assert_called_once_with(t("session_title"), t("melee_error_actor_incapacitated"))
                    confirm.assert_not_called()
                self.assertEqual(app.combat_session.to_dict(), original)
                self.assertEqual(path.read_bytes(), disk)

    def test_blocked_action_omits_chance_and_bleeding_announces_auto_death_in_both_languages(self):
        from calculators.injury import WoundRecord
        app = self.app
        a, b = app.session_actor_key, app.session_target_key
        app.combat_session.apply(b, a, StateDelta(set_dead=True, add_conditions=["dead"]), advance_action=False)
        for lang in ("pt_BR", "en_US"):
            with self.subTest(lang=lang):
                app._change_language(lang)
                app.choose_tool(6)
                app._run_melee("resolve")
                text = app.melee_result_text.get("1.0", "end-1c")
                self.assertIn(t("melee_error_actor_incapacitated"), text)
                self.assertNotIn("%", text)
                self.assertIsNone(app._last_melee_result)
                app.choose_tool(7)
                actor = app.combat_session.combatants[b]
                actor.current_hp = -49
                actor.wounds = [WoundRecord("torso", 1, 1, "cut", bleeding=True)]
                with patch("calculators.combat_session.roll_3d6", return_value=(18, [6]*3)):
                    app._advance_session_time(60)
                self.assertIn(t("injury_note_automatic_death"), app.injury_result_text.get("1.0", "end"))
                self.assertTrue(app.combat_session.combatants[b].dead)
                self.assertTrue(app.combat_session.undo())

    def test_vehicle_labels_and_handoff_action_fit_at_large_font(self):
        app = self.app
        app.root.geometry("900x700")
        app.ui_preferences["font_size"] = 18
        app._oficina_options["vehicle_combat"] = True
        for language in ("pt_BR", "en_US"):
            with self.subTest(language=language):
                app._setup_theme()
                app._change_language(language)
                app.choose_tool(12)
                app.root.update()
                for label in app.vehicle_movement_labels:
                    self.assertGreater(label.winfo_width(), 95)
                    self.assertLess(label.winfo_height(), 125)
                for label in app.vehicle_combat_panel.speed_labels:
                    self.assertGreater(int(label.cget("wraplength")), 140)
                    self.assertLess(label.winfo_height(), 135)
                app._ranged_drafts = {1: RangedHitDraft(1, "A long weapon name", "basic", DamagePacket(3), True,
                                                       app.combat_session.selected_pair())}
                app._refresh_handoff_choices()
                app._open_ranged_draft()
                app.root.update()
                button = app._injury_handoff_button
                self.assertTrue(button.winfo_ismapped())
                self.assertLessEqual(button.winfo_rootx() + button.winfo_width(),
                                     app.root.winfo_rootx() + app.root.winfo_width())
                app._clear_ranged_draft()
