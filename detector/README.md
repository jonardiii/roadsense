# RoadSense detector

Watches the camera, measures vehicle speed, reads licence plates, and sends violations (with a photo)
to the web system. Detects horns from a microphone too, and matches them to the vehicle in view.

Put this folder next to the `web` folder:

```
roadsense-web/
  web/
  detector/
```

## 1. Install (Windows, in a new terminal in the `detector` folder)

```
python -m venv .venv
.venv\Scripts\activate
```

**Install PyTorch with GPU support first.** If you skip this, the next command installs a CPU-only
PyTorch on Windows and everything runs slowly. Get the current command for your CUDA version from
pytorch.org (Windows, Pip, CUDA). It looks like this, on one line:

```
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu124
pip install -r requirements.txt
pip install flask
python -c "import torch; print(torch.cuda.is_available())"
```

The last line must print `True`. (Flask is only needed by the tests that start the real web system.)

**Check the preview window works.** The OCR package installs a second copy of OpenCV without window
support, which can break `calibrate.py` and `--preview`. Test it:

```
python -c "import cv2; cv2.namedWindow('t'); cv2.destroyAllWindows(); print('windows ok')"
```

If that prints an error ("The function is not implemented"), fix it with:

```
pip uninstall -y opencv-python-headless
pip install --force-reinstall --no-deps opencv-python
```

## 2. Check the code (no camera needed)

```
python -m unittest discover -s tests -v
```

The first run downloads the OCR models (about 100 MB), so it takes a minute longer. Every test should pass.

## 3. Mark the speed zone on the road

Mark a rectangle on the road with chalk or cones, about 3 m wide and 6 to 8 m long, with the long
side along the road. Measure both sides with a tape. With the camera mounted where it will stay:

```
python calibrate.py --source "rtsp://USER:PASSWORD@CAMERA_IP:554/stream1" --width 3 --length 6
```

Click the four corners in this order, as the camera sees them: near-left, near-right, far-right,
far-left. Press S to save, then open `calibration_preview.png` and check that the yellow zone sits
on your marks and the white lines are one metre apart on the road. Repeat if the camera moves.

**Keep the whole zone inside the frame**, where vehicles are fully visible. A vehicle cut off by the
edge of the picture has a box that moves slower than the vehicle itself. The detector ignores such
frames, but it can only measure what it sees, so leave margin around the zone.

The Tapo camera's RTSP address and account are set in the Tapo app (Camera settings, Advanced
settings, Camera account). Use `stream2` (lower resolution) if the laptop struggles with `stream1`.

## 4. Plate reading

Plate reading needs a model trained to find plates. Without one, violations are still sent, with
the photo, and the administrator reads the plate by eye.

**Get data.** Your references list two plate datasets:
- Roboflow "Philippine license plates" (University of Southeastern Philippines). Open the dataset
  page, choose Download Dataset, format **YOLOv11**, and unzip it to `data/roboflow_ph`.
- Kaggle "Car License Plate Detection" by andrewmvd. Unzip it so you have an `images` and an
  `annotations` folder, then convert it:
  `python prepare_dataset.py voc --images kaggle/images --annotations kaggle/annotations --out data/kaggle`
  (These are not Philippine plates, so they help the model find plates in general, not read ours.)
- **Your own camera, which matters most.** Take the video of passing vehicles, then:
  `python extract_frames.py --video clip.mp4 --out data/own_raw --every 5`
  Upload those frames to Roboflow or CVAT, draw a box around every plate, and export as YOLOv11
  to `data/own_frames`. Aim for 200 to 300 labelled frames.

**Combine and train.** Your own frames are repeated 3 times so they count for more:

```
python prepare_dataset.py merge --inputs data/kaggle data/roboflow_ph data/own_frames --repeats 1 1 3 --out data/plates
python train_plate_model.py --data data/plates/data.yaml
```

Training prints precision, recall and mAP on images it never trained on. Put those numbers in
Chapter 4. Then set `"plate_model": "models/plate.pt"` in `detector_config.json`.

