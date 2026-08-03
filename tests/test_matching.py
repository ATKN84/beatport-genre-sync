import unittest

from beatport_genre_sync import BeatportRow, mix_signature


class MatchingTests(unittest.TestCase):
    def test_original_and_extended_are_equivalent_by_default(self):
        original = mix_signature("Track Name (Original Mix)", original_extended_equivalent=True)
        extended = mix_signature("Track Name (Extended Mix)", original_extended_equivalent=True)
        self.assertEqual(original, extended)

    def test_strict_mode_distinguishes_original_and_extended(self):
        original = mix_signature("Track Name (Original Mix)", original_extended_equivalent=False)
        extended = mix_signature("Track Name (Extended Mix)", original_extended_equivalent=False)
        self.assertNotEqual(original, extended)

    def test_remix_is_never_equivalent_to_original(self):
        original = mix_signature("Track Name (Original Mix)", original_extended_equivalent=True)
        remix = mix_signature("Track Name (Artist Remix)", original_extended_equivalent=True)
        self.assertNotEqual(original, remix)

    def test_slash_is_preserved_in_official_genre_name(self):
        row = BeatportRow(
            title="Track Name",
            artists="Artist",
            label="Label",
            genre="Dance / Pop",
            bpm_key="124 BPM - A Minor",
            released="2026-01-01",
        )
        self.assertEqual(row.primary_genre, "Dance / Pop")


if __name__ == "__main__":
    unittest.main()
