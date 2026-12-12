"""Run the detector.

   python run_detector.py --config detector_config.json
   python run_detector.py --config detector_config.json --source clip.mp4 --preview
"""
import argparse
import logging
import os
import sys
import time

import cv2

from detector import config as config_mod
from detector import resilience
from detector.api_client import ApiClient
from detector.live import LiveFeed
from detector.pipeline import Pipeline
from detector.speed import Calibration, SpeedEstimator
from detector.tracker import TrackVetter, YoloTracker
from detector.video import FrameSource


def draw_raw(out, pipeline):
    """Test mode (show_raw_boxes): everything the model sees that is not a confirmed vehicle, as a thin orange box
    with what it is, how sure the model is, and why it does not count (yet). Confirmed vehicles get their normal
    green box. Never on evidence photos or clips of violations (those are drawn with `tracks`)."""
    tracker = getattr(pipeline, "tracker", None)
    raw = getattr(tracker, "last_raw", None) or []
    if not raw:
        return
    confirmed = {d.track_id for d in pipeline.last_tracks}
    reasons = getattr(getattr(tracker, "vetter", None), "reasons", {}) or {}
    px = max(1, out.shape[1] // 1200)
    scale = max(0.5, out.shape[1] / 2600)
    for d in raw:
        if d.track_id in confirmed:
            continue
        why = reasons.get(d.track_id) or "parked"
        x1, y1, x2, y2 = (int(v) for v in d.box)
        cv2.rectangle(out, (x1, y1), (x2, y2), (0, 165, 255), px, cv2.LINE_AA)
        text = f"{d.name} {d.conf:.0%} - {why}"
        (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, px)
        ty = y1 - 6 if y1 - th - 10 > 0 else y2 + th + 8
        cv2.rectangle(out, (x1, ty - th - 5), (x1 + tw + 8, ty + 5), (0, 165, 255), -1)
        cv2.putText(out, text, (x1 + 4, ty), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), px, cv2.LINE_AA)