**How a plate is read.** For each vehicle the detector finds the plate on every second frame, skips
tiny or blurry views, and reads the characters with OCR. It fixes letter and digit mix-ups using
the Philippine plate formats (for example `ABC1Z34` becomes `ABC1234`), then votes character by
character across all frames of that vehicle. A plate that matches a registered, verified plate
(fetched from the web system) gets a small boost, and a one-character difference is corrected to the
registered plate only if some frame actually saw that character.

The result has a confidence from 0 to 1. At or above `min_plate_confidence` (default 0.6) the plate
is sent and the web system links the violation to the driver and sends the SMS. Below it, the
violation is sent **without** a plate, and the photo shows `plate unclear: ABC1234?` so the
administrator can read it. This is deliberate: a wrong plate would send an SMS to the wrong person.

### If you cannot download the datasets

You do not need them to get started. Train on your own labelled frames only: label 300 to 500 frames
from your camera with a free tool (CVAT at cvat.ai, or LabelImg, which runs on your laptop and needs no
account), export as YOLO, and run:

```
python prepare_dataset.py merge --inputs data/own_frames --repeats 1 --out data/plates
python train_plate_model.py --data data/plates/data.yaml
```

The model starts from pretrained YOLO11 weights, so a few hundred frames of your own camera is enough to
find plates on your road. More data from other sources only helps it find plates in unusual conditions.

## Live feed on the website

While the detector runs it serves the live feed at `http://localhost:5001` (set `live_port` in
`detector_config.json`, 0 turns it off). In the web system, open Settings, put that address in
**Live feed address**, then open **Live feed**.

The feed carries the annotated picture **and the external microphone's sound, in step with each
other** (the sound is delayed by `video_lag_s` to match the camera's picture). Like CCTV or YouTube
Live, it can be paused, rewound up to `live_dvr_minutes` (30 by default), and sent back to now with
the **LIVE** button; the time shown is the clock time of what is on screen. The last minutes are kept
in the `live` folder and older pieces are deleted as new ones arrive, so it stays at about 2 to 4 MB a
minute (about 60 to 120 MB for 30 minutes). Set `"live_sound": false` for the picture alone. Below the
picture the page says where the camera and the microphone stand ("Camera and microphone are online",
"Camera is online, microphone is offline (reconnecting)", and so on).

It listens on this laptop only. Set `"live_host": "0.0.0.0"` to let other devices on your network
watch, but the picture shows plates and people and the sound may carry voices, so do that only on a
network you trust.

## Two cameras: a plate camera (Tapo C246D)

A second, zoomed-in camera can read plates while the main camera does everything else. The Tapo C246D
has both in one body: a wide lens (2.8 mm, `stream1`) and a telephoto lens (6 mm, `stream6`) that sees
about twice as close, so a motorcycle's small plate has about twice the pixels each way.

- The **wide lens is the main camera** (`source`): it finds, tracks and times every vehicle, and its
  picture is the evidence photo, exactly as with one camera. The speed calibration is done on it.
- The **telephoto lens is the plate camera** (`plate_source`): it only reads plates. Aim it, inside the
  wide view, at the spot where vehicles pass nearest (for a camera that sees the backs of vehicles: just
  after they pass it). Save that position as a preset in the Tapo app and turn **off** auto-tracking,
  patrol and privacy mode, so it never moves by itself.

```json
"source": "rtsp://CAMERA-USERNAME:CAMERA-PASSWORD@CAMERA-IP-ADDRESS:554/stream1",
"plate_source": "rtsp://CAMERA-USERNAME:CAMERA-PASSWORD@CAMERA-IP-ADDRESS:554/stream6",
```

Both use the same camera account. Plate reading must be on (`plate_model`).

**How it knows which vehicle is which.** The detector finds where the plate camera looks inside the main
picture by matching the two pictures (the same kerb, gate and markings in both), and does it again every
minute, so a lens that was nudged is followed. Each vehicle the plate camera sees is placed on the main
picture at the same moment and gets the number of the main camera's vehicle in that place. Its plate
readings then join that vehicle's vote with the main camera's own. A vehicle that cannot be linked
surely (two vehicles side by side in that spot) is not linked: the main camera reads its plate alone.

**Check the aim** after mounting or moving the camera, in daylight:

    python platecam_check.py --config detector_config.json

It saves `platecam_check.jpg`: the main picture with the plate camera's view outlined, and the plate
camera's picture beside it. It also prints a `plate_cam_area` line. Copy that into the config: the
detector uses it only when it cannot match the two pictures by itself (at night, for example).

**Live feed online.** The live feed is made twice by the same ffmpeg: the camera's own picture for this laptop,
and a lighter copy for anyone watching from outside it (online through Tailscale Funnel, a phone), 960 wide, more
compressed and in 2-second pieces (`live_online_width`, `live_online_crf`, `live_online_segment_s`; 0 for no copy).
The website picks the copy by itself for online viewers, who see the feed a few seconds later, without it stopping
to load; this laptop sees the full picture about 2 s behind.

**Evidence photos.** Like a traffic enforcement camera, each photo keeps the whole picture and gets a data strip
under it: the violation (SPEEDING or HONKING), what was measured, the date and time, the place (`"site_name"` in the
config, e.g. "BukSU Vehicle Entrance") and the plate. On the picture there are only small labels: which camera, and
the vehicle's type at its box. The text is set in Inter (in `detector/fonts`, SIL Open Font License).

**What you see.** The live feed shows both cameras side by side, the same size, half the picture each
(`"live_layout": "side"`, the default): the wide camera on the left (named "WIDE CAMERA": it finds the vehicles
and measures their speed) and the telephoto camera on the right ("TELEPHOTO CAMERA": it reads the plates), as
rounded tiles on black the way FaceTime on a Mac shows two people, so neither covers the other. The wide camera's
picture shows every vehicle, its speed and its plate, whichever camera read the plate: boxed where this camera sees
it, or, read only by the plate camera, in a yellow capsule under the vehicle. The plate camera's picture boxes the
plates it reads. A plate's box moves with its vehicle (a sure plate is not read again).

The website's Live Feed shows **All in One** (the wide camera across the frame, with everything on it,
as when one camera did everything), **Side by Side**, or **Plate** (the plate camera across the frame). Only the
picture in that browser changes: the detector always watches both cameras, so speeds, tracking and plates are the
same whatever is chosen.

