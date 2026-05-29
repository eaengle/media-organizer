#!/usr/bin/env python3
"""
Organize photos and videos into date-based folders and detect duplicates.

Usage:
    python organize_media.py SOURCE DEST [options]

Dependencies:
    pip install Pillow          # for EXIF date extraction (optional but recommended)
"""

import argparse
import hashlib
import shutil
import sys
from datetime import datetime
from pathlib import Path

try:
    from PIL import Image
    from PIL.ExifTags import TAGS
    PILLOW_AVAILABLE = True
except ImportError:
    PILLOW_AVAILABLE = False

IMAGE_EXTENSIONS = {
    '.jpg', '.jpeg', '.png', '.heic', '.heif',
    '.tiff', '.tif', '.bmp', '.gif', '.webp',
    '.raw', '.cr2', '.nef', '.arw', '.dng',
}
VIDEO_EXTENSIONS = {
    '.mp4', '.mov', '.avi', '.mkv', '.m4v',
    '.wmv', '.flv', '.webm', '.3gp', '.mts', '.m2ts',
}
ALL_MEDIA = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS


# ---------------------------------------------------------------------------
# Hashing
# ---------------------------------------------------------------------------

def file_hash(path: Path, chunk_size: int = 65536) -> str:
    """Return MD5 hex digest of a file."""
    h = hashlib.md5()
    with open(path, 'rb') as f:
        while chunk := f.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Date extraction
# ---------------------------------------------------------------------------

_EXIF_DATE_TAGS = {'DateTimeOriginal', 'DateTime', 'DateTimeDigitized'}
_EXIF_FMT = '%Y:%m:%d %H:%M:%S'


def _exif_date(path: Path) -> datetime | None:
    """Return the earliest EXIF date found in an image, or None."""
    if not PILLOW_AVAILABLE:
        return None
    try:
        img = Image.open(path)
        raw = img._getexif()
        if not raw:
            return None
        dates = []
        for tag_id, value in raw.items():
            if TAGS.get(tag_id) in _EXIF_DATE_TAGS and isinstance(value, str):
                try:
                    dates.append(datetime.strptime(value, _EXIF_FMT))
                except ValueError:
                    pass
        return min(dates) if dates else None
    except Exception:
        return None


def best_date(path: Path) -> datetime:
    """Return the best available date for a media file."""
    if path.suffix.lower() in IMAGE_EXTENSIONS:
        d = _exif_date(path)
        if d:
            return d
    stat = path.stat()
    # prefer creation time on Windows (st_ctime), fall back to mtime
    ts = min(stat.st_mtime, stat.st_ctime) if stat.st_ctime else stat.st_mtime
    return datetime.fromtimestamp(ts)


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------

def dest_folder(root: Path, date: datetime, structure: str) -> Path:
    y, m, d = f'{date.year:04d}', f'{date.month:02d}', f'{date.day:02d}'
    if structure == 'year':
        return root / y
    if structure == 'year-month':
        return root / y / m
    # year-month-day
    return root / y / m / d


def unique_path(path: Path) -> Path:
    """Append _1, _2, … to stem until the path does not exist."""
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    n = 1
    while True:
        candidate = path.parent / f'{stem}_{n}{suffix}'
        if not candidate.exists():
            return candidate
        n += 1


# ---------------------------------------------------------------------------
# Core organizer
# ---------------------------------------------------------------------------

def organize(
    sources: list[Path],
    dest: Path,
    structure: str,
    action: str,
    dup_action: str,
    recursive: bool,
    dry_run: bool,
    limit: int | None = None,
) -> None:
    files = []
    for source in sources:
        glob = source.rglob if recursive else source.glob
        files.extend(p for p in glob('*') if p.is_file() and p.suffix.lower() in ALL_MEDIA)
    files = sorted(set(files))
    if limit:
        files = files[:limit]

    if not files:
        print('No media files found.')
        return

    print(f'Found {len(files)} media file(s).\n')

    seen: dict[str, Path] = {}   # hash -> first-seen path
    dup_dir = dest / '_duplicates'
    counts = {'organized': 0, 'duplicates': 0, 'errors': 0}

    for src in files:
        # --- duplicate check ---
        try:
            h = file_hash(src)
        except OSError as e:
            print(f'  ERROR  {src.name}: {e}')
            counts['errors'] += 1
            continue

        if h in seen:
            original = seen[h]
            counts['duplicates'] += 1
            label = f'  DUPLICATE  {src.name}  (same as {original.name})'

            if dup_action == 'skip':
                print(f'{label}  -> skipped')
                continue

            if dup_action == 'delete':
                print(f'{label}  -> deleted')
                if not dry_run:
                    src.unlink()
                continue

            # move-to-folder
            target = unique_path(dup_dir / src.name)
            print(f'{label}  -> _duplicates/{target.name}')
            if not dry_run:
                dup_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(target))
            continue

        seen[h] = src

        # --- date & destination ---
        try:
            date = best_date(src)
        except OSError as e:
            print(f'  ERROR  {src.name}: {e}')
            counts['errors'] += 1
            continue

        folder = dest_folder(dest, date, structure)
        target = unique_path(folder / src.name)
        rel = target.relative_to(dest)

        if action == 'copy':
            print(f'  COPY   {src.name}  ->  {rel}')
            if not dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(src), str(target))
        else:
            print(f'  MOVE   {src.name}  ->  {rel}')
            if not dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(target))

        counts['organized'] += 1

    print(f'\n--- Summary {"(dry run)" if dry_run else ""} ---')
    print(f'  Organized:  {counts["organized"]}')
    print(f'  Duplicates: {counts["duplicates"]}')
    print(f'  Errors:     {counts["errors"]}')


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description='Organize photos/videos into date folders and handle duplicates.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  # Preview without touching files
  python organize_media.py ~/Pictures ~/Sorted --dry-run

  # Move files into Year/Month/Day folders, delete duplicates
  python organize_media.py ~/Pictures ~/Sorted --action move --structure year-month-day --duplicates delete

  # Copy, put duplicates in a separate folder
  python organize_media.py ~/Downloads ~/Sorted --duplicates move-to-folder
""",
    )
    parser.add_argument('source', type=Path, nargs='+', help='Directories to scan for media')
    parser.add_argument('dest', type=Path, help='Root destination directory')
    parser.add_argument(
        '--structure',
        choices=['year', 'year-month', 'year-month-day'],
        default='year-month',
        help='Folder hierarchy (default: year-month)',
    )
    parser.add_argument(
        '--action',
        choices=['copy', 'move'],
        default='copy',
        help='Copy or move files (default: copy)',
    )
    parser.add_argument(
        '--duplicates',
        choices=['skip', 'move-to-folder', 'delete'],
        default='move-to-folder',
        dest='dup_action',
        help='How to handle duplicates (default: move-to-folder)',
    )
    parser.add_argument(
        '--no-recursive',
        action='store_true',
        help='Only scan the top level of source (default: recursive)',
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Print planned actions without changing any files',
    )

    args = parser.parse_args()

    if not args.source.is_dir():
        sys.exit(f'Error: source "{args.source}" is not a directory.')

    if not PILLOW_AVAILABLE:
        print('Warning: Pillow is not installed — EXIF dates unavailable, using file timestamps.')
        print('         Install with:  pip install Pillow\n')

    if args.dry_run:
        print('DRY RUN — no files will be changed.\n')

    organize(
        sources=args.source,
        dest=args.dest,
        structure=args.structure,
        action=args.action,
        dup_action=args.dup_action,
        recursive=not args.no_recursive,
        dry_run=args.dry_run,
    )


if __name__ == '__main__':
    main()
