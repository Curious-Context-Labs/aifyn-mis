# -*- coding: utf-8 -*-
"""One-time setup for Telegram voice notes (and the dashboard mic): installs faster-whisper and
downloads the Whisper 'small' multilingual model (about 0.46 GB) into app\\models\\small.
After this everything runs offline on this computer. Run via 'INSTALL TELEGRAM VOICE.bat', or by the Windows
installer, which gives the models folder as the second argument (<data folder>\\models)."""
import os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = sys.argv[1] if len(sys.argv) > 1 else "small"
print(f"Python {sys.version.split()[0]} at {sys.executable}\n")
print("Step 1/3 - installing faster-whisper + matplotlib for charts (about 150 MB of packages)...")
r = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "faster-whisper"])
# charts in Telegram replies (optional - answers still work without it)
subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "matplotlib"])
if r.returncode != 0:
    print("\npip could not install faster-whisper. Check the internet connection and try again.")
    sys.exit(1)
print(f"\nStep 2/3 - downloading the Whisper '{MODEL}' model (small = about 460 MB, one time only)...")
dest = os.path.join(sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "models"), MODEL)
try:
    from huggingface_hub import snapshot_download
    snapshot_download(f"Systran/faster-whisper-{MODEL}", local_dir=dest)
except Exception as ex:
    print("\nThe model download failed:", ex)
    sys.exit(1)
print("\nStep 3/3 - checking it works offline...")
try:
    from faster_whisper import WhisperModel
    import numpy as np
    m = WhisperModel(dest, device="cpu", compute_type="int8", local_files_only=True)
    list(m.transcribe(np.zeros(16000, dtype=np.float32), beam_size=1)[0])
    import av  # noqa: F401  (decodes Telegram's .ogg voice notes; bundles FFmpeg)
except Exception as ex:
    print("\nInstalled, but the check failed:", ex)
    sys.exit(1)
print(f"\nDone. Voice is ready ({dest}). Restart the MIS (close its window and open it again).")