**A violation's evidence is All in One**, as the system was before the second camera: its recording and its photo
show the wide camera's picture, with the vehicle, its speed and its plate on it, and the photo's data
strip under it (`"clip_layout": "all"`, the default). `"clip_layout": "pip"` adds the plate camera's close-up of the
vehicle in the photo's top right corner (and the plate camera's picture in the recording's); any `live_layout`
value records that layout instead (made on the clips' own thread, so the live feed costs no more). A clip recorded
side by side before this is shown across the whole page, under the photo and the details. As `live_layout`:
`"stack"` puts the two one above the other, the plate camera on top (a tall picture); `"pip"` shows the wide
camera's picture with the plate camera's small in its top right corner; `"plate"` shows the plate camera large,
which is handy while aiming it; `"all"` shows the wide camera alone. With `"side"` and `"stack"` each
tile is `stack_width` wide (1600: the same pixels, and the same work, as one 2304 picture). While the plate camera's
stream is lost its tile says so (the main camera carries on alone), and the status line on the website says "plate
camera offline". At start the detector says which picture the live feed and the recordings show.

**Testing with recordings.** Record both streams at the same time (for example with VLC or ffmpeg), then:

    python run_detector.py --config detector_config.json --source wide.mp4 --plate-source tele.mp4 --preview

**The plate camera only reads plates.** It runs no vehicle detection of its own: the main camera already finds every
vehicle, so their boxes are placed on the plate camera's picture (from where the two views match, at the moment its
picture was taken), and the plate is looked for inside. Its live picture shows only the plates, boxed with their
reading. Two vehicles in about the same place there are left to the main camera, which reads plates as with one
camera. `plate_cam_lag_s` (0) shifts its times if its picture runs behind the main one. The C246D sends 15
frames a second over 2.4 GHz Wi-Fi only: keep the laptop's hotspot or router close, and keep the laptop plugged
in, since two streams take more of the graphics card.

