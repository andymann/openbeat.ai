#!/usr/bin/env python3
"""openbeat_oneshot.py: create one track on openbeat.ai, download it, quit.

Never plays the track. Prints the saved file path(s) on stdout, one per line, and
exits 0 on success, 1 on failure, 2 on bad arguments.
Uses the API code in openbeat.py, which must sit next to this file.
"""
import argparse
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import openbeat  # noqa: E402


def main():
    ap = argparse.ArgumentParser(
        description="Create one track on openbeat.ai, download it and exit (no playback).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Token sources, in order: -t, --token-file, $OPENBEAT_TOKEN, ~/.config/openbeat/token.
Get it on https://openbeat.ai (logged in) in the browser console: localStorage.getItem("token")

Examples:
  openbeat_oneshot.py -t 'TOKEN' -s "synthwave, 808" "driving night-drive synthwave with arpeggios"
  openbeat_oneshot.py -t 'TOKEN' --sound "ambient trip-hop, 90 bpm, lush pads, lots of reverb" \\
      --lyrics "don't go breaking my heart\\nI couldn't if I tried"
  openbeat_oneshot.py -t 'TOKEN' --sound "acoustic folk, warm" --lyrics-file song.txt
""")
    ap.add_argument("prompt", nargs="*", help="what to make (with --lyrics TEXT: extra sound description)")
    openbeat.add_song_args(ap)
    openbeat.add_model_args(ap)
    ap.add_argument("--wav", action="store_true", help="download WAV when available")
    ap.add_argument("-o", "--out", default="~/Music/openbeat", help="download folder (default ~/Music/openbeat)")
    ap.add_argument("--timeout", type=int, default=900, help="seconds to wait for the track (default 900)")
    ap.add_argument("-t", "--token", help="the bearer token itself (quotes and a 'Bearer ' prefix are stripped)")
    ap.add_argument("--token-file", help="file holding the bearer token")
    ap.add_argument("-v", "--verbose", action="store_true", help="print API replies")
    a = ap.parse_args()

    if not (a.prompt or isinstance(a.lyrics, str) or a.lyrics_file or a.sound or a.style):
        ap.error("give a prompt, --sound, --lyrics TEXT or --lyrics-file")
    prompt, style, is_lyrics, instrumental = openbeat.resolve_song(a, ap)
    if len(prompt) < 10:
        ap.error(("lyrics need" if is_lyrics else "prompt needs") + " at least 10 characters")

    # progress goes to stderr so stdout carries only the saved paths
    real_stdout, sys.stdout = sys.stdout, sys.stderr
    try:
        api = openbeat.Api(openbeat.load_token(a.token_file, a.token), a.verbose)
        s = openbeat.Session(api, Path(a.out).expanduser(), play=False)
        s.style, s.lyrics, s.instrumental = style, is_lyrics, instrumental
        s.version = openbeat.model_version(a)
        s.wav = a.wav
        s.timeout = a.timeout
        paths = s.generate(prompt)
    except (RuntimeError, urllib.error.URLError, OSError) as e:
        print(f"Error: {e}")
        return 1
    finally:
        sys.stdout = real_stdout

    if not paths:
        return 1
    for p in paths:
        print(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
