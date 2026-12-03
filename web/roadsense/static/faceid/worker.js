/* Face ID's face model (face-api), run beside the page instead of on it (face.js starts it).
   Loading the model, getting the graphics card ready for it, and every look at the camera's picture take time:
   on the page itself they would hold up its animations (the sign-in page opening, the camera opening, the
   scan). Here they never do. The page sends a still of the camera; this answers with the faces in it: where each is,
   its 68 points, and when asked, its face print (128 numbers). Nothing is kept here, and nothing leaves the laptop. */
"use strict";
var f = null;

self.onmessage = function (e) {
  var m = e.data;
  if (m.type === "load") load(m);
  else if (m.type === "look") look(m);
};

function load(m) {
  try {
    importScripts(m.lib);
    f = self.faceapi;
    // face-api looks for a web page around it; here there is none, so it is told what to use instead
    var none = function () { throw new Error("not in a worker"); };
    f.env.setEnv({
      Canvas: OffscreenCanvas, CanvasRenderingContext2D: OffscreenCanvasRenderingContext2D,
      Image: function () {}, ImageData: ImageData, Video: function () {},
      createCanvasElement: function () { return new OffscreenCanvas(1, 1); },
      createImageElement: none, createVideoElement: none, readFile: none,
      fetch: function (url, init) { return fetch(url, init); }
    });
  } catch (err) { return failed(err); }
  Promise.resolve(f.tf.setBackend("webgl")).then(function (ok) {
    // only with the graphics card (the processor alone would be too slow to see a blink)
    if (!ok || f.tf.getBackend() !== "webgl") throw new Error("no WebGL in a worker");
    return f.tf.ready();
  }).then(function () {
    return Promise.all([f.nets.tinyFaceDetector.loadFromUri(m.base), f.nets.faceLandmark68Net.loadFromUri(m.base),
                        f.nets.faceRecognitionNet.loadFromUri(m.base)]);
  }).then(warm).then(function () { postMessage({ type: "ready" }); }, failed);
}

function failed(err) { postMessage({ type: "failed", message: String(err && err.message || err) }); }

// one go of each part on a blank picture, so the graphics card has everything ready and the first real look is quick
function warm() {
  var tf = f.tf, a = tf.zeros([224, 224, 3]), b = tf.zeros([112, 112, 3]), c = tf.zeros([150, 150, 3]);
  return Promise.resolve(f.nets.tinyFaceDetector.locateFaces(a, new f.TinyFaceDetectorOptions({ inputSize: 416, scoreThreshold: 0.45 })))
    .then(function () { return f.nets.faceLandmark68Net.detectLandmarks(b); })
    .then(function () { return f.nets.faceRecognitionNet.computeFaceDescriptor(c); })
    .catch(function () {})                       // (a warm-up that fails changes nothing)
    .then(function () { a.dispose(); b.dispose(); c.dispose(); });
}

function look(m) {
  Promise.resolve().then(function () {
    // the still on a canvas, as the page gives face-api its video: the faces are then cut out and sized exactly as
    // on the page, so a face print taken here matches one taken there
    var picture = new OffscreenCanvas(m.bitmap.width, m.bitmap.height);
    picture.getContext("2d").drawImage(m.bitmap, 0, 0);
    var q = f.detectAllFaces(picture, new f.TinyFaceDetectorOptions({ inputSize: m.size, scoreThreshold: 0.45 })).withFaceLandmarks();
    return m.print ? q.withFaceDescriptors() : q;
  }).then(function (list) {
    postMessage({ id: m.id, list: list.map(function (r) {
      var b = r.detection.box;
      return { score: r.detection.score, box: [b.x, b.y, b.width, b.height],
               points: r.landmarks.positions.map(function (p) { return [p.x, p.y]; }),
               descriptor: r.descriptor ? Array.prototype.slice.call(r.descriptor) : null };
    }) });
  }).catch(function (err) {
    postMessage({ id: m.id, error: String(err && err.message || err) });
  }).then(function () {
    try { m.bitmap.close(); } catch (e) {}
  });
}
