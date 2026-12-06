#!/usr/bin/env python3
"""openbeat.py: make music on openbeat.ai from the terminal.

Type a prompt, press Enter: the script starts a generation with your account,
waits for the track, downloads it and plays it (macOS `afplay`).

Token (the site's bearer token, the same one the web app keeps in
localStorage["token"]) is read from, in order:
  1. --token TOKEN (-t)
  2. --token-file PATH
  3. the OPENBEAT_TOKEN environment variable
  4. ~/.config/openbeat/token

Endpoints (from the web app's bundle, https://openbeat.ai/assets/index-*.js):
  POST /api/music/generate/v2   {prompt, style, make_instrumental, vocal_only, isLyricsPrompt} -> {success, data:{task_id}}
  POST /api/music/generate      same body, synchronous (v1)                                 -> {data:{conversion_path_1,...}}
  POST /api/music/v3/generate   same body, async (v3, the site's "Mars" model)              -> {success, data:{task_id}}
  GET  /api/tracks/my-tracks?page=1&limit=N                                                  -> your tracks
  GET  /api/auth/profile
Stdlib only.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://openbeat.ai/api"
UA = "openbeat-cli/1.0"
STYLES = ["reggaeton", "latin", "Lo-Fi", "trap", "synthwave", "acoustic", "acoustic guitar",
          "808", "pop", "rock", "jazz", "electronic", "country", "hip-hop", "r&b",
          "inspirational", "male", "female"]

HELP = """Type a prompt (>= 10 characters) and press Enter to make a track.
Commands:
  :style trap, lo-fi     set the style (comma-separated; free text works)
  :sound TEXT            same as :style: describe the sound (genre, tempo, instruments, mood)
  :vocals on|off         instrumental (off, default) or with vocals
  :lyrics on|off         treat the prompt as lyrics
  :lyrics TEXT           sing TEXT over the current sound now (use \\n for a line break)
  :v1 | :v2 | :v3        model: v2 = site default, v1 = "Model 2", v3 = "Mars"
  :play                  replay the last track
  :list                  your 10 newest tracks
  :get N                 download + play track N from :list
  :wav on|off            download WAV instead of MP3 when available
  :settings              show current settings
  :help                  this text
  :quit                  exit (Ctrl-D works too)"""


class Api:
    def __init__(self, token, verbose=False):
        self.token = token
        self.verbose = verbose

    def call(self, method, path, body=None, timeout=60):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(BASE + path, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": UA,
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raw = e.read()
            msg = _message(raw) or e.reason
            if e.code == 401:
                raise SystemExit(f"401 Unauthorized: token missing or expired ({msg}). Get a fresh one (see --help).")
            if e.code == 403:
                raise RuntimeError(f"403: {msg} (daily limit reached?)")
            raise RuntimeError(f"HTTP {e.code} on {path}: {msg}")
        if self.verbose:
            print(f"[{method} {path}] {raw[:500]!r}", file=sys.stderr)
        try:
            return json.loads(raw)
        except ValueError:
            raise RuntimeError(f"non-JSON reply from {path}: {raw[:200]!r}")


def _message(raw):
    try:
        j = json.loads(raw)
        return j.get("message") or j.get("error")
    except Exception:
        return raw[:200].decode(errors="replace") if raw else ""


def load_token(path_arg, token_arg=None):
    if token_arg:
        return token_arg.strip().strip('"\'').removeprefix("Bearer ").strip()
    if path_arg:
        return Path(path_arg).expanduser().read_text().strip()
    if os.environ.get("OPENBEAT_TOKEN"):
        return os.environ["OPENBEAT_TOKEN"].strip()
    p = Path("~/.config/openbeat/token").expanduser()
    if p.exists():
        return p.read_text().strip()
    raise SystemExit("No token. Set OPENBEAT_TOKEN or put it in ~/.config/openbeat/token (see --help).")


def track_list(reply):
    """my-tracks reply -> list of track dicts, whatever the wrapping."""
    d = reply
    for key in ("data", "tracks", "items", "results"):
        if isinstance(d, dict) and key in d:
            d = d[key]
    if isinstance(d, dict):
        for key in ("tracks", "items", "docs", "data"):
            if isinstance(d.get(key), list):
                return d[key]
    return d if isinstance(d, list) else []


def tid(t):
    return str(t.get("_id") or t.get("id") or t.get("task_id") or "")


def audio_url(t, wav=False):
    tr = t.get("track") if isinstance(t.get("track"), dict) else {}
    mp3 = (t.get("conversion_path_1") or t.get("conversion_path") or t.get("audio_url")
           or t.get("audioUrl") or tr.get("audio_url"))
    w = (t.get("conversion_path_wav_1") or t.get("conversion_path_wav") or t.get("audio_url_wav")
         or t.get("audioUrlWav") or tr.get("audio_url_wav"))
    u = (w or mp3) if wav else (mp3 or w)
    if u and u.startswith("/"):
        u = "https://openbeat.ai" + u
    return u


def title(t):
    p = (t.get("title") or t.get("description_prompt") or t.get("prompt") or "untitled").strip()
    return p.replace("\n", " ")[:60]


class Session:
    def __init__(self, api, outdir, play=True):
        self.api = api
        self.outdir = outdir
        self.play_enabled = play
        self.style = "electronic"
        self.instrumental = True
        self.lyrics = False
        self.version = "v2"
        self.wav = False
        self.last = None
        self.listed = []
        self.timeout = 900

    def settings(self):
        return (f"style={self.style!r} vocals={'off' if self.instrumental else 'on'} "
                f"lyrics={'on' if self.lyrics else 'off'} api={self.version} "
                f"format={'wav' if self.wav else 'mp3'} out={self.outdir}")

    # --- generation -------------------------------------------------------
    def generate(self, prompt):
        if len(prompt) < 10:
            print("Prompt needs at least 10 characters (the site's rule).")
            return None
        body = {"prompt": prompt, "style": self.style, "make_instrumental": self.instrumental,
                "vocal_only": False, "isLyricsPrompt": self.lyrics}
        if self.version == "v1":
            print("Generating (v1, synchronous; can take a few minutes)...")
            r = self.api.call("POST", "/music/generate", body, timeout=600)
            t = r.get("data") or {}
            if not audio_url(t):
                print("No audio in reply:", json.dumps(r)[:300])
                return None
            return [self.fetch_and_play(t, prompt)]

        before = {tid(t) for t in track_list(self.api.call("GET", "/tracks/my-tracks?page=1&limit=20"))}
        path = "/music/v3/generate" if self.version == "v3" else "/music/generate/v2"
        r = self.api.call("POST", path, body)
        task = (r.get("data") or {}).get("task_id")
        if not r.get("success") or not task:
            print("Failed to start:", r.get("message") or json.dumps(r)[:300])
            return None
        print(f"Started task {task}. Waiting for the track (usually 1-4 min; Ctrl-C to stop waiting)...")
        t0 = time.time()
        try:
            while time.time() - t0 < self.timeout:
                time.sleep(8)
                tracks = track_list(self.api.call("GET", "/tracks/my-tracks?page=1&limit=20"))
                new = [t for t in tracks
                       if (tid(t) not in before or str(t.get("task_id", "")) == str(task)) and audio_url(t)]
                if new:
                    print(f"\nReady after {int(time.time() - t0)} s.")
                    return [self.fetch_and_play(t, prompt) for t in new]
                print(f"\r  {int(time.time() - t0)} s", end="", flush=True)
        except KeyboardInterrupt:
            print("\nStopped waiting; the track will still appear in :list when done.")
            return None
        print(f"\nTimed out after {int(self.timeout)} s; check :list later.")
        return None

    # --- download / playback ----------------------------------------------
    def fetch_and_play(self, t, prompt=None):
        url = audio_url(t, self.wav)
        if not url:
            print("Track has no audio URL yet.")
            return
        ext = ".wav" if url.lower().split("?")[0].endswith(".wav") else ".mp3"
        slug = re.sub(r"[^A-Za-z0-9]+", "-", (prompt or title(t)))[:40].strip("-") or "track"
        dest = self.outdir / f"{time.strftime('%Y%m%d-%H%M%S')}_{slug}{ext}"
        self.outdir.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as f:
            shutil.copyfileobj(r, f)
        print(f"Saved {dest}")
        self.last = dest
        self.play()
        return dest

    def play(self):
        if not self.last:
            print("Nothing played yet.")
            return
        if not self.play_enabled:
            return
        player = shutil.which("afplay") or shutil.which("ffplay")
        if not player:
            print("No player found (afplay/ffplay); file is saved.")
            return
        args = [player, str(self.last)] + (["-nodisp", "-autoexit"] if player.endswith("ffplay") else [])
        print("Playing... (Ctrl-C to stop)")
        try:
            subprocess.run(args)
        except KeyboardInterrupt:
            print("\nStopped.")

    def list_tracks(self):
        self.listed = track_list(self.api.call("GET", "/tracks/my-tracks?page=1&limit=10"))
        if not self.listed:
            print("No tracks.")
        for i, t in enumerate(self.listed, 1):
            ok = "♪" if audio_url(t) else "…"
            print(f"{i:2} {ok} {title(t)}  [{t.get('style') or t.get('music_style') or ''}]")

    # --- REPL -------------------------------------------------------------
    def command(self, line):
        cmd, _, arg = line[1:].partition(" ")
        arg = arg.strip()
        onoff = arg.lower() in ("on", "yes", "1", "true")
        if cmd in ("q", "quit", "exit"):
            raise EOFError
        elif cmd == "help":
            print(HELP)
        elif cmd in ("style", "sound"):
            if arg:
                self.style = arg
            print("style:", self.style, "| suggestions:", ", ".join(STYLES))
        elif cmd == "vocals":
            self.instrumental = not onoff
            print("vocals:", "on" if onoff else "off")
        elif cmd == "lyrics":
            if arg.lower() in ("on", "off", "yes", "no", "1", "0", "true", "false", ""):
                self.lyrics = onoff
                print("lyrics prompt:", "on" if onoff else "off")
            else:
                saved = (self.lyrics, self.instrumental)
                self.lyrics, self.instrumental = True, False
                try:
                    self.generate(arg.replace("\\n", "\n"))
                finally:
                    self.lyrics, self.instrumental = saved
        elif cmd in ("v1", "v2", "v3"):
            self.version = cmd
            print("api:", cmd)
        elif cmd == "wav":
            self.wav = onoff
            print("format:", "wav" if onoff else "mp3")
        elif cmd == "play":
            self.play()
        elif cmd == "list":
            self.list_tracks()
        elif cmd == "get":
            if not self.listed:
                self.list_tracks()
            try:
                self.fetch_and_play(self.listed[int(arg) - 1])
            except (ValueError, IndexError):
                print("usage: :get N (N from :list)")
        elif cmd == "settings":
            print(self.settings())
        else:
            print("Unknown command; :help")

    def repl(self):
        print(HELP, "\n\n" + self.settings())
        while True:
            try:
                line = input("\nopenbeat> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return
            if not line:
                continue
            try:
                if line.startswith(":"):
                    self.command(line)
                else:
                    self.generate(line)
            except EOFError:
                return
            except (RuntimeError, urllib.error.URLError, OSError) as e:
                print("Error:", e)


def add_song_args(ap):
    """The song options shared by openbeat.py and openbeat_oneshot.py."""
    ap.add_argument("-s", "--style", help="style / sound description, e.g. 'trap, lo-fi'")
    ap.add_argument("--sound", help="what the music should sound like (genre, tempo, instruments, mood); "
                                    "same field as --style, both are joined if given")
    ap.add_argument("-l", "--lyrics", nargs="?", const=True, default=None, metavar="TEXT",
                    help="the lyrics to sing. Alone (no TEXT): the prompt is the lyrics. "
                         "Turns vocals on")
    ap.add_argument("--lyrics-file", metavar="PATH", help="read the lyrics from a file (keeps line breaks)")
    ap.add_argument("--vocals", action="store_true", help="with vocals (default instrumental)")


def add_model_args(ap):
    """--v1 / --v3 (default v2), shared by both scripts."""
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--v1", action="store_true", help='use the v1 API, the site\'s "Model 2" (synchronous)')
    g.add_argument("--v3", action="store_true", help='use the v3 API, the site\'s "Mars" model')


def model_version(a):
    return "v1" if a.v1 else "v3" if a.v3 else "v2"


def resolve_song(a, ap):
    """-> (prompt, style, is_lyrics, instrumental) from the parsed song options.

    The API has two text fields: prompt and style. With lyrics, prompt = the lyrics
    and style = the sound; any free prompt words are then added to the sound.
    Without lyrics and without prompt words, the sound description is also the prompt."""
    words = " ".join(a.prompt).strip()
    sound = ", ".join(x.strip() for x in (a.style, a.sound) if x and x.strip())
    text = None
    if a.lyrics_file:
        text = Path(a.lyrics_file).expanduser().read_text()
    elif isinstance(a.lyrics, str):
        text = a.lyrics
    if text is not None:
        text = text.replace("\\n", "\n").strip()
        if words:
            sound = ", ".join(x for x in (sound, words) if x)
        return text, sound or "electronic", True, False
    if a.lyrics is True:
        if not words:
            ap.error("--lyrics without TEXT needs the lyrics as the prompt")
        return words, sound or "electronic", True, False
    if not words:
        words = sound  # only a sound description: it is the prompt as well
    return words, sound or "electronic", False, not a.vocals


def main():
    ap = argparse.ArgumentParser(
        description="Make music on openbeat.ai from the keyboard.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Getting your token: log in at https://openbeat.ai, open the browser's
developer console (Cmd-Opt-J in Chrome) and run:  localStorage.getItem("token")
Save it without quotes, readable only by you:
  mkdir -p ~/.config/openbeat && pbpaste > ~/.config/openbeat/token && chmod 600 ~/.config/openbeat/token
The token expires; get a new one when the script reports 401.

Examples:
  openbeat.py -t eyJhbGciOi...                  interactive, token on the command line
  openbeat.py                                   interactive
  openbeat.py -s trap "dark trap beat with heavy 808 and eerie bells"   one shot
  openbeat.py --sound "ambient trip-hop, 90 bpm, pads, reverb" --lyrics "don't go breaking my heart"
                                                one shot with vocals""")
    ap.add_argument("prompt", nargs="*", help="generate this once and exit (otherwise interactive)")
    add_song_args(ap)
    add_model_args(ap)
    ap.add_argument("--wav", action="store_true", help="download WAV when available")
    ap.add_argument("--no-play", action="store_true", help="only download")
    ap.add_argument("-o", "--out", default="~/Music/openbeat", help="download folder (default ~/Music/openbeat)")
    ap.add_argument("-t", "--token", help="the bearer token itself (quotes and a 'Bearer ' prefix are stripped)")
    ap.add_argument("--token-file", help="file holding the bearer token")
    ap.add_argument("-v", "--verbose", action="store_true", help="print API replies")
    a = ap.parse_args()
    one_shot = bool(a.prompt or isinstance(a.lyrics, str) or a.lyrics_file)
    prompt, style, is_lyrics, instrumental = resolve_song(a, ap) if one_shot else (None, None, None, None)

    api = Api(load_token(a.token_file, a.token), a.verbose)
    prof = api.call("GET", "/auth/profile")
    user = (prof.get("data") or prof.get("user") or prof) if isinstance(prof, dict) else {}
    name = user.get("name") or user.get("username") or user.get("email") or "?"
    print(f"Logged in as {name}")

    s = Session(api, Path(a.out).expanduser(), play=not a.no_play)
    s.version = model_version(a)
    s.wav = a.wav
    if one_shot:
        s.style, s.lyrics, s.instrumental = style, is_lyrics, instrumental
        try:
            s.generate(prompt)
        except RuntimeError as e:
            raise SystemExit(f"Error: {e}")
    else:
        if a.style or a.sound:
            s.style = ", ".join(x for x in (a.style, a.sound) if x)
        s.instrumental = not a.vocals
        s.lyrics = a.lyrics is True
        s.repl()


if __name__ == "__main__":
    main()
