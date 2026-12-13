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

    def test_fragment_clocks_and_baked_reopen(self):
        from vanta_backend.native import document
        from vanta_backend.native.contract import Fault
        clip = dict(id="0123456789ab",title="Test",layout="blur_backdrop",aspect="9:16",
                    start_time=800.,end_time=810.,timeline={"banners":[
                    dict(id="one",x=.5,y=.15,nick="manual",preset="twitch_purple_white")]})
        tr = dict(segments=[dict(start=801.,end=802.,text="Привет",
                   words=[dict(start=801.13,end=801.65,word="Привет")])])
        with patch.object(editing,"profile",return_value={}):
            doc = document.migrate(clip,"clean",24.,tr)
            args = document.options(doc,794.,818.)
            self.assertEqual(args["source_segments"],[dict(start=6.,end=16.)])
            self.assertEqual(args["transcript"]["segments"][0]["words"][0]["start"],1.13)
            self.assertEqual(args["banners"][0]["nick"],"manual")
            with self.assertRaises(Fault):
                document.options(doc,805.,818.)
            baked = document.migrate(clip,"baked",9.5,tr)
            self.assertFalse(baked["plan"]["add_subtitles"])
            self.assertEqual(baked["layers"],[])
            baked["layers"] = doc["layers"]
            baked["layers"][0]["end"] = 9.5
            baked["plan"]["add_subtitles"] = True
            opts = document.options(baked,0.,9.5)
            self.assertEqual(opts["source_segments"],[dict(start=0.,end=9.5)])
            self.assertEqual(len(opts["banners"]),1)
            baked["captions"] = []
            with self.assertRaises(Fault):
                document.options(baked,0.,9.5)
