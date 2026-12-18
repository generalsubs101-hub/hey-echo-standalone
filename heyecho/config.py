"""Settings: config.toml for choices, .env / environment for keys."""
import os
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNTIME = os.path.join(ROOT, "runtime")
SCRIPTS = os.path.join(ROOT, "scripts")
os.makedirs(RUNTIME, exist_ok=True)


def load_env(path=os.path.join(ROOT, ".env")):
    """Minimal .env reader: KEY=value lines. Real environment variables win."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if v and not os.environ.get(k):
                os.environ[k] = v


def read_env_file(path=os.path.join(ROOT, ".env")):
    out = {}
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def load(path=os.path.join(ROOT, "config.toml")):
    load_env()
    if not os.path.exists(path):            # first run: start from the shipped defaults (your copy stays private)
        import shutil
        shutil.copy(os.path.join(ROOT, "config.default.toml"), path)
    with open(path, "rb") as f:
        return tomllib.load(f)


def log(msg, name="heyecho.log"):
    import time
    with open(os.path.join(RUNTIME, name), "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + msg + "\n")
