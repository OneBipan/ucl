/**
 * UCL framing trial (AGPL-3.0 reelsaw code, run unmodified from its own source tree; this file is a thin driver
 * modelled on reelsaw's own src/eval/tools/sample-shot.ts). Copied to apps/server/src/eval/tools/ at run time.
 *   tsx src/eval/tools/ucl-frame.ts <media.mp4> <start> <end> <outdir> <beat-times-clip-relative,comma>
 * Writes outdir/decision.json (per-segment layout decisions), outdir/reelsaw.mp4 (vertical, framing only:
 * reelsaw's layoutFilter per segment, no captions), outdir/reelsaw_bNN.jpg (one still per beat of the render).
 * No database, no LLM, no network.
 */
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { execFileSync } from "node:child_process";
import pino from "pino";
import { loadConfig } from "../../config.js";
import { createMediaTools } from "../../media.js";
import { cpuCapacity, cpuGrant, sceneScanCpu } from "../../resources.js";
import { sampleFaces, segmentLayouts, liveFaces, holdFaceThroughStacks, localTrack, type LayoutDecision } from "../../pipeline/layout.js";
import { attachText } from "../../pipeline/content-region.js";
import { sampleClipText } from "../../pipeline/overlays.js";
import { loadFaceDetector } from "../../vision/faces.js";
import { loadTextDetector } from "../../vision/text.js";

