import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = (ROOT / "templates" / "index.html").read_text()
APP = (ROOT / "app.py").read_text()


class UIContractTests(unittest.TestCase):
    def test_ui_is_english_for_main_controls(self):
        self.assertIn("Set frequency", INDEX)
        self.assertIn("Custom mode", INDEX)
        self.assertIn("Audio and receiver", INDEX)
        self.assertIn("TX control", INDEX)
        self.assertNotIn("VAARA", INDEX)
        self.assertNotIn("Aseta taajuus", INDEX)

    def test_custom_frequency_and_mode_controls_exist(self):
        self.assertIn('id="freq-input"', INDEX)
        self.assertIn('id="custom-mode"', INDEX)
        self.assertIn('id="set-mode-btn"', INDEX)
        for mode in ["LSB", "USB", "CW", "AM", "FM", "DATA"]:
            self.assertIn(f'<option value="{mode}">', INDEX)

    def test_tx_power_control_exists_without_transmit_requirement(self):
        self.assertIn('id="tx-power"', INDEX)
        self.assertIn('id="tx-power-val"', INDEX)
        self.assertIn('set_tx_power', APP)
        self.assertIn('get_tx_power', APP)
        self.assertIn('def set_rf_power', APP)

    def test_frequency_preset_buttons_are_not_hardcoded_quick_choices(self):
        self.assertNotIn('class="freq-preset"', INDEX)
        self.assertNotIn('quick-freqs', INDEX)


if __name__ == "__main__":
    unittest.main()
