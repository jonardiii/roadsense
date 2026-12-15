"""Talks to the RoadSense web system. Violations that can't be delivered are kept on disk
and retried, so a Wi-Fi drop or a restarted website never loses a record."""
import json
import logging
import os
import shutil
import time
import uuid

import requests

log = logging.getLogger("roadsense.api")

SENT, QUEUED, REJECTED = "sent", "queued", "rejected"


class ApiClient:
    def __init__(self, base_url, api_key, outbox_dir="outbox", timeout=8):
        self.base = base_url.rstrip("/") + "/api/v1"
        self.headers = {"X-API-Key": api_key}
        self.timeout = timeout
        self.outbox = outbox_dir
        self.rejected_dir = os.path.join(outbox_dir, "rejected")
        os.makedirs(self.outbox, exist_ok=True)
        os.makedirs(self.rejected_dir, exist_ok=True)

    # ---- read ----
    def _get(self, path):
        try:
            r = requests.get(self.base + path, headers=self.headers, timeout=self.timeout)
        except requests.RequestException as exc:
            log.warning("Could not reach the web system: %s", exc)
            return None
        if r.status_code == 401:
            log.error("The web system refused the API key. Copy the current key from Settings.")
            return None
        if not r.ok:
            log.warning("GET %s returned HTTP %s", path, r.status_code)
            return None
        try:
            return r.json()
        except ValueError:
            # not the web system answering (a Wi-Fi login page, another program on the port)
            log.warning("GET %s did not return RoadSense data. Is api_url right?", path)
            return None

    def config(self):
        """Thresholds from the web Settings page, or None if unreachable."""
        data = self._get("/config")
        return data if isinstance(data, dict) and "speed_limit_kmh" in data else None

    def plates(self):
        data = self._get("/plates")
        plates = data.get("plates") if isinstance(data, dict) else None
        return [str(p) for p in plates] if isinstance(plates, list) else None

    def heartbeat(self, info="", camera=None, mic=None, horn_min_score=None):
        """Tell the web system the detector is running. camera: "online" or "offline"; mic: "online", "offline"
        (reconnecting) or "off" (horn detection turned off). horn_min_score: how sure the sound model must be that
        it heard a horn (0 to 1) before the detector sends it; Settings shows it as the Horn Confidence it starts
        from."""
        body = {"info": info}
        if camera:
            body["camera"] = camera
        if mic:
            body["mic"] = mic
        if horn_min_score is not None:
            body["horn_min_score"] = round(float(horn_min_score), 3)
        try:
            r = requests.post(self.base + "/heartbeat", json=body,
                              headers=self.headers, timeout=self.timeout)
            return r.ok
        except requests.RequestException:
            return False

    # ---- write ----
    def _post_violation(self, fields, jpeg, video=None, audio=None, partner=None):
        files = {}
        if partner:          # the photo of the vehicle's other record of this pass, stamped with both violations
            files["partner_image"] = ("partner.jpg", partner, "image/jpeg")
        if jpeg:
            files["image"] = ("evidence.jpg", jpeg, "image/jpeg")
        if video:
            files["video"] = ("evidence.mp4", video, "video/mp4")
        if audio:
            files["audio"] = ("evidence.wav", audio, "audio/wav")
        return requests.post(self.base + "/violations", data=fields, files=files or None,
                             headers=self.headers,
                             timeout=max(self.timeout, 40) if (video or audio) else self.timeout)

    def send_violation(self, fields, jpeg=None, video=None, audio=None, partner=None):
        """Send now; on a network or server problem keep it in the outbox. Returns a status."""
        # every record gets its own id, which stays with it in the outbox: if it is sent again because the answer
        # was lost, the web system knows it already has it (and never mistakes two different vehicles for one)
        fields = dict(fields)
        fields.setdefault("event_id", uuid.uuid4().hex)
        try:
            r = self._post_violation(fields, jpeg, video, audio, *([partner] if partner else []))
        except requests.RequestException as exc:
            log.warning("Web system unreachable (%s). Saved to the outbox.", exc)
            self._enqueue(fields, jpeg, video, audio, partner)
            return QUEUED
        return self._handle(r, fields, jpeg, enqueue_on_retryable=True, video=video, audio=audio, partner=partner)

    def _handle(self, r, fields, jpeg, enqueue_on_retryable, video=None, audio=None, partner=None):
        if r.status_code in (200, 201):
            return SENT
        if r.status_code == 401 or r.status_code >= 500:
            log.error("Web system answered HTTP %s. Keeping the record to retry.", r.status_code)
            if enqueue_on_retryable:
                self._enqueue(fields, jpeg, video, audio, partner)
            return QUEUED
        log.error("Web system rejected a record (HTTP %s): %s", r.status_code, r.text[:200])
        self._stash(fields, jpeg, self.rejected_dir, video, audio, partner)
        return REJECTED

    # ---- outbox ----
    @staticmethod
    def _write(path, data, mode="wb"):
        """Write a file so that it is either complete or not there: a power cut while writing leaves only a
        .part file, never a half-written record."""
        part = path + ".part"
        with open(part, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as fh:
            if "b" in mode:
                fh.write(data)
            else:
                json.dump(data, fh)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(part, path)

    def _stash(self, fields, jpeg, folder, video=None, audio=None, partner=None):
        # the time first, so the outbox sends the oldest record first
        name = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:12]
        try:
            # photo and clip first, the .json last: the outbox only picks up a record once its json exists
            if jpeg:
                self._write(os.path.join(folder, name + ".jpg"), jpeg)
            if video:
                self._write(os.path.join(folder, name + ".mp4"), video)
            if audio:
                self._write(os.path.join(folder, name + ".wav"), audio)
            if partner:
                self._write(os.path.join(folder, name + ".partner.jpg"), partner)
            self._write(os.path.join(folder, name + ".json"), fields, mode="w")
        except OSError as exc:
            # the disk is full or the folder is gone: at least the facts of the record stay in the log
            log.error("COULD NOT SAVE A RECORD to %s (%s). Free some disk space. The record was: %s",
                      folder, exc, json.dumps(fields))
            return None
        return name

    def _enqueue(self, fields, jpeg, video=None, audio=None, partner=None):
        self._stash(fields, jpeg, self.outbox, video, audio, partner)

    def pending(self):
        try:
            names = [f for f in os.listdir(self.outbox) if f.endswith(".json")]
        except OSError:
            return []

        def age(name):
            try:
                return os.path.getmtime(os.path.join(self.outbox, name)), name
            except OSError:
                return 0.0, name
        return sorted(names, key=age)

    def _set_aside(self, name, why):
        """Move a record that can never be sent (a damaged file) out of the way, so it cannot block the rest."""
        log.error("Queued record %s cannot be read (%s). Moved to %s for checking by hand.", name, why,
                  self.rejected_dir)
        base = os.path.join(self.outbox, name[:-5])
        for ext in (".json", ".jpg", ".mp4", ".wav", ".partner.jpg"):
            if os.path.exists(base + ext):
                try:
                    shutil.move(base + ext, os.path.join(self.rejected_dir, name[:-5] + ext))
                except OSError:
                    pass

    def flush_outbox(self):
        """Retry queued records, oldest first. Returns how many were delivered."""
        delivered = 0
        for name in self.pending():
            path = os.path.join(self.outbox, name)
            jpg_path = path[:-5] + ".jpg"
            mp4_path = path[:-5] + ".mp4"
            wav_path = path[:-5] + ".wav"
            partner_path = path[:-5] + ".partner.jpg"
            try:
                with open(path, encoding="utf-8") as fh:
                    fields = json.load(fh)
                if not isinstance(fields, dict):
                    raise ValueError("not a record")
                jpeg = video = audio = partner = None
                if os.path.exists(jpg_path):
                    with open(jpg_path, "rb") as fh:
                        jpeg = fh.read()
                if os.path.exists(mp4_path):
                    with open(mp4_path, "rb") as fh:
                        video = fh.read()
                if os.path.exists(wav_path):
                    with open(wav_path, "rb") as fh:
                        audio = fh.read()
                if os.path.exists(partner_path):
                    with open(partner_path, "rb") as fh:
                        partner = fh.read()
            except FileNotFoundError:
                continue                         # sent or moved meanwhile
            except (OSError, ValueError) as exc:
                self._set_aside(name, exc)
                continue
            try:
                r = self._post_violation(fields, jpeg, video, audio, *([partner] if partner else []))
            except requests.RequestException:
                break  # still offline; try again later
            status = self._handle(r, fields, jpeg, enqueue_on_retryable=False, video=video, audio=audio, partner=partner)
            if status == QUEUED:
                break
            # REJECTED: _handle stashed a copy in rejected/; drop the queued one
            for done in (path, jpg_path, mp4_path, wav_path, partner_path):
                try:
                    os.remove(done)
                except OSError:
                    pass
            if status == SENT:
                delivered += 1
        return delivered
