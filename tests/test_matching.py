import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from beatport_genre_sync import (
    BeatportRow,
    find_mp3_files,
    mix_signature,
    prepare_output_directory,
    validate_music_directory,
)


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


class PathTests(unittest.TestCase):
    def test_mp3_discovery_is_case_insensitive(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            nested = root / "Nested"
            nested.mkdir()
            (root / "one.mp3").touch()
            (nested / "two.MP3").touch()
            (nested / "ignore.wav").touch()

            found = [path.name for path in find_mp3_files(root)]

        self.assertEqual(found, ["two.MP3", "one.mp3"])

    def test_missing_music_directory_has_clear_error(self):
        with TemporaryDirectory() as directory:
            missing = Path(directory) / "missing"
            with self.assertRaisesRegex(FileNotFoundError, "Music folder does not exist"):
                validate_music_directory(missing, require_write=False)

    def test_output_directory_can_be_created(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "reports"
            prepare_output_directory(output)
            self.assertTrue(output.is_dir())


if __name__ == "__main__":
    unittest.main()
