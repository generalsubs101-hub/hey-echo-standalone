"""Starts Hey Echo without a console window (double-click, or the sign-in shortcut). Add --settings for the settings window."""
import os
import sys
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
try:
    from heyecho.app import main
    main()
except Exception:
    os.makedirs(os.path.join(ROOT, "runtime"), exist_ok=True)
    with open(os.path.join(ROOT, "runtime", "crash.log"), "a", encoding="utf-8") as f:
        f.write(traceback.format_exc() + "\n")
    raise
