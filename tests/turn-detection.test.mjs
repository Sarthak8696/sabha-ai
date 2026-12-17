import assert from "node:assert/strict";
import test from "node:test";
import { setImmediate } from "node:timers/promises";
import { ReplyPlayback } from "../sabha/web_assets/reply-playback.mjs";
import { SILENCE_MS, SpeechTurns, speechWav } from "../sabha/web_assets/turn-detection.mjs";

const quiet = new Float32Array(640);
const voice = new Float32Array(640).fill(0.04);
const quietFrames = SILENCE_MS / 40;
const feed = (detector, frame, count) => {
  for (let index = 0; index < count; index++) detector.push(frame);
};

test("short pauses stay inside a turn and silence automatically sends successive turns", async () => {
  const clips = [];
  let starts = 0;
  const detector = new SpeechTurns({
    onStart: () => starts++, onTurn: frames => clips.push(frames),
  });
  feed(detector, quiet, 25);
  feed(detector, voice, 1);
  feed(detector, quiet, 25);
  assert.equal(starts, 0);

  feed(detector, voice, 8);
  feed(detector, quiet, 75);
  assert.equal(clips.length, 0);
  feed(detector, voice, 8);
  feed(detector, quiet, quietFrames - 1);
  assert.equal(clips.length, 0);
  feed(detector, quiet, 1);
  assert.equal(clips.length, 1);
  assert.ok(clips[0].includes(quiet));
  assert.equal(clips[0].filter(frame => frame === voice).length, 16);

  feed(detector, voice, 6);
  feed(detector, quiet, quietFrames);
  assert.equal(starts, 2);
  assert.equal(clips.length, 2);
  const wav = speechWav(clips[1], 16000);
  const bytes = await wav.arrayBuffer();
  assert.equal(wav.type, "audio/wav");
  assert.equal(new TextDecoder().decode(bytes.slice(0, 4)), "RIFF");
  assert.equal(new DataView(bytes).getUint32(24, true), 16000);
});

test("long speech stays in one turn until a genuine pause", () => {
  const clips = [];
  const detector = new SpeechTurns({
    onStart() {}, onTurn: frames => clips.push(frames),
  });
  feed(detector, voice, 1510);
  assert.equal(clips.length, 0);
  feed(detector, quiet, quietFrames);
  assert.equal(clips.length, 1);
  assert.equal(clips[0].length, 1514);
  feed(detector, quiet, quietFrames);
  assert.equal(clips.length, 1);
});

test("a complete thought ends automatically while an unfinished thought keeps listening", async () => {
  const clips = [];
  const timings = [];
  const results = [false, true];
  const detector = new SpeechTurns({
    onStart() {},
    onTurn: (frames, timing) => { clips.push(frames); timings.push(timing); },
    isComplete: async () => results.shift(),
  });
  feed(detector, voice, 20);
  feed(detector, quiet, 20);
  await Promise.resolve();
  assert.equal(clips.length, 0);
  feed(detector, quiet, 55);
  feed(detector, voice, 20);
  feed(detector, quiet, 20);
  await Promise.resolve();
  assert.equal(clips.length, 1);
  assert.equal(timings[0].endpoint, "smart_turn");
  assert.ok(timings[0].completed >= timings[0].lastVoiced);
  assert.equal(clips[0].filter(frame => frame === voice).length, 40);
});

test("a delayed completion cannot cut off resumed speech and the candidate is bounded", async () => {
  const clips = [];
  let resolve;
  const detector = new SpeechTurns({
    onStart() {},
    onTurn: frames => clips.push(frames),
    isComplete: (frames, signal) => {
      assert.equal(frames.length, 200);
      assert.ok(frames.slice(-4).every(frame => frame === quiet));
      assert.equal(signal.aborted, false);
      return new Promise(done => { resolve = done; });
    },
  });
  feed(detector, voice, 300);
  feed(detector, quiet, 20);
  feed(detector, voice, 4);
  resolve(true);
  await Promise.resolve();
  assert.equal(clips.length, 0);
  feed(detector, quiet, quietFrames);
  assert.equal(clips.length, 1);
  assert.equal(clips[0].filter(frame => frame === voice).length, 304);
});

test("spoken sentences play in order and an interruption discards queued audio", async () => {
  const played = [];
  let active;
  let output;
  let cancelled = false;
  const playback = new ReplyPlayback(() => {});
  playback.context = {
    state: "running",
    destination: {},
    async decodeAudioData(bytes) { return new Uint8Array(bytes)[0]; },
    createBufferSource() {
      return Object.assign(new EventTarget(), {
        connect() {},
        disconnect() {},
        start() { played.push(this.buffer); active = this; },
        stop() { this.dispatchEvent(new Event("ended")); },
      });
    },
  };
  const stream = new ReadableStream({
    start(controller) { output = controller; },
    cancel() { cancelled = true; },
  });
  const playing = playback.playClips(stream);
  output.enqueue(Uint8Array.of(1));
  await setImmediate();
  assert.deepEqual(played, [1]);

  output.enqueue(Uint8Array.of(2));
  await setImmediate();
  assert.deepEqual(played, [1]);
  active.dispatchEvent(new Event("ended"));
  await setImmediate();
  assert.deepEqual(played, [1, 2]);

  output.enqueue(Uint8Array.of(3));
  playback.stop();
  assert.equal(await playing, false);
  assert.equal(cancelled, true);
  assert.deepEqual(played, [1, 2]);
});

test("speech onset can stop an assistant reply after two voiced frames", () => {
  let detections = 0;
  let playing = true;
  const detector = new SpeechTurns({
    onsetFrames: () => playing ? 2 : 4,
    onStart() { detections++; playing = false; },
    onTurn() {},
  });
  feed(detector, voice, 1);
  assert.equal(detections, 0);
  feed(detector, voice, 1);
  assert.equal(detections, 1);
  detector.reset();
  feed(detector, voice, 3);
  assert.equal(detections, 1);
  feed(detector, voice, 1);
  assert.equal(detections, 2);
});
