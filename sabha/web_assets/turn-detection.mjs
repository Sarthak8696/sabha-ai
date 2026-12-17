export const SILENCE_MS = 5000;
const FRAME_MS = 40;
const PROBE_AFTER_FRAMES = 800 / FRAME_MS;
const PROBE_WINDOW_FRAMES = 8000 / FRAME_MS;
const TAIL_FRAMES = 4;

export class SpeechTurns {
  constructor({ onStart, onTurn, isComplete, onDetectionError, onsetFrames }) {
    this.onStart = onStart;
    this.onTurn = onTurn;
    this.isComplete = isComplete;
    this.onDetectionError = onDetectionError;
    this.onsetFrames = onsetFrames;
    this.reset();
  }

  reset() {
    this.probe?.abort();
    this.probe = null;
    this.leadIn = [];
    this.frames = [];
    this.active = false;
    this.onset = 0;
    this.quiet = 0;
    this.lastVoiced = null;
  }

  push(frame) {
    const rms = Math.sqrt(frame.reduce((sum, value) => sum + value * value, 0) / frame.length);
    const voiced = rms >= 0.012;

    if (!this.active) {
      this.leadIn.push(frame);
      if (this.leadIn.length > 8) this.leadIn.shift();
      this.onset = voiced ? this.onset + 1 : 0;
      if (this.onset < (this.onsetFrames?.() ?? 4)) return;
      this.frames = this.leadIn;
      this.active = true;
      this.lastVoiced = performance.now();
      this.onStart();
      return;
    }

    this.frames.push(frame);
    if (voiced) {
      this.lastVoiced = performance.now();
      this.quiet = 0;
      this.probe?.abort();
      this.probe = null;
      return;
    }
    this.quiet++;
    if (this.quiet >= SILENCE_MS / FRAME_MS) this.finish("silence");
    else if (this.isComplete && this.quiet === PROBE_AFTER_FRAMES) void this.checkPause();
  }

  async checkPause() {
    const probe = new AbortController();
    this.probe = probe;
    const end = this.frames.length - this.quiet + TAIL_FRAMES;
    const window = this.frames.slice(Math.max(0, end - PROBE_WINDOW_FRAMES), end);
    try {
      const complete = await this.isComplete(window, probe.signal);
      if (complete && !probe.signal.aborted) this.finish("smart_turn");
    } catch (error) {
      if (!probe.signal.aborted) this.onDetectionError?.(error);
    } finally {
      if (this.probe === probe) this.probe = null;
    }
  }

  finish(endpoint) {
    if (!this.active) return;
    const complete = this.frames.slice(0, this.frames.length - Math.max(0, this.quiet - TAIL_FRAMES));
    const timing = { lastVoiced: this.lastVoiced, completed: performance.now(), endpoint };
    this.reset();
    this.onTurn(complete, timing);
  }
}

export function speechWav(frames, sampleRate) {
  const input = new Float32Array(frames.reduce((size, frame) => size + frame.length, 0));
  let offset = 0;
  for (const frame of frames) {
    input.set(frame, offset);
    offset += frame.length;
  }

  const outputRate = 16000;
  const ratio = sampleRate / outputRate;
  const samples = Math.floor(input.length / ratio);
  const bytes = new Uint8Array(44 + samples * 2);
  const header = new DataView(bytes.buffer);
  const label = (at, value) => bytes.set(new TextEncoder().encode(value), at);
  label(0, "RIFF");
  header.setUint32(4, bytes.length - 8, true);
  label(8, "WAVEfmt ");
  header.setUint32(16, 16, true);
  header.setUint16(20, 1, true);
  header.setUint16(22, 1, true);
  header.setUint32(24, outputRate, true);
  header.setUint32(28, outputRate * 2, true);
  header.setUint16(32, 2, true);
  header.setUint16(34, 16, true);
  label(36, "data");
  header.setUint32(40, samples * 2, true);

  for (let index = 0; index < samples; index++) {
    const from = Math.floor(index * ratio);
    const to = Math.max(from + 1, Math.floor((index + 1) * ratio));
    let sum = 0;
    for (let i = from; i < to; i++) sum += input[i];
    const average = Math.max(-1, Math.min(1, sum / (to - from)));
    header.setInt16(44 + index * 2, Math.round(average * 32767), true);
  }
  return new Blob([bytes], { type: "audio/wav" });
}
