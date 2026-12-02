import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from dataclasses import replace
from calculators.vehicles import VehicleRecord, SpacecraftRecord, VehicleState, VehicleSession, VehicleEngine, VehicleMovementInput


class VehicleSessionTests(unittest.TestCase):
    def test_apply_save_reload_and_undo_history(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'session.json'
            state = VehicleState(SpacecraftRecord('ship', 'Ship', 'Custom', '-', acceleration_g=1, delta_v_mps=100))
            session = VehicleSession({}, autosave_path=path)
            initial = session.snapshot()
            result = VehicleEngine().calculate_movement(VehicleMovementInput(state, environment='space'))
            session.apply_movement('ship', result, state, initial)
            loaded = VehicleSession.load_or_new(path)
            self.assertEqual(session.snapshot(), loaded.snapshot())
            self.assertIsInstance(loaded.vehicles['ship'].record, SpacecraftRecord)
            self.assertTrue(session.undo())
            self.assertEqual(session.snapshot(), initial)
            self.assertEqual(VehicleSession.load_or_new(path).snapshot(), initial)

    def test_save_failure_preserves_memory_and_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'session.json'
            state = VehicleState(VehicleRecord('v', 'V', 'Custom', '-'))
            session = VehicleSession({'v': state}, autosave_path=path)
            session.save()
            before, disk = session.snapshot(), path.read_bytes()
            result = VehicleEngine().calculate_movement(VehicleMovementInput(state))
            with patch('utils.editor_records.os.replace', side_effect=OSError('disk')):
                with self.assertRaises(OSError): session.apply_movement('v', result)
            self.assertEqual(session.snapshot(), before)
            self.assertEqual(path.read_bytes(), disk)
            self.assertFalse(session.undo())

    def test_stale_and_invalid_results_are_rejected(self):
        state = VehicleState(VehicleRecord('v', 'V', 'Custom', '-'))
        session = VehicleSession({'v': state})
        result = VehicleEngine().calculate_movement(VehicleMovementInput(state))
        before = session.snapshot()
        for invalid in (replace(result, final_speed=float('nan')), replace(result, fuel_used=1)):
            with self.assertRaises(ValueError): session.apply_movement('v', invalid)
        self.assertEqual(session.snapshot(), before)
        session.apply_movement('v', result)
        with self.assertRaises(ValueError): session.apply_movement('v', result, expected_snapshot=before)

    def test_corruption_is_preserved(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'session.json'
            path.write_text('{broken', encoding='utf-8')
            session = VehicleSession.load_or_new(path)
            self.assertEqual(session.vehicles, {})
            self.assertEqual(session.recovered_file.read_text(encoding='utf-8'), '{broken')

    def test_fractional_seconds_are_not_discarded(self):
        state = VehicleState(VehicleRecord('v', 'V', 'Custom', '-'))
        session = VehicleSession({'v': state})
        result = VehicleEngine().calculate_movement(VehicleMovementInput(state, duration_seconds=.5))
        session.apply_movement('v', result)
        self.assertEqual(session.elapsed_seconds, .5)

    def test_split_movements_preserve_resources_velocity_and_time(self):
        for record, env in (
            (VehicleRecord('car', 'Car', 'Custom', '-', fuel_hours=1, move_acceleration=.12345), 'road'),
            (SpacecraftRecord('ship', 'Ship', 'Custom', '-', acceleration_g=.5, delta_v_mps=3.5), 'space'),
        ):
            def move(times):
                session = VehicleSession({})
                for seconds in times:
                    state = session.state_for(record)
                    result = VehicleEngine().calculate_movement(VehicleMovementInput(state, seconds, environment=env))
                    session.apply_movement(record.identifier, result, state)
                return session.vehicles[record.identifier], session.elapsed_seconds
            split, t1 = move([.004] * 10)
            whole, t2 = move([.04])
            self.assertAlmostEqual(t1, t2, places=12)
            for name in ('speed_yards_per_second', 'fuel_remaining', 'delta_v_remaining_mps'):
                if getattr(whole, name) is not None:
                    self.assertAlmostEqual(getattr(split, name), getattr(whole, name), places=12)

    def test_preview_and_commit_agree_at_small_remaining_fuel(self):
        vehicle = VehicleRecord('car', 'Car', 'Custom', '-', fuel_hours=1)
        state = VehicleState(vehicle, fuel_remaining=.00028)
        result = VehicleEngine().calculate_movement(VehicleMovementInput(state, duration_seconds=1))
        self.assertTrue(result.valid, result.errors)
        session = VehicleSession({})
        session.apply_movement('car', result, state)
        self.assertAlmostEqual(session.vehicles['car'].fuel_remaining, .00028 - 1/3600, places=15)
