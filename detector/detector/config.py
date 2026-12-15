"""Detector settings, read from a JSON file (see detector_config.example.json)."""
import json
import os
from dataclasses import dataclass, field, fields
from typing import Optional


@dataclass
class Config:
    # Web system
    api_url: str = "http://127.0.0.1:5000"
    api_key: str = ""                      # or set the ROADSENSE_API_KEY environment variable

    # Video: an RTSP address, a video file path, or a camera number such as 0
    source: str = ""
    calibration: str = "calibration.json"
    show_zone: bool = False                # draw the yellow calibration area on the live feed, photos and clips

    # Vehicle detection
    model: str = "yolo11s.pt"
    device: str = "0"                      # "0" = first GPU, "cpu" = no GPU
    imgsz: int = 1280                      # detection size: higher finds smaller, farther vehicles (slower; check the fps)
    low_light_luma: float = 80.0           # frames darker than this (average brightness 0-255) get contrast lifted for detection; 0 = off
    conf: float = 0.35
    iou: float = 0.5
    half: bool = True                      # half precision (FP16) on the graphics card: about 1.5-2x faster
    tracker: str = "fast"                  # "fast": RoadSense's tracker, which keeps fast vehicles and motorcycles
                                           # (tracker.py: fast_tracker); or an Ultralytics file, "bytetrack.yaml"
    vehicle_classes: list = field(default_factory=lambda: [2, 3, 5, 7])  # car, motorcycle, bus, truck
    # Filter for false detections (a "car" on an empty road). A detection is used only once its track is
    # a real vehicle: sure enough on average, lasting a few frames, and having moved. 0 / false = off.
    vet_detections: bool = True
    min_report_conf: float = 0.5           # average confidence a track needs (the model's own `conf` is only the first cut)
    min_track_frames: int = 4              # frames a track must last before it counts
    min_track_move: float = 0.25           # how far it must have gone, as a share of its own width, steadily one
                                           # way (a box shaking in the dark, or jumping about, does not count)
    min_box_px: int = 30                   # boxes smaller than this are noise
    show_raw_boxes: bool = False           # test mode: the live feed also shows, in orange, everything the model sees
                                           # that does not count, with how sure it is and why (seen too few frames,
                                           # unsure, too small, not moving, parked). They do not count, but they are
                                           # on the clips recorded meanwhile too. Only for testing: turn it off after.

    # Speed. A vehicle is flagged above (speed limit + margin). Choose the margin from the
    # measured error of your own validation runs, not by guessing.
    speed_margin_kmh: float = 0.0
    min_samples: int = 6
    min_duration_s: float = 0.4
    min_distance_m: float = 2.0
    max_residual_m: float = 0.5
    # Report a speeder only when the measurement is sure: every speed comes with its 95% range, and the low end of
    # that range must be over the limit (+ margin). A car at 10.4 km/h past a 10 km/h limit, measured from a short
    # or shaky track, is then not reported; a clear speeder always is. False = the measured speed alone decides.
    flag_on_lower_bound: bool = True
    speed_tolerance_pct: float = 0.0       # extra allowance for calibration error, from your validation runs (e.g. 2)

    # Plate reading. Leave plate_model empty to run without it (violations are then sent without
    # a plate and the administrator reads it from the photo).
    plate_model: str = ""                  # trained plate detector, e.g. "models/plate.pt"
    plate_conf: float = 0.3
    ocr_engine: str = "easyocr"            # "easyocr" or "fastplate" (compare them with distance_test.py)
    ocr_gpu: bool = True
    require_valid_format: bool = True      # a reading that is not a Philippine plate format (a sticker, a sign) is not used
    min_plate_confidence: float = 0.6      # below this the plate is not sent, only shown on the photo
    min_plate_reads: int = 2               # a plate read on only one frame is not sent (one frame can misread)
    plate_candidates: int = 3              # plate-like boxes tried per frame (a muffler or sticker may score higher)
    plate_every_n_frames: int = 2          # read the plate on every Nth frame of each vehicle
    max_plate_reads: int = 15
    min_vehicle_width_px: int = 120        # smaller vehicles are too far away to read
    min_plate_width_px: int = 50
    min_plate_sharpness: float = 25.0

    # Plate camera: a second, zoomed-in camera aimed at the spot where vehicles pass nearest, only for reading plates
    # (the telephoto lens of a Tapo C246D: its stream6; the wide lens, stream1, is `source`). Empty = one camera.
    # Needs plate_model. See README, "Two cameras".
    plate_source: str = ""
    plate_cam_imgsz: int = 960             # (no longer used: the plate camera runs no vehicle detection of its own)
    plate_cam_conf: float = 0.35           # (no longer used, as above)
    plate_cam_area: list = field(default_factory=list)   # [x1, y1, x2, y2], shares 0-1 of the main picture: where the
                                           # plate camera looks, used only when the two pictures cannot be matched
    plate_cam_every_n: int = 2             # look for plates on every Nth plate-camera picture (1 = all: slower)
    plate_cam_only_when_needed: bool = True   # only while the main camera has a vehicle where the plate camera looks
    plate_cam_lag_s: float = 0.0           # if the plate camera's picture runs behind the main one, by this much
    live_layout: str = "side"              # live feed and clips: "side" both cameras the same size, half each, the
                                           # wide one on the left, the plate camera on the right, nothing covered (as
                                           # FaceTime on a Mac shows two people; the evidence photos keep the plate
                                           # camera's close-up in their corner); "stack" the same one above the other,
                                           # plate camera on top (a tall picture), and the evidence photos the same
                                           # way; "pip" main camera with the plate camera small in a corner; "plate"
                                           # the plate camera large (handy while aiming it); "all" (All in One,
                                           # also "main") the wide camera alone. With "side" the
                                           # website's Live Feed shows All in One, Side by Side or Plate, as chosen
                                           # there (only the picture on that screen changes, never the detection).
    clip_layout: str = "all"               # violation recordings and photos: "all" All in One, the wide camera
                                           # alone with every vehicle, its speed and its plate on it (whichever
                                           # camera read the plate), as with one camera; "pip" the same with the
                                           # telephoto camera's close-up in its corner; any live_layout value
                                           # records that instead. The live feed keeps live_layout.
    stack_width: int = 1600                # "side" and "stack": each camera's width in the live feed and clips (the
                                           # photos keep the camera's full width). 1600 costs about what one 2304
                                           # picture did

    # Horn detection from the microphone (off until horn_enabled is true)
    horn_enabled: bool = False
    audio_device: str = ""                 # empty = the external AT2020USB-X, found by name; or part of another external
                                           # microphone's name. The laptop's own microphone is never used.
    audio_rate: int = 16000
    horn_min_excess_db: float = 10.0       # how much louder than the background a horn must be
    horn_min_tonal: float = 0.6
    horn_min_similarity: float = 0.85
    horn_min_duration_s: float = 0.2
    horn_cooldown_s: float = 2.0           # beeps this close together count as one horn ("peep peep peep"); the horn
                                           # is reported once this much quiet follows, timed from first beep to last
    horn_once_per_pass: bool = True        # a vehicle that honks again on the same pass gets no second record
    video_lag_s: float = 1.0               # how far the camera picture runs behind the sound (see README)
    horn_model: str = "models/yamnet.onnx"    # pre-trained sound model that tells a horn from shouting (optional; see README)
    horn_head: str = "models/horn_head.npz"   # layer fine-tuned on horn recordings (made by horn_train_head.py)
    horn_head_min_score: float = 0.0       # threshold for the fine-tuned layer; 0 = use the one saved with it
    horn_model_min_score: float = 0.3      # how sure the sound model must be that it is a horn (0 to 1)
    horn_talk_floor: float = 0.15          # people talking or music this strong, and above the horn sounds, is not a horn
    horn_only_honking: bool = True         # any sound but the road's heard more clearly than a horn (a rooster, a dog,
                                           # a door...) is not a horn either; false: only talk, music, alarms, animals
    horn_model_listens: bool = True        # the sound model also listens by itself, for horns the frequency check
                                           # misses (far away, in traffic, echoing): 62 of 203 test horns, not 27
    horn_listen_min_score: float = 0.9     # how sure it must be then (a horn it hears clearly, louder than all else)
    horn_zone_only: bool = False           # True: a horn counts only for a vehicle inside the calibrated area; False: anywhere in view
    horn_report_unseen: bool = True        # a horn with no vehicle in view is still reported, as "source not in view", for review
    horn_lookahead_s: float = 4.0          # a vehicle coming into view this soon after a horn is taken as having honked on its way in
    horn_min_box_px: int = 80              # vehicles narrower than this in the picture are too far to be the source
    mic_offset_db: Optional[float] = None  # set to also send an estimated dB level (see README)

    # Housekeeping
    heartbeat_s: float = 30.0
    config_refresh_s: float = 60.0
    outbox_dir: str = "outbox"
    jpeg_quality: int = 90
    site_name: str = ""                    # where the camera is, written under each evidence photo ("BukSU Vehicle Entrance")
    show_preview: bool = False
    parked_after_s: float = 15.0           # a vehicle in view this long without moving is parked and ignored (0 = off)
    camera_audio_off: bool = True          # never take the sound of the RTSP camera: only the external microphone is used
    clip_enabled: bool = True              # save a short video with each violation (needs: pip install imageio-ffmpeg)
    clip_before_s: float = 7.0             # seconds of video before the violation
    clip_after_s: float = 3.0              # seconds after it
    # Video quality of the violation clips and the live feed. 0 = the camera's own size (2304 x 1296 on the Tapo
    # C310's 3MP setting), not scaled down. crf: 20 looks the same as the camera (18 keeps even its grain, at
    # three times the size), 23 good, 28 small files.
    clip_width: int = 0
    clip_crf: int = 20
    clip_jpeg_quality: int = 95            # the frames waiting to become a clip are kept as JPEG at this quality
    live_width: int = 0
    live_crf: int = 22
    live_encoder: str = "auto"             # "auto": Intel Quick Sync (the built-in graphics' video engine) when it
                                           # works, which spares the processor and leaves the RTX to the models;
                                           # "cpu" = the processor; "nvenc" = the NVIDIA card (on this laptop it
                                           # made the models fail with "out of memory", so only if asked for)
    clip_fps: float = 12.0
    live_port: int = 5001                  # live video for the web page, 0 turns it off
    live_host: str = "127.0.0.1"           # this laptop only; "0.0.0.0" lets other devices on the network watch
    live_sound: bool = True                # the live feed carries the microphone's sound, in step with the picture
    max_frame_lag_s: float = 1.0           # when the detector falls behind the camera, frames older than this are
                                           # skipped, so it (and the live feed) stays live; 0 = never skip
    live_segment_s: float = 1.0            # the live feed is cut into pieces this long: the web player stays about
                                           # two pieces behind the newest, so shorter pieces mean less delay (was 2)
    live_online_width: int = 960           # online viewers get a lighter copy of the live feed this wide (0: none),
    live_online_crf: int = 30              # this compressed, in pieces this long, so it plays without stopping to
    live_online_segment_s: float = 2.0     # load over the internet; the laptop keeps the full picture
    live_dvr_minutes: float = 30.0         # how far back the live feed can be rewound (about 2 to 4 MB per minute)
    live_folder: str = "live"              # where the last minutes of the live feed are kept

    # Running unattended at the gate (new settings; the tuned ones above are unchanged)
    log_folder: str = "logs"               # the detector's log is also written here (logs/detector.log)
    frame_stall_s: float = 45.0            # no picture this long AND the camera reader stuck: the detector stops so
                                           # run_forever.py starts it again (a camera that is just off or unplugged
                                           # is reconnected without a restart; 0 = never)
    camera_check_s: float = 30.0           # how often the view is compared with the calibrated one (0 = off)
    camera_max_shift: float = 0.02         # the camera counts as moved when its view shifted more than this share of the width
    hold_speed_if_camera_moved: bool = True   # while it has moved, speeds are still measured but no speeding is reported
    min_free_gb: float = 2.0               # warn when the disk has less free space than this


def load(path):
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    known = {f.name for f in fields(Config)}
    unknown = sorted(set(raw) - known)
    if unknown:
        raise ValueError(f"Unknown setting(s) in {path}: {', '.join(unknown)}")
    cfg = Config(**raw)
    cfg.api_key = os.environ.get("ROADSENSE_API_KEY", cfg.api_key)
    return cfg
