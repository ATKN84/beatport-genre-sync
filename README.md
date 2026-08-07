# Beatport Genre Sync

Safely update MP3 `TCON` genre metadata from high-confidence Beatport matches.

The project was created for DJ libraries where Rekordbox should see exactly one
Beatport genre per matched track. Original Mix and Extended Mix are treated as
genre-equivalent by default; remixes, edits, dubs, VIPs, and reworks are not.

The tool is deliberately conservative:

- It scans MP3 files recursively.
- It reads existing ID3 metadata before doing anything else.
- It creates a backup HTML report before any possible write.
- It only writes one genre value to `TCON`.
- It leaves unmatched, ambiguous, unreadable, or low-confidence tracks unchanged.
- It preserves all non-genre ID3 frames, embedded artwork, and the audio stream.
- It defaults to dry-run mode.

## Install

### Prerequisites

- macOS, Windows, or Linux
- Python 3.10 or newer
- Internet access to Beatport
- A readable and writable music folder (writing is only needed with `--write`)

### macOS and Linux

Create a virtual environment and install the three Python dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Windows PowerShell

Open PowerShell in the project folder, then create an isolated Python
environment and install the dependencies:

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

These commands use the virtual environment directly, so PowerShell script
execution settings do not need to be changed.

## Quick Start

After installing the requirements, run a safe dry run:

macOS or Linux:

```bash
python beatport_genre_sync.py "/path/to/Music"
```

Windows PowerShell:

```powershell
.venv\Scripts\python beatport_genre_sync.py "D:\Music"
```

This creates:

- `beatport_genre_metadata_backup.html`
- `beatport_genre_results.html`
- `beatport_genre_results.json`

No MP3 files are modified unless `--write` is supplied.

## Write Updates

macOS or Linux:

```bash
python beatport_genre_sync.py "/path/to/Music" --write
```

Windows PowerShell:

```powershell
.venv\Scripts\python beatport_genre_sync.py "D:\Music" --write
```

For every high-confidence Beatport match, the tool removes existing `TCON`
genre values and writes exactly one value: Beatport's primary genre.

## Refreshing Tags in Rekordbox

After updating the ID3 genre tags, open your Collection in Rekordbox. Select the
affected tracks, right-click them, and choose **Update Tags** so Rekordbox reads
the updated genre metadata from the MP3 files.

## Original / Extended Matching

`Original Mix` and `Extended Mix` are genre-equivalent by default because the
Beatport primary genre is release metadata shared by those versions. To require
an exact Original/Extended version match instead, use:

```bash
python beatport_genre_sync.py /path/to/Music --strict-original-extended
```

Remixes, edits, dubs, VIPs, reworks, labels, releases, artists, and years still
need to match conservatively in either mode.

## Important Notes

Beatport does not provide unauthenticated public API access for all catalog
search use cases, and its website can change. This script parses public search
page text, so treat it as a careful utility rather than a guaranteed bulk
catalog API.

If Beatport cannot be reached or the exact match cannot be confirmed, the file
is left unchanged.

This project is not affiliated with or endorsed by Beatport. Use it responsibly
and allow the default delay between requests.

## What It Never Uploads

The tool runs locally. It does not upload audio files, artwork, or your library
metadata to this repository. Audio files and generated reports are excluded by
`.gitignore`.

## Safety

Before running with `--write`, review the HTML backup and results reports. Keep
a separate backup of your music library, especially when working on removable
drives or DJ library media.

The tool checks that the selected folders can be read and that the report
location can be written before processing begins. It recognizes `.mp3`, `.MP3`,
and other capitalization variants on every supported operating system.
