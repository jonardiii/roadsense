# RoadSense

School-zone safety monitoring for the Bukidnon State University campus gate: it measures vehicle speed with the gate
camera, hears horns with a microphone, reads plates, and records violations with photo, video and sound as evidence.
Drivers get a text, an email and a notification, and can see their records and send an appeal; the Security Services
office reviews everything on the website.

## What is in here

| Folder | What it is |
| --- | --- |
| `web/` | The website (Flask): the administrators' and drivers' app, the API the detector reports to |
| `detector/` | The detector: camera (YOLO vehicle and plate models, EasyOCR), microphone (horn model), speed |
| `roadsense/` | A small stand-in so the website also starts from this folder (`python -m flask --app roadsense run`) |

## Setting it up on a Windows laptop

1. Install Python 3.11 or 3.12 (python.org) and Git (git-scm.com).
2. Run `install_all.bat`. It makes `detector\.venv` and installs everything, PyTorch for the NVIDIA graphics card first.
3. Copy `detector\detector_config.json` from the old laptop (it is never on GitHub: it has the camera's password and
   the detector's API key).
4. Start the website with `web\run_website.bat`, and the detector with `detector\start_detector.bat`.
   `install_autostart.bat` (as administrator) makes Windows start both by itself.

Open the website at `http://localhost:5000` (Face ID and Sign in with Google need that address, not 127.0.0.1).

## Tests

```
cd web
python -m pytest tests
cd ..\detector
python -m pytest tests
```

## Not in this repository

The database, its key and the evidence (`web\instance`), the detector's settings (`detector_config.json`), the Python
environment (`.venv`), logs and datasets. See `.gitignore`.
