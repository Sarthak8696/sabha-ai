const INVALID_AUDIO = "The speech provider returned audio the browser couldn’t play.";

function waitForMedia(target, event, signal, start) {
  return new Promise((resolve, reject) => {
    const listeners = new AbortController();
    function finish(error) {
      signal.removeEventListener("abort", aborted);
      listeners.abort();
      if (error) reject(error);
      else resolve();
    }
    const aborted = () => finish(signal.reason);
    if (signal.aborted) { aborted(); return; }
    const options = { once: true, signal: listeners.signal };
    signal.addEventListener("abort", aborted, { once: true });
    target.addEventListener(event, () => finish(), options);
    target.addEventListener("error", () => finish(new Error(INVALID_AUDIO)), options);
    try { start?.(); }
    catch (error) { finish(error); }
  });
}

async function appendAudio(body, media, type, signal) {
  const buffer = media.addSourceBuffer(type);
  const reader = body.getReader();
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      await waitForMedia(buffer, "updateend", signal, () => buffer.appendBuffer(value));
    }
    signal.throwIfAborted();
    media.endOfStream();
  } finally {
    reader.releaseLock();
  }
}

export class ReplyPlayback {
  constructor(onChange) {
    this.onChange = onChange;
  }

  unlock() {
    this.context ??= new AudioContext();
    return this.context.state === "running" ? Promise.resolve() : this.context.resume();
  }

  get active() {
    return Boolean(this.request);
  }

  get playing() {
    return Boolean(this.started);
  }

  stop() {
    const request = this.request;
    this.request = null;
    this.started = false;
    request?.abort();
    this.onChange();
  }

  play(url, timing, onStart) {
    return this.playReply(async (signal, started) => {
      const response = await fetch(url, { signal });
      if (!response.ok) {
        const { detail } = await response.json().catch(() => ({}));
        throw new Error(typeof detail === "string" ? detail : "Couldn’t load the spoken reply.");
      }
      if (timing) timing.ttsServer = response.headers.get("Server-Timing");
      const type = response.headers.get("Content-Type");
      if (response.body && type && globalThis.MediaSource?.isTypeSupported(type)) {
        await this.playStream(response.body, type, signal, started);
      } else {
        await this.playClip(response, signal, started);
      }
    }, timing, onStart);
  }

  playClips(stream, timing, onStart) {
    return this.playReply(async (signal, started) => {
      const reader = stream.getReader();
      const cancel = () => { void reader.cancel().catch(() => {}); };
      signal.addEventListener("abort", cancel, { once: true });
      try {
        for (;;) {
          const { value, done } = await reader.read();
          if (done) return;
          await this.playClip(new Response(value), signal, started);
          if (!signal.aborted) {
            this.started = false;
            this.onChange();
          }
        }
      } finally {
        signal.removeEventListener("abort", cancel);
        cancel();
        reader.releaseLock();
      }
    }, timing, onStart);
  }

  async playReply(run, timing, onStart) {
    this.stop();
    if (this.context?.state !== "running") {
      throw new Error("Audio is blocked. Select Play last reply to enable sound.");
    }
    const request = new AbortController();
    this.request = request;
    this.onChange();
    let first = true;
    const started = () => {
      if (request.signal.aborted) return;
      this.started = true;
      if (first) {
        first = false;
        if (timing) timing.audioStarted = performance.now();
        onStart?.();
      }
      this.onChange();
    };
    try {
      await run(request.signal, started);
      request.signal.throwIfAborted();
      return true;
    } catch (error) {
      if (request.signal.aborted) return false;
      if (error.name === "NotAllowedError") {
        throw new Error("Audio is blocked. Select Play last reply to enable sound.");
      }
      throw error;
    } finally {
      if (this.request === request) this.stop();
    }
  }

  async playStream(body, type, signal, started) {
    const media = new MediaSource();
    const audio = new Audio();
    const url = URL.createObjectURL(media);
    const release = () => {
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
    };
    signal.addEventListener("abort", release, { once: true });
    try {
      await waitForMedia(media, "sourceopen", signal, () => { audio.src = url; });
      audio.addEventListener("playing", started, { once: true, signal });
      const ended = waitForMedia(audio, "ended", signal);
      await Promise.all([appendAudio(body, media, type, signal), audio.play(), ended]);
    } finally {
      signal.removeEventListener("abort", release);
      if (!signal.aborted) release();
      URL.revokeObjectURL(url);
    }
  }

  async playClip(response, signal, started) {
    const bytes = await response.arrayBuffer();
    const buffer = await this.context.decodeAudioData(bytes).catch(() => {
      throw new Error(INVALID_AUDIO);
    });
    signal.throwIfAborted();
    const source = this.context.createBufferSource();
    source.buffer = buffer;
    source.connect(this.context.destination);
    const stop = () => source.stop();
    signal.addEventListener("abort", stop, { once: true });
    try {
      await waitForMedia(source, "ended", signal, () => {
        source.start();
        started();
      });
    } finally {
      signal.removeEventListener("abort", stop);
      source.disconnect();
    }
  }
}
