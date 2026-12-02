import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from calculators.injury import ArmorRecord
from calculators.melee_combat import MeleeDamageMode, MeleeWeaponRecord
from tests.tk_support import requires_tk
from utils.combat_catalog import (
    ARMOR_CATALOG_SCHEMA,
    MELEE_CATALOG_SCHEMA,
    STYLE_CATALOG_SCHEMA,
    TECHNIQUE_CATALOG_SCHEMA,
    ArmorCatalog,
    MeleeWeaponCatalog,
    StyleCatalog,
    TechniqueCatalog,
)


class CombatCatalogTests(unittest.TestCase):
    def test_embedded_catalogs_are_broad_unique_and_referenced(self):
        melee = MeleeWeaponCatalog(load_user=False).weapons
        armor = ArmorCatalog(load_user=False).armor
        techniques = TechniqueCatalog(load_user=False).techniques
        styles = StyleCatalog(load_user=False).styles
        self.assertGreaterEqual(len(melee), 350)
        self.assertGreaterEqual(len(armor), 290)
        self.assertGreaterEqual(len(techniques), 110)
        self.assertGreaterEqual(len(styles), 100)
        self.assertEqual(len({item.identifier for item in melee}), len(melee))
        self.assertEqual(len({item.identifier for item in armor}), len(armor))
        self.assertEqual(len({item.identifier for item in techniques}), len(techniques))
        self.assertEqual(len({item.identifier for item in styles}), len(styles))
        self.assertEqual({item.source for item in melee}, {
            "Basic Set", "Martial Arts", "Low-Tech", "High-Tech", "Ultra-Tech"
        })
        self.assertEqual({item.source for item in armor}, {
            "Basic Set", "Martial Arts", "Low-Tech", "High-Tech", "Ultra-Tech"
        })
        for collection in (melee, armor, techniques, styles):
            self.assertTrue(all(item.page and item.source and item.name for item in collection))

    def test_searches_cover_public_filters_and_specialized_sources_sort_first(self):
        melee = MeleeWeaponCatalog(load_user=False)
        results = melee.search("Axe")
        self.assertTrue(results)
        same_name = [item for item in results if item.name == "Axe"]
        self.assertNotEqual(same_name[0].source, "Basic Set")
        self.assertTrue(melee.search(source="Ultra-Tech"))
        self.assertTrue(melee.search(skill="Broadsword"))
        armor = ArmorCatalog(load_user=False)
        self.assertTrue(armor.search(location="arm", armor_type="flexible"))
        techniques = TechniqueCatalog(load_user=False)
        self.assertTrue(techniques.search(prerequisite="Karate", profile="realistic"))
        self.assertFalse(any(item.silly for item in techniques.search(profile="cinematic")))
        styles = StyleCatalog(load_user=False)
        self.assertTrue(styles.search(skill="Judo"))
        self.assertTrue(styles.search(technique="Arm Lock"))
        self.assertEqual(styles.search(profile="basic"), [])

    def test_custom_presets_use_user_files_and_public_schemas(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            melee_path = root / "melee.json"
            melee = MeleeWeaponCatalog(user_path=melee_path, load_user=False)
            melee.save_custom(MeleeWeaponRecord(
                "temporary", "User", "-", "Test Blade", "3", "Sword", ["Broadsword"],
                [MeleeDamageMode("sw", "cut", ["1"])],
            ))
            self.assertTrue(melee_path.exists())
            self.assertEqual(json.loads(melee_path.read_text())["schema"], MELEE_CATALOG_SCHEMA)
            armor_path = root / "armor.json"
            armor = ArmorCatalog(user_path=armor_path, load_user=False)
            armor.save_custom(ArmorRecord("temporary", "User", "-", "Test Armor", dr=3))
            self.assertEqual(json.loads(armor_path.read_text())["schema"], ARMOR_CATALOG_SCHEMA)

    def test_invalid_json_and_each_schema_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.json"
            path.write_text("{}", encoding="utf-8")
            for cls in (MeleeWeaponCatalog, ArmorCatalog, TechniqueCatalog, StyleCatalog):
                with self.subTest(cls=cls.__name__):
                    catalog = cls(user_path=Path(folder) / "local.json")
                    with self.assertRaisesRegex(ValueError, "invalid_catalog_schema"):
                        catalog.import_file(path)  # Imports fail without altering the supplied file.
                    self.assertEqual(path.read_text(encoding="utf-8"), "{}")
        self.assertEqual(TECHNIQUE_CATALOG_SCHEMA, "gurps-calculadora.technique-catalog.v1")
        self.assertEqual(STYLE_CATALOG_SCHEMA, "gurps-calculadora.style-catalog.v1")

    def test_custom_catalog_recovers_truncation_and_bad_record_types_without_data_loss(self):
        for cls, bad in ((MeleeWeaponCatalog, {"damage_modes": []}),
                         (ArmorCatalog, {"locations": 5}), (TechniqueCatalog, {"page": []}),
                         (StyleCatalog, {"required_skills": [None]})):
            with self.subTest(cls=cls.__name__), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "catalog.json"
                truncated = b'{"part":'
                path.write_bytes(truncated)
                first = cls(user_path=path)
                self.assertTrue(first.search())
                self.assertEqual(first.load_warning.read_bytes(), truncated)
                self.assertFalse(path.exists())
                rec = first.builtin[0].to_dict()
                invalid = json.dumps({"schema": first.schema, first.key: [{**rec, **bad}]}).encode()
                path.write_bytes(invalid)
                second = cls(user_path=path)
                self.assertTrue(second.builtin)
                self.assertEqual(second.custom, [])
                self.assertEqual(second.load_warning.read_bytes(), invalid)
                self.assertEqual(first.load_warning.read_bytes(), truncated)
                self.assertNotEqual(first.load_warning, second.load_warning)
                second.save_custom(second.builtin[0])
                self.assertFalse(second.builtin[0].identifier.startswith("custom."))
                reloaded = cls(user_path=path)
                self.assertIsNone(reloaded.load_warning)
                self.assertEqual(reloaded.custom, second.custom)
                self.assertEqual(second.load_warning.read_bytes(), invalid)

    def test_cannot_write_unreadable_catalog_or_replace_original_after_failed_quarantine(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'armor.json'
            path.mkdir()  # Non-regular path: a real read error even as root / on Windows.
            catalog = ArmorCatalog(user_path=path)
            self.assertEqual(catalog.load_warning, path)
            self.assertTrue(catalog.armor)
            with self.assertRaises(PermissionError):
                catalog.save_custom(catalog.builtin[0])
            self.assertTrue(path.is_dir())
            path.rmdir()
            path.write_bytes(b'{')
            with patch('utils.combat_catalog.quarantine_json', side_effect=PermissionError):
                catalog = ArmorCatalog(user_path=path)
            imported = Path(folder) / 'import.json'
            catalog.export_file(imported, [catalog.builtin[0]])
            with self.assertRaises(PermissionError):
                catalog.import_file(imported)
            with self.assertRaises(PermissionError):
                catalog.export_file(path)
            self.assertEqual(catalog.custom, [])
            self.assertEqual(path.read_bytes(), b'{')


@requires_tk
class CombatCatalogStartupTests(unittest.TestCase):
    def test_both_languages_show_the_preserved_files_and_builtin_choices(self):
        from tkinter import ttk
        from main import GURPSCalculator
        from utils.gui_form_state import descendants
        from utils.i18n import t

        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'GURPS_CALCULADORA_DATA_DIR': folder}))
        names = ('melee_weapons', 'techniques', 'styles', 'armor')
        for name in names:
            (Path(folder) / (name + '.json')).write_bytes(b'{"unfinished":')
        app = GURPSCalculator()
        self.addCleanup(app.root.destroy)
        for lang in ('pt_BR', 'en_US'):
            app._change_language(lang)
            for tab, catalogs in ((6, (app.melee_weapon_catalog, app.technique_catalog, app.style_catalog)),
                                  (7, (app.armor_catalog,))):
                app.choose_tool(tab)
                app.root.update()
                panel = app.root.nametowidget(app.notebook.select())
                visible = {w.cget('text') for w in descendants(panel)
                           if isinstance(w, ttk.Label) and w.winfo_viewable()}
                for catalog in catalogs:
                    self.assertTrue(catalog.search())
                    self.assertEqual(catalog.load_warning.read_bytes(), b'{"unfinished":')
                    self.assertIn(t('local_data_warning', path=catalog.load_warning), visible)


if __name__ == "__main__":
    unittest.main()
