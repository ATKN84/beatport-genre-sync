#!/usr/bin/env python3
"""Safely sync MP3 genre tags from Beatport search results.

This tool is intentionally conservative. It writes only one ID3 TCON value and
only when a Beatport search result can be matched with high confidence.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import html
import json
import os
import re
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable
from urllib.parse import quote_plus

import requests
from bs4 import BeautifulSoup
from mutagen.id3 import ID3, TCON
from mutagen.mp3 import MP3


USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"
)


@dataclass
class TrackInfo:
    path: str
    filename: str
    folder: str
    artist: list[str] = field(default_factory=list)
    title: list[str] = field(default_factory=list)
    album: list[str] = field(default_factory=list)
    label: list[str] = field(default_factory=list)
    date: list[str] = field(default_factory=list)
    genre: list[str] = field(default_factory=list)
    duration: float | None = None
    has_artwork: bool = False
    mtime: float | None = None
    size: int | None = None
    error: str | None = None


@dataclass
class BeatportRow:
    title: str
    artists: str
    label: str
    genre: str
    bpm_key: str
    released: str

    @property
    def primary_genre(self) -> str:
        # Beatport search rows may render secondary genre text after a pipe.
        # Official slash genre names such as "Dance / Pop" are preserved.
        return self.genre.split(" | ")[0].strip()


def tag_text(tags: ID3, frame_ids: Iterable[str]) -> list[str]:
    values: list[str] = []
    for frame_id in frame_ids:
        frame = tags.get(frame_id)
        if frame is not None:
            values.extend(str(v) for v in getattr(frame, "text", []) if str(v))
    return values


def read_track(path: Path) -> TrackInfo:
    item = TrackInfo(path=str(path), filename=path.name, folder=str(path.parent))
    try:
        audio = MP3(path)
        tags = audio.tags or ID3()
        item.artist = tag_text(tags, ["TPE1"])
        item.title = tag_text(tags, ["TIT2"])
        item.album = tag_text(tags, ["TALB"])
        item.label = tag_text(tags, ["TPUB"])
        item.date = tag_text(tags, ["TDRC", "TYER", "TDOR"])
        item.genre = tag_text(tags, ["TCON"])
        item.duration = audio.info.length if audio.info else None
        item.has_artwork = any(key.startswith("APIC") for key in tags.keys())
        item.mtime = path.stat().st_mtime
        item.size = path.stat().st_size
    except Exception as exc:  # noqa: BLE001 - report and leave unchanged
        item.error = repr(exc)
    return item


def find_mp3_files(music_dir: Path) -> list[Path]:
    return sorted(
        path
        for path in music_dir.rglob("*")
        if path.is_file() and path.suffix.casefold() == ".mp3"
    )


def validate_music_directory(music_dir: Path, *, require_write: bool) -> None:
    if not music_dir.exists():
        raise FileNotFoundError(f"Music folder does not exist: {music_dir}")
    if not music_dir.is_dir():
        raise NotADirectoryError(f"Music path is not a folder: {music_dir}")
    try:
        next(music_dir.iterdir(), None)
    except OSError as exc:
        raise PermissionError(f"Music folder cannot be read: {music_dir}") from exc
    if require_write and not os.access(music_dir, os.W_OK):
        raise PermissionError(f"Music folder is not writable: {music_dir}")


def prepare_output_directory(output_dir: Path) -> None:
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise PermissionError(f"Report folder cannot be created: {output_dir}") from exc
    if not output_dir.is_dir():
        raise NotADirectoryError(f"Report path is not a folder: {output_dir}")
    try:
        with tempfile.NamedTemporaryFile(prefix=".beatport-write-test-", dir=output_dir):
            pass
    except OSError as exc:
        raise PermissionError(f"Report folder is not writable: {output_dir}") from exc


def normalize(value: str) -> str:
    return (
        (value or "")
        .lower()
        .replace("&", " and ")
        .replace("é", "e")
        .replace("á", "a")
        .replace("ö", "o")
    )


def compact(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", normalize(value))).strip()


def useful_tokens(value: str) -> list[str]:
    ignored = {
        "original",
        "extended",
        "mix",
        "version",
        "feat",
        "ft",
        "featuring",
        "the",
    }
    return [token for token in compact(value).split() if token and token not in ignored]


def includes_all(haystack: str, needle: str) -> bool:
    hay = compact(haystack)
    return all(token in hay for token in useful_tokens(needle))


def base_title(value: str) -> str:
    return re.sub(
        r"\b(original|extended|radio|edit|dub|remix|rework|vip|mix|version)\b",
        " ",
        compact(value),
    ).strip()


def mix_signature(value: str, *, original_extended_equivalent: bool) -> str:
    words = set(compact(value).split())
    pairs = [
        ("radio", "Radio"),
        ("edit", "Edit"),
        ("dub", "Dub"),
        ("remix", "Remix"),
        ("rework", "Rework"),
        ("vip", "VIP"),
    ]
    if not original_extended_equivalent:
        pairs.extend([("original", "Original"), ("extended", "Extended")])
    return "|".join(sorted(label for word, label in pairs if word in words))


def label_matches(left: str, right: str) -> bool:
    a, b = compact(left), compact(right)
    return bool(a and b and (a == b or a in b or b in a))


def first(values: list[str]) -> str:
    return values[0] if values else ""


def release_year(value: str) -> str:
    match = re.search(r"\d{4}", value or "")
    return match.group(0) if match else ""


def search_url(item: TrackInfo) -> str:
    query = " ".join(
        part
        for part in [first(item.artist), first(item.title), first(item.album), first(item.label)]
        if part
    )
    return f"https://www.beatport.com/search?q={quote_plus(query)}"


def parse_beatport_rows(page_text: str) -> list[BeatportRow]:
    lines = [line.strip() for line in page_text.splitlines() if line.strip()]
    try:
        start = lines.index("Tracks")
    except ValueError:
        return []

    rows: list[BeatportRow] = []
    for index in range(start, min(len(lines), start + 240)):
        if (
            index + 5 < len(lines)
            and re.match(r"^\d+ BPM - ", lines[index + 4])
            and re.match(r"^\d{4}-\d{2}-\d{2}$", lines[index + 5])
        ):
            rows.append(
                BeatportRow(
                    title=lines[index],
                    artists=lines[index + 1],
                    label=lines[index + 2],
                    genre=lines[index + 3],
                    bpm_key=lines[index + 4],
                    released=lines[index + 5],
                )
            )
    return rows


def fetch_beatport_rows(url: str, delay: float) -> list[BeatportRow]:
    time.sleep(delay)
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    return parse_beatport_rows(soup.get_text("\n"))


def classify(
    item: TrackInfo,
    rows: list[BeatportRow],
    *,
    original_extended_equivalent: bool,
) -> tuple[str, str, BeatportRow | None, str]:
    if item.error:
        return "Failed", "Low", None, item.error

    item_title = first(item.title) or item.filename
    item_year = release_year(first(item.date))
    item_mix = mix_signature(
        f"{item_title} {item.filename}",
        original_extended_equivalent=original_extended_equivalent,
    )

    candidates: list[BeatportRow] = []
    for row in rows:
        if not includes_all(row.artists, first(item.artist)):
            continue
        if not includes_all(base_title(row.title), base_title(item_title)):
            continue
        if first(item.label) and not label_matches(first(item.label), row.label):
            continue
        if item_year and not row.released.startswith(item_year):
            continue
        row_mix = mix_signature(
            row.title,
            original_extended_equivalent=original_extended_equivalent,
        )
        if item_mix and row_mix != item_mix:
            continue
        candidates.append(row)

    if len(candidates) == 1 and candidates[0].primary_genre:
        return "High", "High", candidates[0], "High-confidence Beatport match"
    if len(candidates) > 1:
        return "Ambiguous Beatport match — left unchanged", "Manual Review", None, (
            "Multiple plausible Beatport matches remained"
        )
    return "Not found on Beatport — left unchanged", "Low", None, (
        "No high-confidence exact Beatport match"
    )


def write_genre(path: Path, genre: str) -> tuple[bool, str, list[str]]:
    if not os.access(path, os.W_OK):
        raise PermissionError(f"MP3 file is not writable: {path}")

    before = MP3(path)
    before_tags = copy.deepcopy(before.tags) if before.tags else ID3()
    before_duration = before.info.length if before.info else None
    before_artwork = any(key.startswith("APIC") for key in before_tags.keys())
    before_other = {key: str(value) for key, value in before_tags.items() if not key.startswith("TCON")}

    tags = before.tags or ID3()
    tags.delall("TCON")
    tags.add(TCON(encoding=3, text=[genre]))
    tags.save(path)

    after = MP3(path)
    after_tags = after.tags or ID3()
    final = [str(value) for value in (after_tags.get("TCON").text if after_tags.get("TCON") else [])]
    after_other = {key: str(value) for key, value in after_tags.items() if not key.startswith("TCON")}
    after_duration = after.info.length if after.info else None
    after_artwork = any(key.startswith("APIC") for key in after_tags.keys())

    checks: list[str] = []
    if final != [genre]:
        checks.append(f"Final genre mismatch: {final!r}")
    if before_other != after_other:
        checks.append("Non-genre ID3 fields changed")
    if before_artwork and not after_artwork:
        checks.append("Embedded artwork missing after update")
    if before_duration is not None and after_duration is not None and abs(before_duration - after_duration) > 0.01:
        checks.append("Audio duration changed")

    return not checks, "; ".join(checks) or "Verified", final


def html_report(path: Path, title: str, summary: dict[str, int], rows: list[dict[str, object]]) -> None:
    summary_html = "".join(
        f"<div><strong>{html.escape(key)}</strong><span>{value}</span></div>"
        for key, value in summary.items()
    )
    body_rows = []
    for row in rows:
        result = str(row.get("result", ""))
        css_class = "ok" if result in {"Updated from Beatport", "Already correct"} else "fail" if result == "Failed" else "skip"
        url = str(row.get("beatport_url") or "")
        link = f"<a href='{html.escape(url)}'>Beatport</a>" if url else ""
        body_rows.append(
            "<tr class='{css}' data-result='{result}'>"
            "<td>{result}</td><td>{file}</td><td>{artist}</td><td>{track}</td>"
            "<td>{album}</td><td>{label}</td><td>{prev}</td><td>{genre}</td>"
            "<td>{final}</td><td>{count}</td><td>{link}</td><td>{conf}</td><td>{notes}</td>"
            "</tr>".format(
                css=css_class,
                result=html.escape(result),
                file=html.escape(str(row.get("path", ""))),
                artist=html.escape(str(row.get("artist", ""))),
                track=html.escape(str(row.get("title", ""))),
                album=html.escape(str(row.get("album", ""))),
                label=html.escape(str(row.get("label", ""))),
                prev=html.escape(" | ".join(row.get("previous_genres", []) or [])),
                genre=html.escape(str(row.get("primary_genre", ""))),
                final=html.escape(" | ".join(row.get("final_genres", []) or [])),
                count=html.escape(str(row.get("final_genre_count", ""))),
                link=link,
                conf=html.escape(str(row.get("match_confidence", ""))),
                notes=html.escape(str(row.get("notes", ""))),
            )
        )

    path.write_text(
        f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>{html.escape(title)}</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif; margin: 24px; background: #f8fafc; color: #111827; }}
    .summary {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 8px; margin: 16px 0; }}
    .summary div {{ background: white; border: 1px solid #ddd; padding: 10px; }}
    .summary span {{ float: right; font-variant-numeric: tabular-nums; }}
    .controls {{ display: flex; gap: 8px; margin: 16px 0; position: sticky; top: 0; background: #f8fafc; padding: 8px 0; }}
    input, select {{ padding: 8px; border: 1px solid #bbb; }}
    table {{ border-collapse: collapse; width: 100%; font-size: 12px; background: white; }}
    th, td {{ border: 1px solid #ddd; padding: 6px; vertical-align: top; }}
    th {{ background: #111827; color: white; position: sticky; top: 50px; }}
    tr.ok {{ background: #ecfdf5; }}
    tr.skip {{ background: #fffbeb; }}
    tr.fail {{ background: #fef2f2; }}
    a {{ color: #075985; }}
  </style>
</head>
<body>
  <h1>{html.escape(title)}</h1>
  <p>Created: {html.escape(dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))}</p>
  <section class="summary">{summary_html}</section>
  <div class="controls">
    <input id="q" placeholder="Search files, artists, titles, labels">
    <select id="f">
      <option value="">All results</option>
      <option>Updated from Beatport</option>
      <option>Already correct</option>
      <option>Not found on Beatport — left unchanged</option>
      <option>Ambiguous Beatport match — left unchanged</option>
      <option>Failed</option>
    </select>
  </div>
  <table id="t">
    <thead><tr><th>Result</th><th>Full file path</th><th>Artist</th><th>Track title</th><th>Album/release</th><th>Record label</th><th>Previous genre value(s)</th><th>Primary Beatport genre</th><th>Final genre in MP3</th><th>Final genre values</th><th>Beatport URL</th><th>Match confidence</th><th>Notes</th></tr></thead>
    <tbody>{''.join(body_rows)}</tbody>
  </table>
  <script>
    const q = document.getElementById('q'), f = document.getElementById('f'), rows = [...document.querySelectorAll('#t tbody tr')];
    function apply() {{
      const s = q.value.toLowerCase(), rv = f.value;
      rows.forEach(r => {{ r.style.display = ((!rv || r.dataset.result === rv) && r.innerText.toLowerCase().includes(s)) ? '' : 'none'; }});
    }}
    q.addEventListener('input', apply); f.addEventListener('change', apply);
  </script>
</body>
</html>
""",
        encoding="utf-8",
    )


