# LowerFloor

Cross-platform (Linux, Windows, macOS) download manager for videos that a paid
subscription already offers as member downloads. It uses only the site's own
authenticated download links. No DRM or paywall circumvention.

- Setup on Fedora: [docs/SETUP-fedora.md](docs/SETUP-fedora.md)
- Design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

```bash
uv sync
uv run lowerfloor              # sign in to the site in Firefox first, then
                               # Account > Use browser session > Firefox
uv run lowerfloor --site demo  # offline fake catalog
```
