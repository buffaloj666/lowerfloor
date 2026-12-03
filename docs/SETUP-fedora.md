# Dev environment setup: Fedora 45 (KDE Plasma)

This gets you from a stock Fedora 45 KDE install to running the LowerFloor
download manager from source. Takes about 15 minutes.

## 1. Update the system

```bash
sudo dnf upgrade --refresh
```

Reboot if a new kernel or Plasma update was installed.

## 2. Install base tools

```bash
sudo dnf install git gh uv python3 python3-devel gcc xcb-util-cursor
```

What each is for:

- **git / gh**: version control and the GitHub CLI.
- **uv**: fast Python package and virtualenv manager. It also installs
  Python versions, so we are not tied to whatever Fedora ships.
- **python3-devel / gcc**: only needed if a dependency has to build from source.
- **xcb-util-cursor**: Qt needs it when running under X11/XWayland. Harmless on Wayland.

### Optional: ffmpeg with x265 (for "Compress files after downloading")

Fedora's own `ffmpeg-free` doesn't include the x265 encoder. Get the full
ffmpeg from RPM Fusion:

```bash
sudo dnf install https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm
sudo dnf swap ffmpeg-free ffmpeg --allowerasing
ffmpeg -hide_banner -encoders | grep libx265   # should print a line
```

## 3. Configure git and GitHub

```bash
git config --global user.name "Your Name"
git config --global user.email "you@example.com"
git config --global init.defaultBranch main
gh auth login        # choose GitHub.com, HTTPS, log in with browser
```

## 4. Install an editor

**VS Code (recommended)**, from Microsoft's RPM repo. Use the RPM rather than
the Flatpak: the Flatpak sandbox can't see your project's virtualenv without
extra work.

```bash
sudo rpm --import https://packages.microsoft.com/keys/microsoft.asc
echo -e "[code]\nname=Visual Studio Code\nbaseurl=https://packages.microsoft.com/yumrepos/vscode\nenabled=1\ngpgcheck=1\ngpgkey=https://packages.microsoft.com/keys/microsoft.asc" \
  | sudo tee /etc/yum.repos.d/vscode.repo
sudo dnf install code
```

Then install these extensions: **Python** (ms-python.python),
**Ruff** (charliermarsh.ruff), **Qt for Python** (seanwu.vscode-qt-for-python, optional).

PyCharm Community also works well (`flatpak install flathub com.jetbrains.PyCharm-Community`
or the JetBrains Toolbox).

## 5. Get the code

The code is in a private GitHub repo. `gh` uses the login from step 3:

```bash
mkdir -p ~/src && cd ~/src
gh repo clone buffaloj666/lowerfloor
cd lowerfloor
```

## 6. Create the Python environment

We pin Python 3.13 because PySide6 wheels always support it, while brand-new
Python releases can take a while to get Qt wheels.

```bash
uv python install 3.13
uv sync            # creates .venv and installs app + dev dependencies from pyproject.toml
```

## 7. Run it

```bash
uv run lowerfloor --site demo   # GUI with an offline fake catalog (safe to play with)
uv run lowerfloor               # GUI against the real site (adapter not written yet)
uv run pytest              # runs the tests
uv run ruff check .        # lint
```

Point VS Code at the interpreter: Ctrl+Shift+P → "Python: Select Interpreter" → `.venv/bin/python`.

## 8. Credential storage (nothing to install)

The app stores your site password with the `keyring` library. On Plasma 6,
KWallet provides the standard Secret Service API, so it works out of the box.
The first save may pop a KWallet prompt; allow it.

## 9. Browser cookie import notes

The app can reuse your logged-in browser session instead of your password:

- **Firefox**: read from the profile you used most recently. The app looks in
  `~/.config/mozilla/firefox` (newer Firefox), `~/.mozilla/firefox`, and the
  Flatpak and Snap locations. If import fails, close Firefox and try again.
- **Chrome / Chromium / Brave**: cookies are encrypted with a key kept in
  KWallet. Import usually works, but if it fails use the fallback below.
- **Fallback, any browser**: export a `cookies.txt` file (Netscape format) with
  an extension such as "Get cookies.txt LOCALLY", then choose
  *File → Import cookies.txt* in the app.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `qt.qpa.plugin: Could not load the Qt platform plugin "xcb"` | `sudo dnf install xcb-util-cursor`, or run with `QT_QPA_PLATFORM=wayland` |
| `uv: command not found` | `sudo dnf install uv`, or `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| keyring error "No recommended backend" | Make sure KWallet is enabled: System Settings → KDE Wallet |
