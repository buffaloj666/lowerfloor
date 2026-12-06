# LowerFloor architecture

## Stack

| Piece | Choice | Why |
|---|---|---|
| Language | Python 3.13 | Fast to iterate, great HTTP and parsing libraries, runs everywhere |
| GUI | PySide6 (Qt 6) | Native-feeling on KDE, Windows and macOS; official Qt binding, LGPL |
| HTTP | httpx | Cookie jars, HTTP/2, streaming downloads, timeouts |
| HTML parsing | selectolax | Fast, if the site needs page parsing rather than a JSON API |
| Secrets | keyring | KWallet / Windows Credential Manager / macOS Keychain |
| Cookie import | browser-cookie3 + cookies.txt | Reuse an existing logged-in browser session |
| Paths | platformdirs | Correct config/cache dirs per OS |
| Packaging | PyInstaller (per-OS builds via GitHub Actions); Flatpak later | One-file installers for Windows/macOS, Flatpak fits Fedora |
| Tooling | uv, ruff, pytest, pytest-qt | |

Alternatives considered: Tauri/Rust (smaller binaries, but slower to build
features in), Electron (heavy), C++/Qt (more code for the same result).

## Layers

```
src/lowerfloor/
  core/            # no Qt imports; fully unit-testable
    models.py      # Video, SearchQuery, SearchPage, DownloadOption
    site.py        # SiteClient interface + registry (one adapter per site)
    auth.py        # credential login, keyring storage, cookie import
    downloads.py   # DownloadManager: queue, concurrency limit, resume, retries
    ratelimit.py   # polite request pacing for search/metadata calls
  sites/
    kink.py        # Kink adapter: search + resolve member download links
    demo.py        # offline fake catalog for UI work and tests
  ui/              # Qt only; talks to core through signals
    main_window.py # search panel, results table, queue panel
    results_model.py  # checkable table model
    workers.py     # runs core calls off the GUI thread
                   # (options persist via QSettings: destination, concurrency)
```

Rules that keep it extensible:

1. **The UI never makes HTTP calls.** It asks a `SiteClient` for results and
   hands `DownloadOption`s to the `DownloadManager`.
2. **Site specifics live in one adapter.** Search URL shapes, HTML/JSON parsing
   and how to find the member download link are all in `sites/kink.py`. If the
   site changes, that is the only file to touch.
3. **Downloads are generic.** The manager just streams an authenticated URL to
   disk. It knows nothing about the site.

## Versions

The package version comes from the latest git tag (hatch-vcs): on a tagged
commit `v0.4` it is `0.4`; later commits get a development version such as
`0.5.dev3+g1a2b3c4`. Release AppImages are named after the tag itself
(`LowerFloor-<tag without v>-x86_64.AppImage`). CI checks out full history so
the tags are available.

## Look and feel

`ui/theme.py` gives the app a Material-style violet theme in light and dark
versions: one Qt stylesheet filled in from a small colour table (`PALETTES`),
drawn with Qt's Fusion style so it looks the same on every OS. *View → Theme*
switches between **System** (the default; follows the desktop's light/dark
setting, live), **Light** and **Dark**, and the choice is saved. The small
check/arrow icons are generated as SVGs in the cache folder.

## Download manager behaviour

- Concurrency limit, default **2**, changeable while running.
- Writes to `name.part`, renames on completion; resumes with HTTP `Range` if
  the server supports it.
- Retries transient failures with exponential backoff (max 3).
- Skips files that already exist with the expected size, or whose `.x265` version exists.
- **Add to Queue** only adds; nothing starts until **Process / Resume**. Once
  the queue is running, newly added items start as slots free up.
- **Pause** holds downloads (the connection is closed; they resume from the
  `.part` file with `Range`) and suspends ffmpeg (SIGSTOP/SIGCONT, or
  NtSuspendProcess on Windows). Items show *Paused*.
- **Stop** ends all work. Interrupted downloads go back to *Queued* and start
  over (the `.part` file is deleted); a file that was compressing keeps its
  download and shows *Queued to compress*, and its encode starts over.
- **Clear Completed** removes *Done* and *Already exists* items. With
  compression on, an item is only *Done* after it has been compressed.
  **Clear Download Queue** stops everything and empties the queue.
- Right-click an item (or several selected items) and choose **Remove from
  queue**. A running item is stopped first and its partial download deleted;
  a finished download stays on disk.
