"""Claude-style computer powers: run commands (PowerShell) and read / write files."""
import os
import subprocess

NO_WINDOW = 0x08000000
LIMIT = 8000          # characters of output sent back to the brain


def run_command(command, timeout=120, cwd=None):
    """Runs a PowerShell command (scripts included) and returns its output and exit code."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                           capture_output=True, text=True, timeout=float(timeout), creationflags=NO_WINDOW,
                           cwd=cwd or os.path.expanduser("~"), encoding="utf-8", errors="replace")
        out = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr.strip() else "")
        out = out.strip() or "(no output)"
        if len(out) > LIMIT:
            out = out[:LIMIT // 2] + f"\n... [{len(out) - LIMIT} characters cut] ...\n" + out[-LIMIT // 2:]
        return f"exit code {r.returncode}\n{out}"
    except subprocess.TimeoutExpired:
        return f"timed out after {timeout} s"


def read_file(path, offset=0, limit=400):
    path = os.path.expandvars(os.path.expanduser(path))
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    part = lines[int(offset):int(offset) + int(limit)]
    body = "".join(f"{i + 1 + int(offset)}\t{l}" for i, l in enumerate(part))
    more = f"\n[{len(lines)} lines in total]" if len(lines) > len(part) else ""
    return (body or "(empty file)")[:LIMIT] + more


def write_file(path, content):
    path = os.path.expandvars(os.path.expanduser(path))
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return f"wrote {len(content)} characters to {path}"


def edit_file(path, old, new):
    path = os.path.expandvars(os.path.expanduser(path))
    text = open(path, encoding="utf-8").read()
    n = text.count(old)
    if n != 1:
        return f"not edited: the text to replace appears {n} times (it must appear exactly once)"
    open(path, "w", encoding="utf-8").write(text.replace(old, new))
    return f"edited {path}"
