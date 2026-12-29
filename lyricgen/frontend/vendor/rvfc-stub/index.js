/**
 * Original fallback for HTMLVideoElement.requestVideoFrameCallback.
 *
 * Chrome 83+, Firefox 100+ and Safari 15.4+ already implement the method.
 * This module only fills the gap for older engines so a subtitle renderer
 * that schedules work from that callback keeps painting. It is not derived
 * from rvfc-polyfill.
 *
 * The callback receives the fields defined by the HTML spec for
 * VideoFrameRequestCallback:
 * https://html.spec.whatwg.org/multipage/media.html#dom-htmlvideoelement-requestvideoframecallback
 */
(function installRequestVideoFrameCallback() {
  var proto = typeof HTMLVideoElement === "function" ? HTMLVideoElement.prototype : null;
  if (!proto || typeof proto.requestVideoFrameCallback === "function") return;
  if (typeof requestAnimationFrame !== "function") return;

  var nextTicket = 0;
  var queues = new WeakMap();
  var lastPaint = new WeakMap();

  function readTime(video) {
    var time = video.currentTime;
    return typeof time === "number" && isFinite(time) ? Math.max(0, time) : 0;
  }

  // One paint per presented frame. While playback is moving, wait until the
  // media clock changes. While paused, do not schedule another paint of the
  // same timestamp: the caller re-registers immediately and would otherwise
  // spin on every animation frame.
  function waitingForNewFrame(video) {
    var previous = lastPaint.get(video);
    if (!previous) return false;
    return readTime(video) === previous.time;
  }

  proto.requestVideoFrameCallback = function requestVideoFrameCallback(callback) {
    var video = this;
    var queue = queues.get(video);
    if (!queue) {
      queue = new Map();
      queues.set(video, queue);
    }
    var ticket = ++nextTicket;

    function step(now) {
      if (!queue.has(ticket)) return;
      if (waitingForNewFrame(video)) {
        queue.set(ticket, requestAnimationFrame(step));
        return;
      }
      queue.delete(ticket);
      var mediaTime = readTime(video);
      lastPaint.set(video, { time: mediaTime });
      callback(now, {
        presentationTime: now,
        expectedDisplayTime: now,
        width: video.videoWidth || 0,
        height: video.videoHeight || 0,
        mediaTime: mediaTime,
        presentedFrames: 0,
        processingDuration: 0,
      });
    }

    queue.set(ticket, requestAnimationFrame(step));
    return ticket;
  };

  proto.cancelVideoFrameCallback = function cancelVideoFrameCallback(ticket) {
    var queue = queues.get(this);
    if (!queue) return;
    var frame = queue.get(ticket);
    if (frame) cancelAnimationFrame(frame);
    queue.delete(ticket);
  };
})();
