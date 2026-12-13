"""Run alone with VANTA_DATA_DIR pointing to a fresh scratch directory."""
import unittest
from unittest.mock import patch
from vanta_backend.native import editing
from vanta_backend.ai.clipmaster_pipeline import _choose_professional_layout


class Editing(unittest.TestCase):
    def test_manual_handle_survives_without_profile(self):
        with patch.object(editing, "profile", return_value={}):
            timeline, _ = editing.merge_studio_edits(None, 800, 810, "9:16", "blur_backdrop",
                {"banners": [dict(id="one", preset="twitch_purple_white", nick="manual",
                                  timing_mode="full", duration_sec=2)]}, 900)
            layers = timeline["native_plan"]["layers"]
            self.assertEqual(len(layers), 1)
            self.assertEqual(layers[0]["end"], 10)
            self.assertEqual(editing.render_args(timeline["native_plan"], {"segments":[{"start":800,"end":802,"words":[]}]})
                             ["banners"][0]["nick"], "manual")

    def test_stable_gameplay_split(self):
        self.assertEqual(_choose_professional_layout("9:16", True, "game_clutch"), "top_cam")
        self.assertEqual(_choose_professional_layout("1:1", True, "story"), "fit_16_9")
        self.assertEqual(_choose_professional_layout("9:16", False, "story"), "blur_backdrop")