**If the live feed lags with two cameras.** The plate camera only looks for plates while the main camera has a
vehicle where it looks (`plate_cam_only_when_needed`, true), and then on every 2nd picture (`plate_cam_every_n`,
2). Still slow: set `plate_cam_every_n` to 3, and `imgsz` to 960 for the main camera. The fps in the website's
status line shows the effect. (`plate_cam_imgsz` and `plate_cam_conf` are no longer used.)

## 6. Horn detection

Plug in the microphone first, then test it on its own (no camera needed):

```
python horn_tool.py devices
python horn_tool.py meter
```

Honk, talk, clap and drive past. The meter shows the level, how far above the background it is, and how
tone-like it is, and prints `>>> HORN` when it decides. To turn it on in the detector, set in
`detector_config.json`:

```
"horn_enabled": true,
"audio_device": "",
"video_lag_s": 1.0
```

`"audio_device": ""` means the external AT2020USB-X, found by its name, so it keeps working when Windows
renumbers it. **The laptop's own microphone is never used**, not even when the AT2020USB-X is unplugged:
then horn detection waits, the web status shows "mic off", and it starts again by itself when the
microphone is plugged back in. `horn_tool.py devices` marks the laptop microphones it will not use.

**How a horn is decided.** A frame counts as horn-like if it is at least `horn_min_excess_db` (10 dB)
louder than the rolling background, most of its energy sits in a few narrow peaks, and it stays the same
sound for `horn_min_duration_s` (0.2 s). Speech, engines, wind and passing traffic fail one of these.
Beeps within `horn_cooldown_s` (2 s) are one event.

**Which vehicle honked.** One microphone cannot tell direction. The detector looks at the vehicles in
view at that moment. If exactly one is in view, its plate (if read) is attached. If several are in view,
the record is sent **without a plate**, with all of them marked on the photo, for the administrator to
decide. If none is in view, nothing is sent. Vehicles narrower than `horn_min_box_px` (80 px) are too far
away to count.

**Set `video_lag_s`.** The camera picture runs behind the sound, usually 0.5 to 2 seconds for an RTSP
stream. Stand next to the camera, clap once, and watch the preview: the seconds between the clap and the
picture of it is your value. On the live feed: if you hear the clap before the hands meet, raise it by that
gap (heard about 1 s early with 1.0: set about 2.0); if you hear it after, lower it.

**dB level (optional).** The microphone gives a level relative to full scale, not real loudness. To send
an estimated dB value, play a steady tone near the microphone, read a phone sound-meter app next to it,
note what the `meter` shows, and set `mic_offset_db` to the difference (app dB minus meter dB). Treat the
result as an estimate; it is not a calibrated measurement.

**Measure it on your own site.** Synthetic tests show the logic works, not how it behaves on your road.
Record sound with `horn_tool.py record`, put honks in one folder and everything else the microphone hears
(traffic, voices, engines, a bell) in another, then:

```
python horn_tool.py evaluate --horn data/horn --other data/other
```

It prints the share of horns found and false alarms per hour. If horns are missed, lower `--min-excess-db`
or `--min-tonal`; if there are false alarms, raise them. Put these numbers in Chapter 4. The HornBase
dataset from your references can supply horn recordings.

**Try it on photos (no camera).** Put phone photos of parked cars (2 to 5 m away, plate visible) in a
folder, naming each after its real plate, for example `ABC1234_01.jpg`:

```
python plate_test.py --images photos --model models/plate.pt
```

It prints what it found and read for each photo, how many it got exactly right, and saves marked-up
copies in `plate_test_out`. One photo per vehicle is harder than the real detector's job, which votes over
many frames, so treat the result as a lower bound.

**Two text readers.** The detector can read plate characters with `easyocr` (the default, a general
reader) or `fastplate` (the fast-plate-ocr package, trained only on plate crops, runs on the CPU).
Install the second with `pip install "fast-plate-ocr[onnx]"`, then compare them on the same photos:

```
python distance_test.py --images photos_phone --model models/plate.pt --camera-like --ocr easyocr
python distance_test.py --images photos_phone --model models/plate.pt --camera-like --ocr fastplate
```

