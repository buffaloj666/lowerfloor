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

## Download manager behaviour

- Concurrency limit, default **2**, changeable while running.
- Writes to `name.part`, renames on completion; resumes with HTTP `Range` if
  the server supports it.
- Retries transient failures with exponential backoff (max 3).
- Skips files that already exist with the expected size.
- Filenames from a template, default `{channel}/{date} - {title}.{ext}`.

## Being a good citizen

- Only uses the site's own member download links, with the user's own session.
  No DRM or paywall circumvention.
- Search/metadata requests are paced (default about 1 request per second) and
  results are cached briefly, so browsing doesn't hammer the site.
- A clear User-Agent, honouring `Retry-After` and backing off on 429/503.
- The user should check the site's terms of service for rules about
  automated tools before relying on this.

## What we need from the site (next step)

We don't yet know the exact URLs and page structure for search, filters and
download links. The quickest way to learn them is a capture from Josh's own
logged-in browser session: in Firefox, open DevTools → Network, do a search,
open a video page and click a download link, then *Save All As HAR*. Strip
cookies/passwords before sharing (or share just the request URLs and a saved
copy of the search and video pages). From that we write `sites/kink.py`.
