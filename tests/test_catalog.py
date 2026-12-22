import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import animate_reel as ar


class CatalogTests(unittest.TestCase):
    def test_catalog_clips_are_10_to_60_seconds(self):
        clips = ar.load_catalog(ar.DEFAULT_CATALOG)
        self.assertGreaterEqual(len(clips), 10)
        for clip in clips:
            self.assertGreaterEqual(clip["expected_duration"], 10, clip["id"])
            self.assertLessEqual(clip["expected_duration"], 60, clip["id"])
            self.assertTrue(clip["sources"], clip["id"])
            self.assertIn(clip["style"], ar.STYLE_PRESETS, clip["id"])

    def test_catalog_rejects_out_of_range_clip(self):
        bad = Path(self.id().replace(".", "_") + ".json")
        try:
            bad.write_text(json.dumps({"clips": [{
                "id": "too_long", "expected_duration": 101,
                "sources": [{"label": "x", "url": "https://example.com"}],
            }]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                ar.load_catalog(bad)
        finally:
            bad.unlink(missing_ok=True)

    def test_pending_clips_skips_completed_and_failed(self):
        clips = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
        state = {"completed": [{"id": "a"}], "failed": [{"id": "b"}]}
        self.assertEqual([c["id"] for c in ar.pending_clips(clips, state)], ["c"])
        self.assertEqual(
            [c["id"] for c in ar.pending_clips(clips, state, include_failed=True)],
            ["b", "c"],
        )

    def test_caption_mentions_title_and_next_video_question(self):
        clip = {"title": "Sneezing Baby Panda", "year": 2006, "hook": "Tiny sneeze."}
        caption = ar.build_instagram_caption(clip)
        self.assertIn("Sneezing Baby Panda (2006)", caption)
        self.assertIn("Which viral video should I animate next?", caption)


if __name__ == "__main__":
    unittest.main()


class AnimeganWeightsTest(unittest.TestCase):
    def test_weights_selection(self):
        self.assertEqual(ar.animegan_weights_for_clip({"kind": "meme"}), "paprika")
        self.assertEqual(
            ar.animegan_weights_for_clip({"kind": "expression"}),
            "face_paint_512_v2",
        )
        self.assertEqual(
            ar.animegan_weights_for_clip({"kind": "meme"}, "celeba_distill"),
            "celeba_distill",
        )
        with self.assertRaises(ValueError):
            ar.animegan_weights_for_clip(None, "nope")
