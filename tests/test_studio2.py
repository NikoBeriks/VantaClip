"""Run alone with VANTA_DATA_DIR pointing to a fresh scratch directory."""
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from vanta_backend.native import editing
from vanta_backend.ai.clipmaster_pipeline import _choose_professional_layout


class Editing(unittest.TestCase):
    def test_legacy_overlay_uses_vod_author_and_keeps_unresolved_layers(self):
        from vanta_backend.native import document
        clip = dict(id="0123456789ab", title="Final", layout="blur_backdrop", aspect="9:16",
                    start_time=10., end_time=20., timeline=dict(author=dict(login="vod_owner"),
                    overlays=[dict(id="handle", text="{twitch} · {clip_title}", x=.5, y=.1),
                              dict(id="later", text="{telegram}", x=.5, y=.2),
                              dict(id="hidden", text="{twitch}", visible=False, x=.5, y=.3)]))
        with patch.object(editing, "profile", return_value={"twitch_nick": "other"}):
            doc = document.migrate(clip, "clean", 10., {})
            self.assertEqual(doc["layers"][0]["text"], "@vod_owner · Final")
            self.assertEqual(doc["layers"][1]["text"], "{telegram}")
            self.assertFalse(doc["layers"][1]["visible"])
            self.assertFalse(doc["layers"][2]["visible"])
            self.assertEqual(clip["timeline"]["overlays"][0]["text"], "{twitch} · {clip_title}")
            self.assertEqual(len(document.options(doc, 10., 20.)["overlays"]), 1)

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

    def test_synthetic_archive_round_trip_and_conflicting_writer(self):
        from fastapi import HTTPException
        from vanta_backend.api import studio
        from vanta_backend.core import jobs, library, fragments
        from vanta_backend.native import media
        from contextlib import contextmanager, closing
        connect = jobs._connect

        @contextmanager
        def db(path):
            with closing(connect(path)) as conn, conn:
                yield conn

        with tempfile.TemporaryDirectory() as tmp, patch.object(jobs,"ensure_dirs"), \
                patch.object(jobs,"_connect",db),patch.object(studio,"_connect",db), \
                patch.object(editing,"profile",return_value={}),patch.object(editing,"saved_assets",return_value={}), \
                patch.object(media,"DATA_DIR",Path(tmp).resolve()),patch.object(media,"PROJECTS_DIR",Path(tmp).resolve()/"projects"):
            store = jobs.JobStore(Path(tmp)/"db.sqlite")
            p = store.create_project("QA")
            pid = p["id"]
            store.update_project(pid,duration=1000.)
            c = store.save_clip(pid,"Short",800.,810.,layout="blur_backdrop",export_path="retained.mp4")
            cid = c["id"]
            req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
                gateway=SimpleNamespace(service=SimpleNamespace(store=store)))))
            root = fragments.folder(c)
            root.mkdir(parents=True)
            source = root / (cid+"_794000000_818000000.mp4")
            source.write_bytes(b"synthetic identity only")
            self.assertEqual(library.category(p,source,root.parent),"editable")
            with patch.object(fragments,"verify",return_value={"width":1920,"height":1080}):
                initial = studio.open_document(cid,req)
                self.assertEqual(initial["origin"],794.)
                doc = initial["document"]
                doc["layers"] = [dict(kind="banner",id="b1",preset="twitch_purple_white",
                    x=.5,y=.21,start=0.,end=10.,nick="qa",z_index=21)]
                studio.draft(cid,0,"writer",1,doc,req)
                self.assertEqual(studio.open_document(cid,req)["draft"],doc)
                studio.save(cid,0,doc,req,"writer",1)
                with self.assertRaises(HTTPException):
                    studio.save(cid,0,doc,req,"other",1)
                reopened = studio.open_document(cid,req)
                self.assertIsNone(reopened["draft"])
                self.assertEqual(reopened["document"]["layers"][0]["id"],"b1")
                self.assertEqual(store.get_clip(cid)["export_path"],"retained.mp4")
                editing.operate(store,store.get_project(pid),store.get_clip(cid),"split_clip",
                                dict(at=3.,expected_version=1),lambda:{})
                split = studio.open_document(cid,req)["document"]
                self.assertEqual(split["layers"][0]["nick"],"qa")
                self.assertEqual(split["plan"]["segments"][1]["start"],803.)
                self.assertEqual(source.read_bytes(),b"synthetic identity only")

    def test_twitch_identity_no_fabricated_author_or_raw_formats(self):
        from vanta_backend.ingest.stream import author_fields
        self.assertEqual(author_fields("123",{"uploader_id":"123"})["login"],"")
        author = author_fields("123",dict(uploader="Shown",uploader_id="login_name",formats=["private"],
                                           thumbnail="https://invalid.example/file"))
        self.assertEqual(author["channel"],"https://www.twitch.tv/login_name")
        self.assertNotIn("formats",author)
        self.assertEqual(author["thumbnail"],"")

    def test_legacy_template_without_camera_and_new_edits(self):
        from vanta_backend.core.branding import _build_default_templates
        from vanta_backend.native import document
        with patch.object(editing,"profile",return_value={}):
            for template in _build_default_templates():
                with self.subTest(template=template["id"]):
                    clip = dict(id="0123456789ab",title="Test",layout=template["layout"],
                                aspect=template["aspect"],start_time=10.,end_time=30.,timeline=template)
                    doc = document.migrate(clip,"clean",20.,{})
                    self.assertNotEqual(doc["plan"]["layout"],"top_cam")
                    baked = document.migrate(clip,"baked",15.,{})
                    self.assertEqual(baked["layers"],[])
                    self.assertEqual(baked["plan"]["segments"],[dict(start=0.,end=15.)])

    def test_rejects_missing_sticker_and_duplicate_layer_ids(self):
        from vanta_backend.native import document
        from vanta_backend.native.contract import Fault
        with patch.object(editing,"profile",return_value={}),patch.object(editing,"saved_assets",return_value={}):
            c = dict(title="QA",layout="blur",aspect="9:16",start_time=10.,end_time=30.,timeline={})
            doc = document.migrate(c,"clean",20.,{})
            doc["layers"] = [dict(kind="sticker",id="s1",preset="custom_missing",start=0.,end=1.,
                                  x=.5,y=.5,z_index=20,animation="fade")]
            with self.assertRaisesRegex(Fault,"asset_missing"):
                document.options(doc,10.,30.)
            doc["layers"] *= 2
            with self.assertRaisesRegex(Fault,"duplicate_id"):
                document.options(doc,10.,30.)