Use whichever reads more plates exactly right at the plate widths you expect, and set `"ocr_engine"` in
`detector_config.json`. Note that `fastplate` reports confidence very close to 1 even on poor reads, so
judge it by the exactly-right counts, not by its confidence numbers.

**How small can a plate be?** `python distance_test.py --images photos_phone` shrinks your named photos
so the plate is 160 down to 30 pixels wide and shows where reading stops working. Plan the camera so
plates are at least that wide.

## 5. Configure and run

Copy `detector_config.example.json` to `detector_config.json`, paste the API key from the web
Settings page, and set the camera address. Start the web system first, then:

```
python run_detector.py --config detector_config.json --preview
```

To try a recorded clip instead of the camera, add `--source clip.mp4`. Violations that can't be
delivered (website closed, Wi-Fi down) wait in the `outbox` folder and are sent when the connection
returns.

### Leaving it running at the gate

Start it with `start_detector.bat` (double-click). It restarts the detector after a crash, and
`logs\detector.log` keeps what happened (camera passwords are hidden). Only one detector runs at a
time; a second start is refused. Things it handles by itself:

- **Camera unplugged or rebooting**: noticed within about 15 s, reconnected every 3 s, and the web
  status shows "NO CAMERA PICTURE" until the picture is back. No restart is needed.
- **Laptop busy for a moment**: frames that arrive late in a burst keep the camera's own timing, so
  they can't make a vehicle look faster than it was. The old frames a camera sends right after
  connecting are skipped.
- **Microphone unplugged, muted, or given a new number by Windows**: reconnected by name; the web
  status shows "mic off" while it's silent.
- **Web system or network down**: records wait in `outbox` and go out later, oldest first. A
  record damaged by a power cut is moved to `outbox\rejected` instead of blocking the rest.
- **Camera bumped after calibration**: speeding is held back (not reported) until it is put back
  or recalibrated.
- **Graphics card unavailable** (driver replaced by Windows Update): it runs on the processor and
  the status says "NO GPU (slow)".
- **A Ctrl+C nobody pressed**: a terminal can send one by itself while it starts (VS Code's does,
  while it activates the Python environment), and the first start after Windows starts is slow
  enough to be caught by it. In `start_detector.bat` and `python run_forever.py`, one Ctrl+C alone
  is ignored and says so; press **Ctrl+C twice** (within 3 s) to stop the detector.
- **An update unpacked only in part**: each update brings `release_files.json`, a list of the
  detector's own files with a fingerprint of each. At start, files that are not the update's are
  named in a warning (*These detector files are not the ones of its latest update: ...*): an update
  zip was missed, so unpack the zips again, the oldest first. (A missed zip once left
  `run_detector.py` newer than `detector\resilience.py`, and the detector stopped a few seconds after
  every start with *'ProcessorLoad' object has no attribute 'threads_text'*. The processor line in
  the log can no longer stop it.)

Set these on the laptop once:

- Power & sleep: plugged in, never sleep. Lid: *When I close the lid → Do nothing* (plugged in).
- Task Scheduler: start `start_detector.bat` *At log on*, so it comes back after a Windows Update
  restart (start the web system the same way).
- Give the camera a fixed address in the router (DHCP reservation), so the RTSP address in the
  config keeps working after the router restarts.
- Don't open the camera's stream in more than one place: the Tapo RTSP server takes only a couple
  of viewers. Watch it on the website's Live camera page instead.

## Fast vehicles, motorcycles and speed (what changed, and how it was measured)

- **Tracker (`"tracker": "fast"`, the default).** Ultralytics' ByteTrack links a vehicle's boxes from frame to frame
  only when they overlap enough, and a new track's second box must overlap its first by about 60% when the model is
  50% sure (the overlap is multiplied by the confidence). At 11 frames a second a 2 m motorcycle at 40 km/h moves
  most of its length between frames, so it never got a track, while longer cars did. RoadSense's tracker measures the
  overlap on widened boxes (the buffered IoU of the C-BIoU tracker), as widely as the track moves, never links a
  motorcycle's box to a car's track, and does not multiply by the confidence. On simulated crossings at 11 fps
  (`tests/test_fast_tracker.py`): motorcycles are kept up to 100 km/h (before: lost from 20 km/h at 50%
  confidence, 40 km/h at 90%), and with two vehicles, missed detections and shaky boxes 91% of frames are tracked
  (before: 40%), with no more mix-ups. `"tracker": "bytetrack.yaml"` brings back the old tracking.