def draw_preview(image, pipeline, calibration, tracks=None, focus=None, show_zone=False):
    """The picture with boxes, speeds and plates. With `focus` (a track number) only that vehicle is
    labelled, in red with its own plate box; the others are thin outlines. Used for the evidence photo."""
    out = calibration.draw(image) if show_zone else image.copy()
    big = getattr(pipeline.plates, "min_vehicle_width", 120)
    if focus is None and tracks is None and getattr(pipeline, "show_raw", False):
        draw_raw(out, pipeline)
    for d in (pipeline.last_tracks if tracks is None else tracks):
        x1, y1, x2, y2 = (int(v) for v in d.box)
        if focus is not None and d.track_id != focus:
            cv2.rectangle(out, (x1, y1), (x2, y2), (150, 150, 150), 1)
            continue
        speed = pipeline.measured.get(d.track_id)
        if speed is None:
            speed = pipeline.estimator.live_speed(d.track_id)
        fast = speed is not None and speed > pipeline.flag_above_kmh
        if focus is not None:
            # the evidence photo: the vehicle in red with its type and speed on a capsule, its plate boxed, in the
            # same style as the data strip under the photo (stamp.py)
            from detector import stamp
            cv2.rectangle(out, (x1, y1), (x2, y2), stamp.RED, max(3, out.shape[1] // 600), cv2.LINE_AA)
            text = d.name.capitalize() + (f" \u00b7 {speed:.0f} km/h" if speed is not None else "")
            stamp.box_tag(out, d.box, text, stamp.RED)
            shown_plate = pipeline.plates.visible(d.track_id)
            if shown_plate and shown_plate[0] is not None:
                (px1, py1, px2, py2), plate, conf = shown_plate
                cv2.rectangle(out, (px1, py1), (px2, py2), stamp.YELLOW, max(2, out.shape[1] // 800), cv2.LINE_AA)
                pw, ph = stamp.tag_size(plate, max(14, int(out.shape[1] / 80)))
                below = py2 + 6 + ph <= out.shape[0]
                stamp.tag(out, f"{plate} \u00b7 {conf:.0%}", px1, py2 + 6 if below else py1 - 6,
                          px=max(14, int(out.shape[1] / 80)), fg=stamp.LABEL, bg=stamp.YELLOW, alpha=0.95,
                          anchor="tl" if below else "bl")
            continue
        color = (0, 0, 255) if fast else (0, 255, 0)
        thick = 3 if focus is not None else 2
        cv2.rectangle(out, (x1, y1), (x2, y2), color, thick)
        shown_plate = pipeline.plates.visible(d.track_id)
        label = f"#{d.track_id} {d.name}"
        if speed is not None:
            label += f"  {speed:.0f} km/h"
        # Far-away vehicles get only a thin box. Writing a label on every one makes a crowd unreadable.
        if focus is not None or (x2 - x1) >= big:
            cv2.putText(out, label, (x1, max(25, y1 - 8)),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, color, 2, cv2.LINE_AA)
        if shown_plate and shown_plate[0] is None:
            # read by the plate camera only: the reading goes under the vehicle's label
            text = f"{shown_plate[1]} ({shown_plate[2]:.2f})"
            (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.9, 2)
            ty = min(out.shape[0] - 6, y2 + th + 10)
            cv2.rectangle(out, (x1, ty - th - 6), (x1 + tw + 8, ty + 6), (0, 0, 0), -1)
            cv2.putText(out, text, (x1 + 4, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 200, 0), 2, cv2.LINE_AA)
        elif shown_plate:
            # The plate gets its own box, with the reading written on the plate, not on the vehicle.
            (px1, py1, px2, py2), plate, conf = shown_plate
            cv2.rectangle(out, (px1, py1), (px2, py2), (255, 200, 0), 3)
            text = f"{plate} ({conf:.2f})"
            (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.9, 2)
            ty = py2 + th + 8 if py2 + th + 14 < out.shape[0] else max(th + 4, py1 - 8)
            cv2.rectangle(out, (px1, ty - th - 6), (px1 + tw + 8, ty + 6), (0, 0, 0), -1)
            cv2.putText(out, text, (px1 + 4, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 200, 0), 2, cv2.LINE_AA)
    return out


def fit_for_screen(image, max_width=1280):
    """Shrink the preview so a 2304-pixel camera picture fits on a laptop screen."""
    h, w = image.shape[:2]
    if w <= max_width:
        return image
    return cv2.resize(image, (max_width, int(h * max_width / w)), interpolation=cv2.INTER_AREA)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="detector_config.json")
    ap.add_argument("--source", help="override the video source in the config")
    ap.add_argument("--plate-source", help="override the plate camera in the config (e.g. a video file recorded "
                                           "with the plate camera at the same time as --source)")
    ap.add_argument("--preview", action="store_true", help="show a window (press Q to stop)")
    ap.add_argument("--realtime", action="store_true", help="play a video file at normal speed")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    log = logging.getLogger("roadsense")

    def config_error(msg):
        # a mistake in the settings: run_forever.py does not keep restarting the program for this
        log.error(msg)
        sys.exit(resilience.CONFIG_ERROR)

    try:
        cfg = config_mod.load(args.config)
    except (OSError, ValueError, TypeError) as exc:
        config_error(f"Cannot read the settings file {args.config}: {exc}")
    if args.source:
        cfg.source = args.source
    if args.plate_source:
        cfg.plate_source = args.plate_source
    if cfg.live_layout not in ("pip", "plate", "main", "stack"):
        config_error(f'live_layout must be "pip", "plate", "main" or "stack", not "{cfg.live_layout}".')
    if cfg.plate_cam_area and (len(cfg.plate_cam_area) != 4 or not all(0 <= float(v) <= 1 for v in cfg.plate_cam_area)
                               or cfg.plate_cam_area[0] >= cfg.plate_cam_area[2] or cfg.plate_cam_area[1] >= cfg.plate_cam_area[3]):
        config_error("plate_cam_area must be [x1, y1, x2, y2] as shares of the main picture, between 0 and 1, "
                     "for example [0.35, 0.40, 0.80, 0.95].")
    if not cfg.source:
        config_error("Set a video source in the config file or pass --source.")
    if not cfg.api_key:
        config_error("Set api_key in the config file (copy it from the web Settings page).")
    log.info("Log file: %s", resilience.log_to_file(cfg.log_folder))     # camera passwords are hidden in the log
    resilience.no_quick_edit()          # a click in the console window must not pause the detector
    instance = resilience.SingleInstance(os.path.join(cfg.log_folder, "detector.lock"))
    if not instance.acquire():
        log.error("Another RoadSense detector is already running on this laptop (see the other window, or "
                  "Task Manager > python). Not starting a second one: it would report every vehicle twice.")
        sys.exit(resilience.ALREADY_RUNNING)
    if resilience.keep_awake():
        log.info("Windows will not go to sleep while the detector runs.")

    client = ApiClient(cfg.api_url, cfg.api_key, cfg.outbox_dir)
    remote = client.config()
    limit = remote.get("speed_limit_kmh", 10.0) if remote else 10.0
    if not remote:
        log.warning("Could not read the speed limit from the web system. Using %g km/h for now.", limit)

    try:
        calibration = Calibration.load(cfg.calibration)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        config_error(f"Cannot use the speed calibration {cfg.calibration} ({exc}). Run calibrate.py first.")
    for label, path in (("vehicle model", cfg.model), ("plate model", cfg.plate_model)):
        # a bare name such as yolo11s.pt is downloaded by ultralytics; a path to your own model must exist
        if path and (os.sep in path or "/" in path) and not os.path.exists(path):
            config_error(f"The {label} file {path} is missing. Check the path in {args.config}.")
    gpu_wanted = str(cfg.device).strip().lower() != "cpu"
    cfg.device = resilience.pick_device(cfg.device)
    gpu = resilience.gpu_name(cfg.device)
    if gpu:
        log.info("Models run on the graphics card: %s", gpu)
        if "nvidia" not in gpu.lower():
            log.warning("That is not the NVIDIA card. Set the laptop to its Optimus (hybrid) graphics mode and run "
                        "gpu_setup.ps1, so the detector uses the RTX and the website the built-in graphics.")
    estimator = SpeedEstimator(calibration, cfg.min_samples, cfg.min_duration_s,
                               cfg.min_distance_m, cfg.max_residual_m)
    tracker = YoloTracker(cfg.model, cfg.device, cfg.imgsz, cfg.conf, cfg.iou,
                          cfg.vehicle_classes, cfg.tracker, low_light_luma=cfg.low_light_luma,
                          vetter=TrackVetter(cfg.min_report_conf, cfg.min_track_frames, cfg.min_track_move,
                                             cfg.min_box_px) if cfg.vet_detections else None)
    plate_reader = None
    if cfg.plate_model:
        from detector.plates.ocr import make_ocr
        from detector.plates.reader import PlateDetector, PlateReader
        plate_reader = PlateReader(
            PlateDetector(cfg.plate_model, cfg.device, conf=cfg.plate_conf),
            make_ocr(cfg.ocr_engine, gpu=cfg.ocr_gpu), client.plates() or [], cfg.min_plate_confidence,
            cfg.plate_every_n_frames, cfg.max_plate_reads, min_vehicle_width=cfg.min_vehicle_width_px,
            min_plate_width=cfg.min_plate_width_px, min_sharpness=cfg.min_plate_sharpness,
            max_candidates=cfg.plate_candidates, require_valid_format=cfg.require_valid_format,
            min_reads=cfg.min_plate_reads)
        log.info("Plate reading is on (%s, reader: %s).", cfg.plate_model, cfg.ocr_engine)
    else:
        log.warning("Plate reading is off: no plate_model in the config. Violations will be sent "
                    "without a plate.")
    platecam = None
    if cfg.plate_source:
        if plate_reader is None:
            log.warning("plate_source is set but plate reading is off (no plate_model): the plate camera is not used.")
        else:
            from detector.platecam import PlateCamera
            if os.path.isfile(str(cfg.source)) != os.path.isfile(str(cfg.plate_source)):
                config_error("source and plate_source must both be cameras or both be video files (recorded at the "
                             "same time): their times are compared to tell which vehicle is which.")
            platecam = PlateCamera(cfg.plate_source,
                                   YoloTracker(cfg.model, cfg.device, cfg.plate_cam_imgsz, cfg.plate_cam_conf, cfg.iou,
                                               cfg.vehicle_classes, cfg.tracker, low_light_luma=cfg.low_light_luma),
                                   plate_reader, area=cfg.plate_cam_area or None, lag_s=cfg.plate_cam_lag_s,
                                   camera_audio_off=cfg.camera_audio_off, every_n=cfg.plate_cam_every_n,
                                   only_when_needed=cfg.plate_cam_only_when_needed).start()
            log.info("Plate camera on: plates are also read on its closer view (%s).",
                     "a video file" if platecam.is_file else "second stream")
    clips = None
    if cfg.clip_enabled:
        from detector.clips import ClipRecorder
        clips = ClipRecorder(cfg.clip_before_s, cfg.clip_after_s, cfg.clip_width, cfg.clip_fps,
                             crf=cfg.clip_crf, quality=cfg.clip_jpeg_quality)
        if clips.ready:
            print(f"Video clips on: {cfg.clip_before_s:g} s before and {cfg.clip_after_s:g} s after each violation.")
        else:
            print("Video clips are off: run  pip install imageio-ffmpeg  to turn them on. Photos and the "
                  "separate sound clips still work.")
    # A video file with a sound track (a test with a recording or a downloaded clip) brings its own sound,
    # and the picture and sound are in step. A camera never does: its sound comes from the external microphone.
    file_audio = None
    if cfg.horn_enabled and os.path.isfile(str(cfg.source)):
        from detector.audio import decode_file_audio
        file_audio = decode_file_audio(cfg.source, cfg.audio_rate)
        if file_audio is None:
            print("NO SOUND could be read from the video file (it has no sound track, or imageio-ffmpeg is not "
                  "installed: python -m pip install imageio-ffmpeg). Horn detection and sound clips need sound.")
        else:
            print(f"Sound found in the video file: {len(file_audio) / cfg.audio_rate:.0f} seconds.")
    # Violations, heartbeats and settings go over the network in a background thread: a slow or unreachable
    # web system must never make the camera wait.
    net = resilience.BackgroundClient(client)
    pipeline = Pipeline(tracker, estimator, net, limit, cfg.speed_margin_kmh,
                        plate_reader=plate_reader, jpeg_quality=cfg.jpeg_quality,
                        video_lag_s=0.0 if file_audio is not None else cfg.video_lag_s, horn_min_box_px=cfg.horn_min_box_px,
                        mic_offset_db=cfg.mic_offset_db, clips=clips,
                        parked_after_s=cfg.parked_after_s,
                        horn_min_level_db=(remote or {}).get("honk_db_threshold"),
                        horn_min_seconds=(remote or {}).get("honk_min_seconds", 0.0),
                        horn_zone=(lambda box, size: calibration.zone.contains(
                            *calibration.to_world((box[0] + box[2]) / 2.0, box[3], size)))
                        if cfg.horn_zone_only else None,
                        horn_lookahead_s=cfg.horn_lookahead_s, report_unseen_horns=cfg.horn_report_unseen)
    pipeline.flag_on_lower_bound = cfg.flag_on_lower_bound
    if platecam:
        pipeline.plate_view = platecam.picture_near     # the plate camera's picture on every evidence photo
    pipeline.speed_tolerance_pct = cfg.speed_tolerance_pct
    pipeline.site_name = cfg.site_name.strip()
    pipeline.show_raw = cfg.show_raw_boxes
    pipeline.horn_once_per_pass = cfg.horn_once_per_pass
    pipeline.photo_layout = cfg.live_layout if platecam else "pip"
    if cfg.show_raw_boxes:
        log.warning("Test mode: the live feed shows every raw detection in orange with why it does not count "
                    "(show_raw_boxes). Turn it off when you are done.")
    pipeline.photo_drawer = lambda image, tracks, focus: draw_preview(image, pipeline, calibration, tracks, focus, cfg.show_zone)
    listener = None
    if cfg.horn_enabled:
        from detector.audio import AudioListener, HornDetector
        device = cfg.audio_device.strip()
        listener = AudioListener(
            HornDetector(cfg.audio_rate, min_excess_db=cfg.horn_min_excess_db, min_tonal=cfg.horn_min_tonal,
                         min_similarity=cfg.horn_min_similarity, min_duration_s=cfg.horn_min_duration_s,
                         cooldown_s=cfg.horn_cooldown_s),
            device=(int(device) if device.isdigit() else device or None))
        if os.path.exists(cfg.horn_model):
            try:
                from detector.horn_classifier import HornClassifier
                listener.classifier = HornClassifier(cfg.horn_model, head_path=cfg.horn_head)
                listener.min_score = (cfg.horn_head_min_score or listener.classifier.default_min_score
                                      or cfg.horn_model_min_score)
                listener.talk_floor = cfg.horn_talk_floor
                listener.only_honking = cfg.horn_only_honking
                if listener.classifier.head is not None:
                    print(f"Horn layer fine-tuned on horn recordings is on ({cfg.horn_head}).")
                print(f"Horn sound model on ({cfg.horn_model}): only honking counts"
                      + (" (any other sound heard more clearly than the horn is ignored)." if cfg.horn_only_honking
                         else "; talking, music, alarms and animals are ignored."))
            except Exception as exc:  # noqa: BLE001
                print(f"Could not load the horn sound model ({exc}). Using the frequency check only.")
        else:
            print(f"No horn sound model at {cfg.horn_model}: using the frequency check only (see README).")
        if file_audio is not None:
            from detector.audio import FileAudioListener
            file_listener = FileAudioListener(listener.detector, file_audio)
            file_listener.classifier, file_listener.min_score = listener.classifier, listener.min_score
            file_listener.talk_floor = listener.talk_floor
            file_listener.only_honking = getattr(listener, "only_honking", True)
            listener = file_listener
        try:
            listener.start()
        except Exception as exc:  # noqa: BLE001
            log.error("Could not open the microphone (%s). Running without horn detection. "
                      "Run horn_tool.py devices to see the choices.", exc)
            listener = None
    else:
        log.warning("Horn detection is off: set horn_enabled to true in the config to turn it on.")
    source = FrameSource(cfg.source, realtime=args.realtime, camera_audio_off=cfg.camera_audio_off)
    source.max_lag_s = cfg.max_frame_lag_s
    if not source.is_file and cfg.camera_audio_off and str(cfg.source).lower().startswith(("rtsp://", "rtsps://")):
        log.info("The camera's own sound is switched off: only the external microphone is used.")
    taps = []          # everything that wants the microphone's sound: the clips and the live feed
    if listener:
        listener.tap = lambda samples, t0: [tap(samples, t0) for tap in taps]
    if clips and listener:
        if file_audio is not None:
            clips.audio_rate = cfg.audio_rate
            clips.audio_lag_s = 0.0
            clips.audio_on = True
            taps.append(clips.add_audio)
            log.info("Video clips and sound clips use the sound of the video file.")
        elif source.is_file:
            log.info("Video file without sound: clips have no sound (the microphone does not hear a recording).")
        else:
            clips.audio_rate = cfg.audio_rate
            clips.audio_lag_s = cfg.video_lag_s
            clips.audio_on = True
            taps.append(clips.add_audio)
            log.info("Video clips will include the sound from the microphone.")
    elif clips:
        log.info("Video clips have no sound: turn on horn_enabled and plug in the microphone to add it.")
    # the models take their graphics memory first (a blank picture each), and only then does the live feed's video
    # encoder (NVENC) start on the same card, in what is left: started together, the models ran out of memory
    if cfg.device != "cpu":
        resilience.warm_models([tracker, platecam.tracker if platecam else None,
                                plate_reader.detector if plate_reader else None])
        mem = resilience.gpu_memory(cfg.device)
        if mem:
            log.info("Graphics card memory: %.1f GB used, %.1f GB free.", mem[0], mem[1])
    show = args.preview or cfg.show_preview
    live = None
    stream = None
    if cfg.live_port:
        # the live feed with sound, which the web page can pause and rewind (a camera only, not a video file)
        if cfg.live_sound and not source.is_file:
            from detector.livestream import LiveStream
            stream = LiveStream(cfg.live_folder, fps=cfg.clip_fps,
                                size=(cfg.live_width, cfg.live_width * 9 // 16) if cfg.live_width > 0 else None,
                                audio_rate=cfg.audio_rate, audio_lag_s=cfg.video_lag_s, dvr_minutes=cfg.live_dvr_minutes,
                                crf=cfg.live_crf, encoder=cfg.live_encoder, segment_s=cfg.live_segment_s,
                                online_width=cfg.live_online_width, online_crf=cfg.live_online_crf,
                                online_segment_s=cfg.live_online_segment_s)
            if stream.start():
                if listener:
                    taps.append(stream.add_audio)
            else:
                stream = None
        try:
            live = LiveFeed(cfg.live_port, cfg.live_host, stream_folder=cfg.live_folder if stream else None)
            if stream:
                live.stream_ready = lambda: stream.running
        except OSError as exc:
            log.warning("Live feed is off (port %s is busy or blocked: %s).", cfg.live_port, exc)

    # A camera, not a file: watch for a frozen stream, and for the camera being moved after calibration.
    live_camera = not source.is_file
    monitor = None
    if live_camera and cfg.camera_check_s > 0:
        monitor = resilience.CameraShiftMonitor(cfg.calibration, every_s=cfg.camera_check_s,
                                                max_shift=cfg.camera_max_shift)

    def before_restart():
        if clips:
            try:
                clips.close()           # violations waiting for their clip go out with what was recorded
            except Exception:  # noqa: BLE001
                log.exception("Could not finish the waiting clips")
        net.drain(20)
    def mic_state():
        """online, offline (reconnecting) or off (horn detection turned off in the config)."""
        if not cfg.horn_enabled:
            return "off"
        return "online" if (listener is not None and getattr(listener, "active", False)) else "offline"

    reported = {"camera": None, "mic": None, "text": "starting", "at": 0.0}   # what the web system was last told

    def report(text, camera):
        mic = mic_state()
        reported.update(camera=camera, mic=mic, text=text, at=time.monotonic(),
                        plate=platecam.connected() if platecam else None)
        net.heartbeat(text, camera=camera, mic=mic)

    def camera_seen(within_s=10.0):
        """Did the camera reader get a picture lately? (Files and cameras without the reader count as seen.)"""
        age = getattr(source, "picture_age", lambda: None)() if live_camera else 0.0
        return age is not None and age < within_s

    def camera_down(seconds):
        # no picture has reached the main loop for a while: if the camera reader is still getting pictures, the
        # camera is fine and the main loop is only busy (saving a violation, reading a plate): say nothing
        if camera_seen():
            return
        report(f"no camera picture for {seconds:.0f} s", "offline")

    def pulse():
        """Every heartbeat, even when the main loop is busy: the camera's real state, from its reader."""
        import threading
        stop = threading.Event()
        def run():
            while not stop.wait(5.0):
                if time.monotonic() - reported["at"] >= cfg.heartbeat_s:
                    report(reported["text"], "online" if camera_seen() else "offline")
        threading.Thread(target=run, name="roadsense-pulse", daemon=True).start()
        return stop
    pulse_stop = pulse()
    watchdog = resilience.FrameWatchdog(cfg.frame_stall_s if live_camera else 0, on_stall=before_restart,
                                        alive=source.retry_activity, on_quiet=camera_down)

    log.info("Running. Flagging vehicles above %.1f km/h. Press Ctrl+C to stop.", pipeline.flag_above_kmh)
    last_beat = last_cfg = last_disk = time.monotonic()
    frames, fps_since, fps = 0, time.monotonic(), 0.0
    skip_seen, skip_said = 0, time.monotonic()
    last = None
    errors, disk_low = 0, False
    try:
        for frame in source.frames():
            last = frame
            watchdog.beat()
            try:
                if listener:
                    if file_audio is not None:
                        listener.advance(frame)
                    for horn in listener.poll():
                        pipeline.add_horn(horn)
                if monitor and monitor.check(frame.image):
                    pipeline.speed_hold_reason = ("the camera has moved since it was calibrated"
                                                  if monitor.moved and cfg.hold_speed_if_camera_moved else None)
                pipeline.process(frame.image, frame.t, frame.wall)
                if platecam:
                    platecam.step(pipeline.track_log, frame.t, frame.image, frame.wall)
                frames += 1
                now = time.monotonic()
                if now - fps_since >= 5:
                    fps, frames, fps_since = frames / (now - fps_since), 0, now
                # once a minute, if frames were skipped to stay live: how far the detector is from keeping up
                if now - skip_said >= 60:
                    n = getattr(source, "skipped", 0) - skip_seen
                    if n > 0:
                        log.info("Staying live: %d camera frames skipped in the last minute, as the detector handles "
                                 "about %.0f a second. Speeds are not affected; a smaller imgsz would let it keep up.",
                                 n, fps)
                    skip_seen, skip_said = getattr(source, "skipped", 0), now
                if now - last_disk >= 600:
                    free = resilience.disk_free_gb(cfg.outbox_dir if os.path.isdir(cfg.outbox_dir) else ".")
                    disk_low = free is not None and free < cfg.min_free_gb
                    if disk_low:
                        log.warning("Only %.1f GB free on the disk. Clips, photos and queued records need space: "
                                    "delete old recordings or move the evidence folder.", free)
                    last_disk = now
                # a change of the camera or the microphone is reported at once, the rest every heartbeat_s
                changed = reported["camera"] != "online" or reported["mic"] != mic_state() or \
                    (platecam is not None and reported.get("plate") != platecam.connected())
                if changed or now - last_beat >= cfg.heartbeat_s:
                    extra = (", camera moved" if monitor and monitor.moved else "") + (", disk low" if disk_low else "")
                    if cfg.device == "cpu" and gpu_wanted:
                        extra += ", NO GPU (slow)"
                    if platecam and not platecam.connected():
                        extra += ", plate camera offline"
                    elif platecam and platecam.H is None:
                        extra += ", plate camera view not found"
                    if net.backlog() > 5:
                        extra += f", {net.backlog()} uploads waiting"
                    # how far the detector's picture (and so the live feed) runs behind the camera, when it is
                    # more than the moment it always takes to draw: the detector is catching up
                    if stream is not None and stream.behind_s() > 1.5:
                        extra += f", picture {stream.behind_s():.1f} s behind the camera"
                        if now - last_beat >= cfg.heartbeat_s:
                            log.info("The detector's picture runs %.1f s behind the camera (it is catching up).", stream.behind_s())
                    report(f"{fps:.0f} fps, {pipeline.stats['violations']} sent{extra}", "online")
                    if now - last_beat >= cfg.heartbeat_s:
                        net.flush_outbox()
                    last_beat = now
                if now - last_cfg >= cfg.config_refresh_s:
                    net.refresh(plate_reader is not None)
                    last_cfg = now
                fresh = net.take_refresh()      # settings fetched in the background arrive here
                if fresh:
                    remote_cfg, verified = fresh
                    if remote_cfg:
                        pipeline.speed_limit_kmh = remote_cfg.get("speed_limit_kmh", pipeline.speed_limit_kmh)
                        # the horn limits set on the website apply without restarting the detector
                        pipeline.horn_min_level_db = remote_cfg.get("honk_db_threshold", pipeline.horn_min_level_db)
                        pipeline.horn_min_seconds = remote_cfg.get("honk_min_seconds", pipeline.horn_min_seconds)
                    if plate_reader and verified is not None:
                        plate_reader.set_verified(verified)
                # One picture with boxes, speeds and plates serves the live feed, the preview window,
                # the video clip and the photo evidence.
                shown = draw_preview(frame.image, pipeline, calibration, show_zone=cfg.show_zone)
                if platecam:
                    # both views in one picture: the plate camera's in a corner (live_layout)
                    from detector.platecam import compose
                    plate_pic, note = platecam.live_picture()
                    shown = compose(shown, plate_pic, cfg.live_layout, note, width=cfg.stack_width)
                if live and live.wanted():
                    live.update(shown)
                if stream:
                    stream.add_frame(shown, frame.t)
                if clips:
                    clips.add(shown, frame.wall.timestamp())
                if show:
                    cv2.imshow("RoadSense (Q to stop)", fit_for_screen(shown))
                    if cv2.waitKey(1) & 0xFF in (ord("q"), 27):
                        break
                errors = 0
            except (KeyboardInterrupt, SystemExit):
                raise
            except Exception:  # noqa: BLE001 - one bad frame must not stop the system at the gate
                errors += 1
                if errors == 1 or errors % 10 == 0:
                    log.exception("Error while handling a frame (%d in a row). Carrying on.", errors)
                if errors >= 25:
                    log.error("The same error keeps happening. Stopping so run_forever.py can start fresh.")
                    raise
    except KeyboardInterrupt:
        pass
    finally:
        watchdog.stop()
        pulse_stop.set()
        source.close()
        if platecam:
            platecam.close()
            log.info("Plate camera: %d pictures searched (%d skipped), %d sightings of vehicles "
                     "linked to the main camera's (%s).",
                     platecam.stats["frames"], platecam.stats.get("skipped", 0), platecam.stats["linked"],
                     f"view {platecam.how}" if platecam.H is not None else "its view was never found")
        if live:
            live.close()
        if stream:
            stream.stop()
        if listener:
            listener.stop()
            for horn in listener.poll():
                pipeline.add_horn(horn)
        if last is not None:
            pipeline.flush(last.wall)   # vehicles still in view when the video ended
        if clips:
            clips.close()               # finish clips still waiting for their last seconds
        if not net.drain(60):
            log.warning("Some uploads were still running at shut-down; they are in the outbox if they failed.")
        sent = client.flush_outbox()
        log.info("Stopped. %d vehicles measured, %d speeding, %d horn violations. %d queued records "
                 "delivered on exit.", pipeline.stats["valid"], pipeline.stats["violations"],
                 pipeline.stats["horns"], sent)
        if client.pending():
            log.warning("%d records are still waiting in '%s'. They send next time the web system is "
                        "reachable.", len(client.pending()), cfg.outbox_dir)
        if show:
            cv2.destroyAllWindows()
        instance.release()


if __name__ == "__main__":
    main()
