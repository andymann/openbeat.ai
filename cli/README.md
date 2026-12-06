# openbeat: make music on openbeat.ai from the terminal

Two Python 3 scripts (standard library only) that use your [openbeat.ai](https://openbeat.ai) account to generate tracks without the website.

| Script | What it does |
|---|---|
| `openbeat.py` | Interactive: type a prompt, press Enter, and the track is generated, downloaded and played (`afplay`). Also does one-shot runs. |
| `openbeat_oneshot.py` | Makes one track, downloads it, prints the file path on stdout and exits. Never plays it. Needs `openbeat.py` in the same folder. |

openbeat.ai has no public API documentation. The endpoints below come from the website's own JavaScript bundle (`https://openbeat.ai/assets/index-*.js`, read 2026-12-02), so they can change without notice.

## Token

The scripts authenticate with the bearer token the website keeps in `localStorage["token"]`:

1. Log in at https://openbeat.ai.
2. Open the browser console (Cmd-Opt-J in Chrome) and run `localStorage.getItem("token")`.
3. Copy the value without the quotes.

The scripts look for it in this order:

| Order | Source |
|---|---|
| 1 | `-t` / `--token TOKEN` (quotes and a `Bearer ` prefix are removed) |
| 2 | `--token-file PATH` |
| 3 | `OPENBEAT_TOKEN` environment variable |
| 4 | `~/.config/openbeat/token` |

To save it once:

```bash
mkdir -p ~/.config/openbeat && pbpaste > ~/.config/openbeat/token && chmod 600 ~/.config/openbeat/token
```

The token expires. On `401 Unauthorized`, copy a fresh one. A token passed with `-t` ends up in your shell history.

## Examples

Instrumental from a sound description:

```bash
python3 cli/openbeat_oneshot.py --sound "Instrumental Hawaiian island theme, relaxed slow-tempo swaying groove"
```

Separate sound and lyrics (vocals are turned on automatically; `\n` starts a new line):

```bash
python3 cli/openbeat_oneshot.py --sound "ambient trip-hop, 90 bpm, lush pads, lots of reverb" \
  --lyrics "don't go breaking my heart\nI couldn't if I tried" --wav
```

Lyrics from a file, with the Mars model:

```bash
python3 cli/openbeat_oneshot.py --v3 --sound "acoustic folk, warm" --lyrics-file song.txt
```

Interactive:

```bash
python3 cli/openbeat.py
```

## Parameters

| Parameter | Value | Default | What it does |
|---|---|---|---|
| `prompt` | text | | What to make. With `--lyrics TEXT` it is added to the sound description. Optional when `--sound` is given |
| `--sound TEXT` | text | | What the music sounds like (genre, tempo, instruments, mood). Sent as `style`; without lyrics and prompt it is also the prompt |
| `-s`, `--style TEXT` | text | `electronic` | Same field as `--sound`; both are joined if given |
| `-l`, `--lyrics [TEXT]` | text or nothing | | Lyrics to sing. Alone: the prompt is the lyrics. Turns vocals on |
| `--lyrics-file PATH` | file | | Lyrics from a file, line breaks kept |
| `--vocals` | flag | off | With vocals (default instrumental) |
| `--v1` | flag | | v1 API, the site's "Model 2" (synchronous) |
| `--v3` | flag | | v3 API, the site's "Mars" model |
| `--wav` | flag | MP3 | Download WAV when available |
| `-o`, `--out DIR` | folder | `~/Music/openbeat` | Download folder |
| `--timeout SEC` | seconds | `900` | How long to wait for the track (one-shot only) |
| `-t`, `--token`, `--token-file` | | | See [Token](#token) |
| `-v`, `--verbose` | flag | off | Print the raw API replies to stderr |
| `--no-play` | flag | off | Download only (`openbeat.py` only) |

Prompts and lyrics need at least 10 characters (the website's rule).

`openbeat_oneshot.py` exit codes: `0` track saved (path on stdout), `1` error (401, 403 daily limit, server error, timeout), `2` bad arguments.

Interactive commands: `:sound`/`:style TEXT`, `:lyrics TEXT` (sing now), `:lyrics on|off`, `:vocals on|off`, `:v1`/`:v2`/`:v3`, `:wav on|off`, `:list`, `:get N`, `:play`, `:settings`, `:help`, `:quit`.

## API (as used by the website)

| Call | Body / reply |
|---|---|
| `POST /api/music/generate/v2` (default) | `{prompt, style, make_instrumental, vocal_only, isLyricsPrompt}` → `{success, data: {task_id}}` |
| `POST /api/music/generate` (`--v1`) | same body → `{data: {conversion_path_1, ...}}` when done |
| `POST /api/music/v3/generate` (`--v3`) | same body → `{success, data: {task_id}}` |
| `GET /api/tracks/my-tracks?page=1&limit=N` | your tracks; `conversion_path_1` = MP3, `conversion_path_wav_1` = WAV |
| `GET /api/auth/profile` | the logged-in user |

All calls send `Authorization: Bearer <token>`. The website gets completion events over socket.io (`https://api.openbeat.ai`). The scripts poll `my-tracks` every 8 s instead and take the first new track that has audio.

With lyrics, `prompt` carries the lyrics and `style` the sound description; the text endpoints have no other text fields.

## Known issues

- `HTTP 502 Error starting music generation` comes from openbeat.ai's server (seen 2026-12-03 on v2). Retry later or try `--v1` / `--v3`.
- Only an invalid token (401) and mocked API replies have been tested so far, not a full generation.
