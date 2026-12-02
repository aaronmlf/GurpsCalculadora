"""Nine independent rule/precision regressions documented in the ajustes.1 audit."""
import unittest
from calculators.contests import quick_contest
from calculators.injury import ArmorLoadout, CombatantState, DamagePacket, InjuryEngine, InjuryInput
from calculators.knockback import KnockbackCalculator
from calculators.strength import StrengthCalculationInput, StrengthEngine
from calculators.magic import CastingInput, SpellcastingEngine
from calculators.vehicles import VehicleEngine, VehicleMovementInput, VehicleRecord, VehicleSession
from utils.rules_catalog import ExtendedRulesCatalog


class Contraprovas(unittest.TestCase):
    @staticmethod
    def trauma(injury, rd=0, divisor=1):
        target=CombatantState(identifier='f',name='Ficha',ht=12,current_hp=10,max_hp=10,
                              armor=ArmorLoadout(natural_dr=rd))
        return InjuryInput(DamagePacket(injury,'cr',armor_divisor=divisor),target)

    def test_dr_5_divisor_2(self):
        self.assertEqual(InjuryEngine().calculate(self.trauma(8,5,2)).effective_dr,2)

    def test_falha_de_um_nao_e_morte_imediata(self):
        r=InjuryEngine().resolve(self.trauma(20),death_rolls=[13],knockdown_roll=3,consciousness_roll=3)
        self.assertIsNot(r.state_delta.set_dead,True)

    def test_consciencia_em_menos_um_multiplo_de_hp(self):
        r=InjuryEngine().calculate(self.trauma(20))
        # Também é aceitável adiar o teste até a ação do personagem.
        self.assertFalse(any(c['kind']=='consciousness' and c['target']!=11 for c in r.checks))

    def test_disputa_sucesso_derrota_falha_automatica(self):
        self.assertEqual(quick_contest(20,12,17,10).winner,'defender')

    def test_equilibrio_18_falha(self):
        self.assertFalse(KnockbackCalculator().calculate_knockback_roll(1,20,18)['success'])

    def test_puxar_quinze_cargas_basicas(self):
        self.assertEqual(StrengthEngine().calculate(StrengthCalculationInput(task='pull')).capacity_lb,300)

    @staticmethod
    def spell(identifier):
        return next(s for s in ExtendedRulesCatalog().records('spells') if s.identifier==identifier)

    def test_command_exige_resistencia(self):
        self.assertTrue(self.spell('spell.command').requires_resistance)

    def test_light_nh_9_em_um_segundo_nao(self):
        self.assertEqual(SpellcastingEngine().calculate(CastingInput(self.spell('spell.light'),skill=9)).casting_time_seconds,2)

    def test_fracionar_tempo_preserva_combustivel(self):
        engine=VehicleEngine()
        record=VehicleRecord('car','Teste','Custom','-',fuel_hours=1)
        def remaining(intervals):
            s=VehicleSession({})
            for seconds in intervals:
                st=s.state_for(record)
                res=engine.calculate_movement(VehicleMovementInput(st,duration_seconds=seconds))
                s.apply_movement('car',res,st)
            return s.vehicles['car'].fuel_remaining
        self.assertAlmostEqual(remaining([.1]*10),remaining([1]),places=8)

if __name__=='__main__':unittest.main()