- **Motorcycles** are kept from 25% confidence (other vehicles from `conf`); the track still has to prove itself.
- **Small plates** (under 80 pixels wide) are enlarged and sharpened before reading. On plates drawn at the cameras'
  sizes: 56-pixel motorcycle plates 77% -> 81% read right, 64-pixel ones 89% -> 93%, 56-pixel car plates 91% -> 98%.
  Motorcycle plates (235 x 135 mm, two rows) need about 80 pixels to read as reliably as a car plate at 56.
- **Speed:** `"half": true` runs the models in half precision on the NVIDIA card (about 1.5-2x faster); the video
  clips are shrunk and compressed on a thread of their own instead of the camera's loop (5-14 ms a frame saved).
- **Plates on the live feed** are shown where they are read: on the plate camera's picture when there is one, on the
  one camera's picture otherwise, with how sure the reading is as a percentage. The cameras are named only when there
  are two to tell apart.

## How false reports are kept rare

A wrong record costs more than a missed one: it can text an innocent driver. So the detector reports only
what the measurement is sure of.

- **Every speed has a 95% range.** It comes from how steadily the vehicle moved through the zone (Sen's
  confidence interval of the Theil-Sen slope): narrow for a clean, long track, wide for a short or shaky
  one. A speeder is reported only when the **low end** of that range is over the limit (+ margin). In the
  simulation, a vehicle at exactly 10 km/h past a 10 km/h limit was flagged 30-42% of the time on its
  measured speed alone, and about 1% of the time this way; every vehicle from 11 km/h up is still caught.
  The evidence photo says "12.4 km/h, at least 11.6". Vehicles left out are logged as "too close to the
  line". `"flag_on_lower_bound": false` goes back to the measured speed alone.
- **Calibration tolerance.** The range covers frame-to-frame scatter, not a mistake in the measured
  rectangle. Drive past at known speeds (a GPS speed app or a radar gun, 10+ passes), compare, and put
  the worst lasting difference in `speed_tolerance_pct` (for example 2 for 2%).
- **"Vehicles" that never drive.** At night the model sometimes sees a car, 44 to 51% sure, in the dark
  trees or on a hanging white cloth. A box counts as a vehicle only once it has *gone somewhere*: along
  the straight line that best follows it, a quarter of its width (`min_track_move`), steadily (the middle
  of its first, middle and last half-second follow one another), and, when the model is under 70% sure,
  further than the noise in its places could carry it (a t-test on the line's slope, at the level noise
  reaches about once in a million tries). A box that shakes with the noise of a dark picture, jumps
  between two dark spots taking turns, jumps once and stays, or sways in the wind is never counted; the
  old test (how far its middle wandered) counted every one of them within a second. In a simulation, no
  shaking box was counted in over an hour of each, from a tenth to a third of its width every frame. A
  car or a motorcycle that drives is counted as soon as before (from its 3rd or 4th frame: half its
  width, every step forward), a slow one (10 km/h) a frame or two later, and one whose box first
  appeared while it stood still about a second after it drives off. The orange boxes of test mode
  (`show_raw_boxes`) show these with why they do not count ("not moving", "unsure").
- **Tracker switches.** When two vehicles pass close together the tracker can give one vehicle's number to
  the other. The positions then jump and stay jumped, and the speed becomes a mix of both. Such tracks
  are now refused ("track_jumped"); clean tracks, even on a rough stream, are not.
- **Plates.** A plate read on only one frame is not sent (`min_plate_reads`, 2): the photo shows the
  guess for the administrator instead. A reading is corrected to a registered plate only after three or
  more frames. Only verified vehicles are linked to a driver on the website.
- **Horns** go to the administrator for review before any text (the website's "horn needs review"
  setting), because one microphone cannot tell which vehicle honked.

## What the tests show, and what they don't