def run() -> int:
    parser = argparse.ArgumentParser(description="Sync MP3 genre tags from high-confidence Beatport matches.")
    parser.add_argument("music_dir", type=Path, help="Folder to scan recursively for MP3 files.")
    parser.add_argument("--write", action="store_true", help="Actually update MP3 TCON frames. Default is dry run.")
    parser.add_argument(
        "--strict-original-extended",
        action="store_true",
        help="Require Original and Extended versions to match exactly. By default they are genre-equivalent.",
    )
    parser.add_argument("--delay", type=float, default=1.0, help="Seconds to wait before each Beatport request.")
    parser.add_argument("--output-dir", type=Path, default=None, help="Where to write HTML/JSON reports.")
    args = parser.parse_args()

    music_dir = args.music_dir.expanduser().resolve()
    output_dir = (args.output_dir or music_dir).expanduser().resolve()
    try:
        validate_music_directory(music_dir, require_write=args.write)
        prepare_output_directory(output_dir)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    mp3_files = find_mp3_files(music_dir)
    if not mp3_files:
        parser.error(f"No MP3 files were found under: {music_dir}")
    items = [read_track(path) for path in mp3_files]
    rows: list[dict[str, object]] = []

    backup_rows = []
    for item in items:
        backup_rows.append(
            {
                "path": item.path,
                "artist": ", ".join(item.artist),
                "title": ", ".join(item.title),
                "album": ", ".join(item.album),
                "label": ", ".join(item.label),
                "previous_genres": item.genre,
                "primary_genre": "",
                "final_genres": item.genre,
                "final_genre_count": len(item.genre),
                "beatport_url": "",
                "match_confidence": "Pending",
                "result": "Pending Beatport lookup",
                "notes": "Existing metadata captured before writes.",
            }
        )
    html_report(
        output_dir / "beatport_genre_metadata_backup.html",
        "Beatport Genre Metadata Backup",
        {"Total MP3 files checked": len(items)},
        backup_rows,
    )

    for item in items:
        url = search_url(item)
        row: BeatportRow | None = None
        result = "Not found on Beatport — left unchanged"
        confidence = "Low"
        notes = ""
        final_genres = item.genre

        try:
            beatport_rows = [] if item.error else fetch_beatport_rows(url, args.delay)
            result, confidence, row, notes = classify(
                item,
                beatport_rows,
                original_extended_equivalent=not args.strict_original_extended,
            )
        except Exception as exc:  # noqa: BLE001 - report and leave unchanged
            result = "Not found on Beatport — left unchanged"
            notes = f"Beatport lookup failed: {exc!r}"

        primary_genre = row.primary_genre if row else ""
        if row and confidence == "High":
            if item.genre == [primary_genre]:
                result = "Already correct"
                notes = "Existing TCON already contains exactly one Beatport primary genre."
            elif args.write:
                try:
                    ok, verify_note, final_genres = write_genre(Path(item.path), primary_genre)
                    result = "Updated from Beatport" if ok else "Failed"
                    notes = verify_note
                except Exception as exc:  # noqa: BLE001 - report failure and continue
                    result = "Failed"
                    notes = f"Metadata update failed: {exc!r}"
            else:
                result = "Dry run — would update from Beatport"
                notes = "Run with --write to update this file."

        rows.append(
            {
                "path": item.path,
                "filename": item.filename,
                "artist": ", ".join(item.artist),
                "title": ", ".join(item.title),
                "album": ", ".join(item.album),
                "label": ", ".join(item.label),
                "previous_genres": item.genre,
                "primary_genre": primary_genre,
                "final_genres": final_genres,
                "final_genre_count": len(final_genres),
                "beatport_url": url,
                "match_confidence": confidence,
                "result": result,
                "notes": notes,
            }
        )

    summary = {
        "Total MP3 files checked": len(items),
        "High-confidence Beatport matches": sum(1 for row in rows if row["match_confidence"] == "High"),
        "Files updated": sum(1 for row in rows if row["result"] == "Updated from Beatport"),
        "Files already containing the correct single Beatport genre": sum(1 for row in rows if row["result"] == "Already correct"),
        "Files not found on Beatport and left unchanged": sum(1 for row in rows if row["result"] == "Not found on Beatport — left unchanged"),
        "Ambiguous matches left unchanged": sum(1 for row in rows if row["result"] == "Ambiguous Beatport match — left unchanged"),
        "Failures": sum(1 for row in rows if row["result"] == "Failed"),
    }
    html_report(output_dir / "beatport_genre_results.html", "Beatport Genre Results", summary, rows)
    (output_dir / "beatport_genre_results.json").write_text(
        json.dumps({"summary": summary, "results": rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(run())