const [media, a, b, outdir, beatArg] = process.argv.slice(2);
if (!media || !a || !b || !outdir) throw new Error("usage: ucl-frame <media> <start> <end> <outdir> [beats]");
const start = Number(a), end = Number(b), dur = end - start;
const beats = (beatArg ?? "").split(",").filter(Boolean).map(Number);
await fs.mkdir(outdir, { recursive: true });
const config = loadConfig({ DATABASE_URL: "postgres://eval", BETTER_AUTH_SECRET: "eval-secret-eval-secret-eval-secret", ...process.env });
const probe = JSON.parse(execFileSync(config.FFPROBE_PATH, ["-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", media]).toString());
const srcW: number = probe.streams[0].width, srcH: number = probe.streams[0].height, srcAspect = srcW / srcH;
const T: Record<string, number> = {};
let t0 = Date.now();
const det = await loadFaceDetector(config.FACE_MODEL_PATH);
let samples = await sampleFaces(det, { ffmpegPath: config.FFMPEG_PATH, threads: 2, source: media, startSec: start, durationSec: dur, sampleFps: 4, srcAspect });
await det.release();
T.faces_s = (Date.now() - t0) / 1000; t0 = Date.now();
const text = await loadTextDetector(config.TEXT_MODEL_PATH);
const frames = await sampleClipText({ detector: text, ffmpegPath: config.FFMPEG_PATH, threads: 2 }, media, start, dur, 2);
await text.release();
T.text_s = (Date.now() - t0) / 1000; t0 = Date.now();
const live = liveFaces(samples);
samples = attachText(live.samples, frames.map((f) => ({ t: f.t, all: f.all })));
const tools = createMediaTools(config, pino({ level: "warn" }));
const cuts = (await tools.detectScenes(media, {
  range: { start, duration: dur },
  threads: cpuGrant({ capacity: cpuCapacity(os.availableParallelism()), leased: 0, ...sceneScanCpu(config.SCENE_SCAN_THREADS) }),
})).filter((c) => c > 0 && c < dur);
T.scenes_s = (Date.now() - t0) / 1000; t0 = Date.now();
let segs = segmentLayouts(samples, { ...config, srcAspect }, cuts, dur);
segs = holdFaceThroughStacks(segs, cuts);
const r3 = (v: number) => Number(v.toFixed(3));
const slim = (d: LayoutDecision) => ({
  layout: d.layout, reason: d.reason, faceRatio: r3(d.faceRatio), faceSize: r3(d.faceSize), faceCount: d.faceCount,
  content: d.content, tile: d.tile, inset: d.inset, focus: d.focus, speakerSizes: d.speakerSizes, contentSignals: d.contentSignals,
  track: d.track.filter((_, i) => i % 4 === 0).map((p) => ({ t: r3(p.t), x: r3(p.x), y: r3(p.y) })),
});
// face boxes per sample: where reelsaw thinks the speaker is (largest live face), for checking GIF vs facecam
const faceBoxes = samples.filter((_, i) => i % 2 === 0).map((s) => ({ t: r3(s.t), box: s.box && { x1: r3(s.box.x1), y1: r3(s.box.y1), x2: r3(s.box.x2), y2: r3(s.box.y2) }, n: s.boxes.length }));
const out: Record<string, unknown> = {
  tool: "reelsaw v0.60.2 (4a7b438) segmentLayouts + holdFaceThroughStacks; layoutFilter render",
  media: path.basename(media), start, end, srcW, srcH, sceneCuts: cuts.map(r3),
  droppedStaticFaces: live.dropped, printedFaces: live.printed,
  segments: segs.map((sg) => ({ start: r3(sg.start), end: r3(sg.end), decision: slim(sg.decision) })),
  faceBoxes, timings: T,
};
await fs.writeFile(path.join(outdir, "decision.json"), JSON.stringify(out, null, 1));
console.log(`decision: ${segs.map((s) => `${s.start.toFixed(1)}-${s.end.toFixed(1)} ${s.decision.layout} ${s.decision.reason}`).join(" | ")}`);
// render: reelsaw's own layoutFilter per segment (import kept separate so a failing render import never loses the decision)
try {
  const { layoutFilter } = await import("../../pipeline/render.js");
  const parts: string[] = [];
  for (const [k, sg] of segs.entries()) {
    const d = sg.decision;
    const geo = { size: d.speakerSizes?.[0] ?? d.faceSize, size2: d.speakerSizes?.[1], ...(d.content ? { content: d.content } : {}), ...(d.tile ? { tile: d.tile } : {}), ...(d.layout === "fit" && d.inset ? { crop: d.inset } : {}) };
    const { chain } = layoutFilter(d.layout, srcW, srcH, localTrack(d.track, sg.start, sg.end), d.track2 ? localTrack(d.track2, sg.start, sg.end) : [], geo);
    const p = path.join(outdir, `part${k}.mp4`);
    execFileSync(config.FFMPEG_PATH, ["-hide_banner", "-loglevel", "error", "-y", "-ss", (start + sg.start).toFixed(3), "-t", (sg.end - sg.start).toFixed(3), "-i", media,
      "-filter_complex", `${chain},fps=30,format=yuv420p[v]`, "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-c:a", "aac", "-b:a", "128k", p]);
    parts.push(p);
  }
  await fs.writeFile(path.join(outdir, "parts.txt"), parts.map((p) => `file '${p}'`).join("\n"));
  execFileSync(config.FFMPEG_PATH, ["-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", path.join(outdir, "parts.txt"), "-c", "copy", path.join(outdir, "reelsaw.mp4")]);
  for (const p of parts) await fs.rm(p);
  await fs.rm(path.join(outdir, "parts.txt"));
  for (const [i, bt] of beats.entries())
    execFileSync(config.FFMPEG_PATH, ["-hide_banner", "-loglevel", "error", "-y", "-ss", Math.max(0, bt).toFixed(3), "-i", path.join(outdir, "reelsaw.mp4"), "-frames:v", "1", "-vf", "scale=540:960", "-q:v", "3", path.join(outdir, `reelsaw_b${String(i + 1).padStart(2, "0")}.jpg`)]);
  T.render_s = (Date.now() - t0) / 1000;
  out.render = "ok";
} catch (err) {
  out.render = `failed: ${String(err).slice(0, 400)}`;
  console.log(out.render);
}
out.timings = T;
await fs.writeFile(path.join(outdir, "decision.json"), JSON.stringify(out, null, 1));