**Speed.** A simulation of vehicles at known speeds through a calibrated zone gives an average
error of about 0.2 km/h at 6 to 40 km/h, even with a rough stream (10% bad boxes, 25 ms frame-time
jitter) at campus speeds. The real YOLO11 detector was also run on a video of a photograph sliding
across a calibrated road at 6, 12, 20 and 30 km/h, and measured 5.9, 11.8, 19.7 and 29.6 km/h. That
video has no real-road perspective, shadows or compression, so treat it as a check that the chain
works, not as your accuracy. In real use the error also includes your tape measurement, where you
clicked the corners, and how well the box bottom follows the vehicle on the road.

**Measure the real error before the defense:** drive a vehicle at known speeds (a car with a GPS
speedometer app) through the zone a dozen times and compare. Use that error to set
`speed_margin_kmh`, so vehicles aren't flagged for being within the measurement error of the limit.

**Plates.** The voting logic was tested by simulation: with independent character errors on 5%,
10% and 20% of characters per frame, a single frame reads 72%, 58% and 34% of plates right, while
voting over 12 frames reads essentially all of them, and no wrong plate was sent. Real OCR errors
repeat from frame to frame more than these simulated ones, so real gains will be smaller. The
limit that voting cannot fix is a mistake made on most frames: if 60% of frames misread the same
letter, the vote picks the wrong letter with high confidence. Only the registered-plate check
rescues that case, and only for registered vehicles. The real OCR engine reads a clearly drawn
plate correctly, but the only real measure of plate accuracy is your own labelled test frames:
hold some back, run the detector on them, and count.


## Vehicle types: van, jeepney, tricycle

The standard YOLO model only knows car, motorcycle, bus and truck, so vans and jeepneys are often called "truck".
To teach it the Philippine types, train it on Roboflow datasets that have those classes:

