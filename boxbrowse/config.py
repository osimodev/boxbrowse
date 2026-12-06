"""All configuration comes from env vars or flags; nothing box-specific is hardcoded."""
import os
from pathlib import Path

def home() -> Path:
    p = Path(os.environ.get("BOXBROWSE_HOME", "~/.boxbrowse")).expanduser()
    p.mkdir(parents=True, exist_ok=True)
    return p

def run_dir() -> Path:
    p = home() / "run"; p.mkdir(exist_ok=True); os.chmod(p, 0o700); return p

def sock_path(session: str) -> Path:
    return run_dir() / f"{session}.sock"

def downloads_dir() -> Path:
    p = Path(os.environ.get("BOXBROWSE_DOWNLOADS", str(home() / "downloads"))).expanduser()
    p.mkdir(parents=True, exist_ok=True); return p

def usage_path() -> Path:
    return Path(os.environ.get("BOXBROWSE_USAGE", str(home() / "usage.json"))).expanduser()

def hardstop_path() -> Path:
    return Path(os.environ.get("BOXBROWSE_HARDSTOP_FILE", str(home() / "hardstop.txt"))).expanduser()

def protected_dirs():
    """Colon-separated list of profile dirs that `start --launch` must refuse (e.g. other bots' live profiles)."""
    v = os.environ.get("BOXBROWSE_PROTECTED_DIRS", "")
    return [Path(x).expanduser().resolve() for x in v.split(":") if x]

def chrome_path():
    return os.environ.get("BOXBROWSE_CHROME") or None

def _dir(env, default):
    p = Path(os.environ.get(env, str(default))).expanduser()
    p.mkdir(parents=True, exist_ok=True)
    return p

def flows_dir() -> Path:
    return _dir("BOXBROWSE_FLOWS", home() / "flows")

def sites_dir() -> Path:
    return _dir("BOXBROWSE_SITES", home() / "sites")

def sequences_path() -> Path:
    return home() / "sequences.jsonl"

def timing_path() -> Path:
    return home() / "timing.jsonl"
