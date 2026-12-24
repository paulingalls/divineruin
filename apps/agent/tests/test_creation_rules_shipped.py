import pytest

from creation_rules import infer_culture

# Checks the authored cultures selected by ancestry, archetype, and patron.
pytestmark = pytest.mark.pack_acceptance


class TestCultureInference:
    def test_elari_arcane_veythar(self):
        cultures = infer_culture("elari", "mage", "veythar")
        assert "aelindran_diaspora" in cultures[:2]

    def test_draethar_martial_kaelen(self):
        cultures = infer_culture("draethar", "warrior", "kaelen")
        assert "dravik_clans" in cultures[:2]

    def test_korath_any_kindra(self):
        cultures = infer_culture("korath", "artificer", "kindra")
        assert "keldaran_holds" in cultures[:2]

    def test_fennick_shadow_syrath(self):
        cultures = infer_culture("fennick", "rogue", "syrath")
        assert "marsh_kindred" in cultures[:2]

    def test_divine_class_orenthel(self):
        cultures = infer_culture("human", "cleric", "orenthel")
        assert "dawnsworn" in cultures[:2]

    def test_primal_thyra(self):
        cultures = infer_culture("elari", "druid", "thyra")
        assert "thornwardens" in cultures[:2]

    def test_thessyn_nythera(self):
        cultures = infer_culture("thessyn", "beastmaster", "nythera")
        assert "tidecallers" in cultures[:2]
