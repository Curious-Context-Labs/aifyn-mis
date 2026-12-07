# Windows installer (WORKPLAN P2-8)

Built in CI (job **windows installer** in `.github/workflows/tests.yml`) and uploaded as the artifact
`aifyn-mis-installer`. To build by hand on Windows: install Python 3.12 (x64) and Inno Setup 6, then from the repo
root run `powershell -ExecutionPolicy Bypass -File installer\build.ps1`. Output: `installer\Output\AiFyn-MIS-Setup-<version>.exe`.

| What | Where |
|---|---|
| Python 3.12 (embeddable) + fastapi, uvicorn, pydantic, cryptography, pip | `%ProgramFiles%\AiFyn\MIS\python` |
| The app | `%ProgramFiles%\AiFyn\MIS\versions\<version>` (updates add folders here, P2-7) |
| Launcher + `current.json` + `install.json` | `%ProgramFiles%\AiFyn\MIS` |
| Data (books copy, settings, activity log) | `%ProgramData%\AiFyn\MIS\data` (`AIFYN_DATA_DIR`) |
| Start-up | Task Scheduler entry "AiFyn MIS": at boot, hidden, as SYSTEM, restarts every minute on failure |
| Shortcut | Desktop "MIS Tool by AiFyn" → http://127.0.0.1:8766/v2 |
| Optional components | Voice (faster-whisper) and chart pictures (matplotlib): downloaded with pip during install |

- **Older install (29 Nov build):** the installer looks for `…\app\data\mis_warehouse.db` in Desktop, Documents,
  Downloads, OneDrive, the user folder and the top of each drive (3 levels deep), and copies the newest one's data
  folder into the new data folder if that has no books yet. The old folder is never changed or deleted.
- **Uninstall:** removes the program and the start-up entry; asks whether to remove the data too (default **No**;
  a silent uninstall always keeps it).
- **Signing:** CI signs only when the secrets `WINDOWS_CERT_PFX_BASE64` and `WINDOWS_CERT_PASSWORD` exist
  (NEEDED_FROM_OWNER #7). Unsigned builds work but Windows SmartScreen warns.
- **CI smoke test:** silent install → `/v2` answers 200 → silent uninstall → start-up entry gone, data kept.
