# -*- coding: utf-8 -*-
"""Local voice input (optional, offline only).
Moved from mis.py unchanged (WORKPLAN P1-2)."""
import os
import threading
from web_core import CFG, DATA, HERE


# ---------------------------------------------------------------- local voice (optional, offline only)
_WHISPER = {"model": None, "err": None}
_WHISPER_LOCK = threading.Lock()


def voice_status():
    if str(CFG.get("voice", "auto")).lower() == "off":
        return {"available": False, "reason": "Voice input is switched off in config.json"}
    import importlib.util
    if importlib.util.find_spec("faster_whisper") is None:
        return {"available": False, "reason": "Install faster-whisper (pip install faster-whisper) and a model to enable offline voice input"}
    # an installed MIS keeps the model in the data folder, so updates don't lose it
    mdir = os.path.join(DATA if os.environ.get("AIFYN_DATA_DIR") else HERE, CFG.get("whisper_model_dir", "models"))
    return {"available": True, "model": CFG.get("whisper_model", "small"), "model_dir": mdir, "err": _WHISPER["err"]}


def _decode_audio(audio_bytes):
    """Any voice recording (webm, ogg/opus, m4a, mp3, wav) -> 16 kHz mono float32 for Whisper.
    Uses PyAV (installed with faster-whisper; it bundles FFmpeg). Works with old and new PyAV
    versions (faster-whisper's own loader breaks on PyAV 15+)."""
    import io, av, numpy as np
    rs = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
    buf = io.BytesIO()
    with av.open(io.BytesIO(audio_bytes), mode="r") as c:
        frames = c.decode(audio=0)
        while True:
            try:
                fr = next(frames)
            except StopIteration:
                break
            except av.error.InvalidDataError:
                continue
            fr.pts = None
            for o in rs.resample(fr):
                buf.write(o.to_ndarray().tobytes())
        for o in rs.resample(None):
            buf.write(o.to_ndarray().tobytes())
    return np.frombuffer(buf.getvalue(), dtype=np.int16).astype(np.float32) / 32768.0


def _whisper_model():
    st = voice_status()
    if not st["available"]:
        raise RuntimeError(st["reason"])
    with _WHISPER_LOCK:
        if _WHISPER["model"] is None:
            from faster_whisper import WhisperModel
            name = CFG.get("whisper_model", "small")
            local = os.path.join(st["model_dir"], name)
            # local_files_only: never download anything at run time - audio and models stay on this PC
            _WHISPER["model"] = WhisperModel(local if os.path.isdir(local) else name, device="cpu", compute_type="int8",
                                             download_root=st["model_dir"], local_files_only=True)
    return _WHISPER["model"]


def voice_model_ready():
    """Telegram: faster-whisper installed AND the model files are on this PC."""
    st = voice_status()
    if not st["available"]:
        return False
    name = CFG.get("whisper_model", "small")
    return os.path.isfile(os.path.join(st["model_dir"], name, "model.bin")) or _WHISPER["model"] is not None


def voice_transcribe_tg(audio_bytes, prompt=""):
    """Telegram voice note -> English question text. Whisper 'translate' turns Hindi / Hinglish
    speech into English the Q&A understands ("Alpha ka cash kitna hai" -> "How much is Alpha's cash?");
    English speech comes back as it was said. The prompt (company names + common question words)
    helps it spell names and accounting words right."""
    try:
        m = _whisper_model()
        segs, info = m.transcribe(_decode_audio(audio_bytes), task="translate", beam_size=1, vad_filter=True,
                                  initial_prompt=prompt or None)
        return {"ok": True, "text": " ".join(s.text.strip() for s in segs).strip(), "language": getattr(info, "language", "")}
    except Exception as ex:
        _WHISPER["err"] = f"{type(ex).__name__}: {ex}"
        return {"ok": False, "error": _WHISPER["err"]}


def voice_transcribe(audio_bytes):
    st = voice_status()
    if not st["available"]:
        return {"ok": False, "error": st["reason"]}
    try:
        segs, info = _whisper_model().transcribe(_decode_audio(audio_bytes), beam_size=1, vad_filter=True)
        text = " ".join(s.text.strip() for s in segs).strip()
        return {"ok": True, "text": text, "language": getattr(info, "language", "")}
    except Exception as ex:
        _WHISPER["err"] = f"{type(ex).__name__}: {ex}"
        return {"ok": False, "error": "Voice model not available offline: " + _WHISPER["err"]}