- **Process / Resume** asks for confirmation when no account is signed in
  and some items still need downloading.
- The queue is saved to `queue.json` in the app's data folder
  (`~/.local/share/lowerfloor/` on Linux) whenever an item changes state, and
  restored at startup with the same rules as Stop. The queue does not start by
  itself after a restart.
- Filenames from a template, default `{channel}/{date} - {title} - {first 4 performers} ({quality}).{ext}`, e.g. `Sex And Submission/2026-08-28 - Title - Iris Leon, Codey Steele (4K).mp4`. Long titles are shortened to keep names under 200 characters.
- Queue columns: **Speed** (MB/s while downloading, where 1 MB = 1,000,000 bytes; frames per second while compressing) and **Time Remaining**. Both use the rate over the last 5 seconds (`RateMeter`). During pass 1 of a two-pass encode, the estimate assumes pass 2 takes as long as pass 1, so it can jump when pass 2 starts. Progress bars show two decimal places.

## Optional compression

"Compress files after downloading" re-encodes each finished file with ffmpeg's
libx265, keeping resolution, frame rate and audio (copied). The *Encoding
options* section sets how:

- **Preset**: ultrafast … placebo (default Medium).
- **Encode type**:
  - *Variable Bit Rate (Ratio)* (default): a % of the source video bitrate, 60% by default.
  - *Variable Bit Rate*: a fixed kb/s target.
  - *CRF*: constant quality, 0 to 51 (default 28).
- **Two-pass**: VBR modes only. The Compress bar fills blue for pass 1, then green over it for pass 2.
- **Turbo first pass**: available when two-pass is on. Pass 1 runs with x265's fast first-pass settings (`slow-firstpass=0`); pass 2 still uses the chosen preset. Saves the most time on the slower presets.

Settings are read when each file starts compressing. It runs through
`DownloadManager.post_process` (`core/encode.py`):

- Up to "Encodes" compressions at a time (default 1, `max_encodes`), in the
  order downloads finish.
- A finished download keeps its download slot while it waits to be
  compressed, and frees it when its compression starts. So downloads never
  run more than "Simultaneous" files ahead of compression.
- It writes `name.encoding.mp4`, then replaces the original with
  `name.x265.mp4` only on success, so re-encoded files are easy to spot.
- ffmpeg runs at lower CPU priority. It uses the system's ffmpeg, which must
  include libx265.

## Being a good citizen

- Only uses the site's own member download links, with the user's own session.
  No DRM or paywall circumvention.
- Search/metadata requests are paced (default about 1 request per second) and
  results are cached briefly, so browsing doesn't hammer the site.
- A clear User-Agent, honouring `Retry-After` and backing off on 429/503.
- The user should check the site's terms of service for rules about
  automated tools before relying on this.

## How the Kink adapter works

Worked out from pages the account owner saved from their own session
(trimmed, sanitized copies live in `tests/fixtures/`).

| Need | Where it comes from |
|---|---|
| Search / browse | `/shoots?q=…&channelIds=<slug>&sort=published&page=N` (channel slug is the name with spaces and punctuation removed, e.g. `sexandsubmission`) |
| Browse a performer | `/model/<id>/<slug>?page=N` when the user pastes a model-page URL or ID; otherwise the name goes into `q` |
| Tags | One `tagIds=<id>` field per tag, as the site's own filter form sends them. Typed words that aren't a known tag go into `q` |
| Channel and tag dropdowns | `/channels` and `/tag`: each card's favorite button has `data-type="channel"` / `"tag"` and `data-id` (the `channelIds` / `tagIds` value). Loaded after sign-in and cached in `~/.cache/lowerfloor/kink-lists.json` |
| Date range | Filtered on our side, because listings don't take dates |
| Result cards | `div.shoot-thumbnail`: title, performers, channel, date |
| Page count | The `.pagination` links' `data-page` values |
| Qualities + download link | Shoot page `#downloadOptions[data-downloads]`: 4K / 1080p / 720p / 480p, each with `/shoot/<id>/download?filename=<id>_shoot_<quality>.mp4` |
| Tags and full metadata | Shoot page `data-setup` JSON |
| Signed in? | The `kinky.sess` cookie from the user's browser |

Password sign-in is not implemented yet (the login form hasn't been looked at).
Use *Account → Use browser session* or *Import cookies.txt*.

Never commit full saved pages or HAR files: they contain the account's session
cookie, CSRF token and signed CDN links. `*.har` is git-ignored.
