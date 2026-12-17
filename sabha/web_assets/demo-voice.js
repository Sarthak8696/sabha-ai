import { ReplyPlayback } from "./reply-playback.mjs";
import { SpeechTurns, speechWav } from "./turn-detection.mjs";

export function setupDemoVoice({ mic, label = mic.querySelector("span"), status, onTurn, detectTurn, onError, onSpeech, canStart }) {
  const supported = Boolean(navigator.mediaDevices?.getUserMedia && window.AudioWorkletNode && window.AudioContext);
  const playback = new ReplyPlayback(render);
  const queue = [];
  let capture;
  let request;
  let opening = false;
  let speaking = false;
  let captureVersion = 0;
  let speechVersion = 0;

  function render() {
    mic.disabled = opening || !supported;
    mic.setAttribute("aria-pressed", String(Boolean(capture)));
    if (label) label.textContent = capture ? "Mute mic" : "Enable mic";
    onSpeech?.(speaking ? "participant" : playback.playing ? "assistant" : "idle");
    status.textContent = speaking ? "Hearing you"
      : playback.playing ? "Sabha AI speaking"
      : playback.active ? "Preparing speech…"
      : request ? "Checking your question…"
      : capture ? "Listening"
      : opening ? "Starting microphone…"
      : supported ? "Microphone off" : "Microphone unavailable";
  }

  function release(stream, context, worklet) {
    if (worklet) {
      worklet.port.onmessage = null;
      worklet.disconnect();
    }
    stream?.getTracks().forEach(track => track.stop());
    void context?.close().catch(() => {});
  }

  function stop() {
    captureVersion++;
    opening = false;
    speaking = false;
    queue.length = 0;
    request?.abort();
    request = undefined;
    if (capture) {
      const { stream, context, worklet, turns } = capture;
      capture = undefined;
      turns.reset();
      release(stream, context, worklet);
    }
    playback.stop();
  }

  async function play(url) {
    if (!url || speaking) return;
    const version = captureVersion;
    const onset = speechVersion;
    try {
      await playback.unlock();
      if (version === captureVersion && onset === speechVersion) await playback.play(url);
    } catch (error) {
      if (version === captureVersion && onset === speechVersion) onError?.(error);
    }
  }

  async function drain() {
    if (request || !queue.length) return;
    const current = new AbortController();
    request = current;
    render();
    try {
      while (!current.signal.aborted && queue.length) {
        const { audio, onset } = queue.shift();
        try {
          const { replyAudioUrl } = await onTurn(audio, current.signal, clips => {
            if (current.signal.aborted || onset !== speechVersion) {
              void clips.cancel().catch(() => {});
              return;
            }
            void playback.playClips(clips).catch(error => {
              void clips.cancel().catch(() => {});
              if (!current.signal.aborted && onset === speechVersion) onError?.(error);
            });
          });
          if (!current.signal.aborted && onset === speechVersion) void play(replyAudioUrl);
        } catch (error) {
          if (!current.signal.aborted) onError?.(error);
        }
      }
    } finally {
      if (request === current) request = undefined;
      render();
    }
  }

  async function start() {
    if (!supported || opening || (canStart && !canStart())) return;
    opening = true;
    const version = ++captureVersion;
    render();
    void playback.unlock().catch(() => {});
    let context;
    let stream;
    let worklet;
    try {
      context = new AudioContext();
      const resumed = context.resume();
      resumed.catch(() => {});
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      await resumed;
      if (version !== captureVersion) return;
      await context.audioWorklet.addModule("/assets/mic-processor.js");
      if (version !== captureVersion) return;
      worklet = new AudioWorkletNode(context, "sabha-mic");
      const turns = new SpeechTurns({
        onStart() {
          speaking = true;
          speechVersion++;
          playback.stop();
        },
        isComplete: detectTurn && ((frames, signal) => detectTurn(speechWav(frames, context.sampleRate), signal)),
        onTurn(frames) {
          speaking = false;
          if (queue.length < 6) {
            queue.push({ audio: speechWav(frames, context.sampleRate), onset: speechVersion });
            void drain();
          } else onError?.(new Error("Wait for Sabha AI before speaking again."));
          render();
        },
      });
      worklet.port.onmessage = ({ data }) => {
        if (capture?.worklet === worklet) turns.push(data);
      };
      const disconnected = () => {
        if (capture?.worklet !== worklet) return;
        stop();
        onError?.(new Error("Microphone disconnected. Enable it to listen again."));
      };
      worklet.addEventListener("processorerror", disconnected, { once: true });
      for (const track of stream.getAudioTracks()) track.addEventListener("ended", disconnected, { once: true });
      context.createMediaStreamSource(stream).connect(worklet).connect(context.destination);
      capture = { stream, context, worklet, turns };
    } catch {
      if (version === captureVersion) onError?.(new Error("Couldn’t start the microphone. Check browser permissions or type your question."));
    } finally {
      if (capture?.worklet !== worklet || !capture) release(stream, context, worklet);
      if (version === captureVersion) opening = false;
      render();
    }
  }

  mic.addEventListener("click", () => {
    if (capture) stop();
    else void start();
  });
  window.addEventListener("pagehide", stop);
  render();
  return { stop, play };
}