1. Download the datasets from Roboflow Universe in **YOLOv11** (or YOLOv8) format and unzip each into `data\`.
   Two that have the classes: "Vehicle Classification Philippines" (thesis-vdkcz: car, truck, bus, van, jeepney,
   motorcycles, tricycles) and "Vehicle Detection PH" (vision-drive-2: 14 classes including Jeepney, Van, Tricycle).
2. Merge them: `python prepare_vehicles.py --inputs data\ds1 data\ds2 --out data\vehicles --max-images 8000`
   It prints how every class name was mapped. Check that list.
3. Train: `python train_vehicle_model.py --data data\vehicles\data.yaml --batch 8 --workers 0`
4. In `detector_config.json` set `"model": "models/vehicle.pt"` and `"vehicle_classes": []`.

## Horn placement (one microphone cannot tell direction)

- Put the microphone close to the gate, on the side the vehicles pass. A horn far away reaches it much quieter.
- Calibrate `mic_offset_db` with a sound meter app, then set the horn level threshold on the website's Settings
  page. A horn quieter than that is ignored. Both the level and the shortest horn (seconds) are read from the website.
- `horn_zone_only` (on by default): a horn is blamed only on a vehicle inside the calibrated area.
- On the website, horn records wait for an administrator ("Hold horn records for review"). The driver is texted
  only after the administrator watches the clip with sound and presses Confirm.

## Horn classifier (tells a horn from shouting)

The frequency check alone can be fooled by a loud shout. YAMNet, a sound model pre-trained by Google on AudioSet
(it has "Vehicle horn, car horn, honking", "Shout", "Yell", "Speech"), is used as a second check.

1. Download the YAMNet ONNX file, for example from https://huggingface.co/audiomagic/yamnet-onnx or
   https://huggingface.co/andrelgomes/yamnet-onnx, and save it as `models\yamnet.onnx`.
2. Restart the detector. It prints "Horn sound model on" when it is loaded. Without the file it keeps working with
   the frequency check only.
3. `horn_model_min_score` (default 0.3) is how sure the model must be that the sound is a horn. Lower it if real
   horns are being rejected, raise it if shouts still get through.
4. Test it on your own recordings: `python horn_model_test.py recording.wav` prints the horn and voice scores.

### Measuring horn accuracy (for the paper)

`python horn_eval.py --dataset urbansound8k --root data\UrbanSound8K --csv horn_results.csv` (or `--dataset esc50`)
tests every clip and prints, per kind of sound, how many were accepted as a horn, with and without the sound model,
plus precision and recall and a table of `horn_model_min_score` values. `pip install soundfile` first.

The sound model also **listens by itself** (`"horn_model_listens": true`): every half second it judges the last
two seconds, and a horn it hears clearly (at `horn_listen_min_score`, 0.9, and louder than any voice, music, animal,
alarm or other sound) on two judgements in a row counts even when the frequency check missed it. On the held-out test
clips the frequency check missed 140 of 203 horns (far away, in traffic, echoing: not a clean steady tone); with the
model listening too, 62 of 203 were found instead of 27, with 1 false alarm in 1358 clips (HornBase 37/162,
UrbanSound8K 20/33, ESC-50 5/8). `python horn_eval.py --from-csv horn_results.csv --min-score 0.8` prints it as
"+ the sound model listening" from a results file saved earlier, without the audio.

### Fine-tuning the horn detector on horn recordings

`python horn_train_head.py --dataset hornbase --root data\HornBase` trains a small layer on top of YAMNet with the
HornBase train clips, prints the accuracy on its test clips, and saves `models\horn_head.npz`. The detector uses it
automatically. Add `--normalize` to bring quiet clips to one loudness first. To add your own horns from the entrance, make a
folder `my_sounds` with subfolders `horn` and `other` of .wav files and add `--extra data\my_sounds`.
Test it with `python horn_eval.py --dataset hornbase --root data\HornBase --head models\horn_head.npz`
(that test includes the training clips; the accuracy that counts is the one `horn_train_head.py` prints for its test clips).

## Sound clips, camera audio, and testing horns with a video

**A separate sound clip with each violation.** Next to the video clip, every speeding or honking record now
also carries the same 10 seconds of sound as its own file (WAV). The website shows it as an audio player on
the violation page (admin and driver). It comes from the external microphone only, and only when
`horn_enabled` is on and the microphone is working.

**The camera's own microphone is never used.** The program asks the RTSP camera for the picture only
(`"camera_audio_off": true`, the default), so the camera's sound is not even received. All sound in clips and
horn detection comes from the external microphone. For a complete switch-off at the source, also turn the
camera's microphone off in the Tapo app (the camera's settings).

**Testing horns with a video that has sound** (a clip downloaded from YouTube, or a phone recording):

```
python run_detector.py --config detector_config.json --source data\yt\clip.mp4 --preview
```

When the file has a sound track, its sound is fed to the horn detector in step with the picture, so a honk is
matched to the vehicles in that very picture (no `video_lag_s` shift is needed: it is 0 for files). The video
clip and sound clip of each violation use the file's sound too. Needs `imageio-ffmpeg`. Live streams
(YouTube live, RTSP) are video only; their sound is not used.

## Training the vehicle model with your own photos (multicabs and other confused types)

The vehicle types are: car, van, jeepney, tricycle, motorcycle, bus, truck, multicab. Pickups, SUVs and
sedans are all "car". Public datasets rarely have multicabs, so use photos from your own camera, here for
every type the model still confuses:

1. Put your photos (or frames from `extract_frames.py --video clip.mp4 --out data\own_photos --every 15`) in
   `data\own_photos`.
2. Let the current model draw the boxes, so you only have to fix them:
   `python autolabel.py --images data\own_photos --out data\own_labeled`
3. Zip `data\own_labeled`, upload it to Roboflow (new Object Detection project, Upload), open every image
   and fix it: correct a wrong type, delete a wrong box, add a missed vehicle. Label pickups as "car" and
   multicabs as "multicab". Export as "YOLOv8" format and unzip it into `data\own_final`.
4. Merge it with the public sets, repeating your own photos 3 times so the model pays attention to them:
   `python prepare_vehicles.py --inputs data\ph_vehicles1 data\ph_vehicles2 data\own_final*3 --out data\vehicles`
5. Train again, starting from the model you have (30 epochs):
   `python train_vehicle_model.py --data data\vehicles\data.yaml --model models\vehicle.pt --epochs 30`

Aim for at least 150 boxes of each type you want the model to know (the merge prints the count per type).
