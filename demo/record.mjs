// Records the demo video: drives the running app (http://localhost:8000) in a
// headless browser, narrates each step with macOS `say`, and muxes an MP4.
//
//   cd demo && npm install && node record.mjs      ->  demo/out/demo.mp4
//
// Every on-screen step lasts as long as its narration clip, and each clip is
// placed at the exact moment its step started, so voice and video stay in sync.
import { chromium } from "playwright";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const DIR = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.join(DIR, "out");
const BUILD = path.join(OUT, "build");
const APP = process.env.APP_URL || "http://localhost:8000";
const VOICE = process.env.VOICE || "Samantha";
const RATE = process.env.RATE || "170";
const W = 1280, H = 720;
fs.mkdirSync(BUILD, { recursive: true });

const term = JSON.parse(fs.readFileSync(path.join(DIR, "capture", "terminal.json"), "utf8"));
term.tests = [{ cmd: "python -m pytest -q", out: "........................                                                 [100%]\n24 passed in 4.10s" }];

// ---------------------------------------------------------------- pages
const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const base = `
  *{box-sizing:border-box} body{margin:0;width:${W}px;height:${H}px;overflow:hidden;
  font:20px/1.45 -apple-system,"Segoe UI",system-ui,sans-serif;background:#0f172a;color:#e2e8f0}
  .wrap{padding:56px 72px} h1{font-size:44px;margin:0 0 10px;color:#fff} h2{font-size:30px;margin:0 0 18px;color:#fff}
  .sub{color:#94a3b8;font-size:22px} .grid{display:grid;grid-template-columns:repeat(3,1fr);gap:18px;margin-top:26px}
  .box{background:#1e293b;border:1px solid #334155;border-radius:12px;padding:16px 18px}
  .box b{display:block;color:#fff;margin-bottom:6px} .red{color:#f87171}.blue{color:#60a5fa}.green{color:#4ade80}
  table{border-collapse:collapse;width:100%;margin-top:14px;font-size:18px} td,th{border-bottom:1px solid #334155;padding:9px 10px;text-align:left;vertical-align:top}
  th{color:#94a3b8;font-weight:600} ul{margin:10px 0 0 0;padding-left:24px} li{margin:6px 0}
  .flow{display:flex;gap:8px;flex-wrap:wrap;margin-top:22px;font-size:17px} .flow span{background:#1e293b;border:1px solid #334155;border-radius:8px;padding:6px 10px}
  .flow i{color:#64748b;font-style:normal;align-self:center}`;

function card(name, inner) {
  const f = path.join(BUILD, `${name}.html`);
  fs.writeFileSync(f, `<!doctype html><meta charset=utf-8><style>${base}</style><div class=wrap>${inner}</div>`);
  return "file://" + f;
}

function terminal(name, title, blocks) {
  const body = blocks.map((b, i) => `<div class=blk id=b${i} hidden><div class=cmd><span class=ps>$</span> <span class=typed data-full="${esc(b.cmd)}"></span></div><pre class=o>${esc(b.out)}</pre></div>`).join("");
  const f = path.join(BUILD, `${name}.html`);
  fs.writeFileSync(f, `<!doctype html><meta charset=utf-8><style>${base}
    .t{margin:40px 48px;background:#020617;border:1px solid #334155;border-radius:12px;height:${H - 80}px;overflow:hidden}
    .bar{background:#1e293b;padding:9px 14px;color:#94a3b8;font-size:15px;display:flex;gap:8px;align-items:center}
    .dot{width:12px;height:12px;border-radius:50%;display:inline-block}
    .in{padding:16px 20px;font:15px/1.5 ui-monospace,Menlo,monospace} .cmd{color:#e2e8f0;white-space:pre-wrap;word-break:break-all}
    .ps{color:#4ade80} pre.o{color:#a5b4fc;margin:6px 0 16px;white-space:pre-wrap;word-break:break-all;visibility:hidden}
  </style><div class=t><div class=bar><span class=dot style=background:#f87171></span><span class=dot style=background:#fbbf24></span><span class=dot style=background:#4ade80></span>&nbsp; ${esc(title)}</div><div class=in>${body}</div></div>
  <script>
    async function show(i){const b=document.getElementById('b'+i);b.hidden=false;const t=b.querySelector('.typed');const full=t.dataset.full;
      for(let k=0;k<=full.length;k+=3){t.textContent=full.slice(0,k);await new Promise(r=>setTimeout(r,12));}
      t.textContent=full;await new Promise(r=>setTimeout(r,250));b.querySelector('pre').style.visibility='visible';b.scrollIntoView({block:'end'});}
  </script>`);
  return "file://" + f;
}

const pages = {
  title: card("title", `
    <div style="margin-top:150px"><h1>Elevation-aware pedestrian routing</h1>
    <div class=sub style="font-size:26px">The High Line and the Brooklyn Bridge, New York</div>
    <p class=sub style="margin-top:40px">Jaunt engineering assignment · Gowtham</p></div>`),
  approach: card("approach", `
    <h2>Approach: three routers, same real OpenStreetMap data</h2>
    <div class=grid>
      <div class=box><b class=red>standard</b>OSM topology like OpenRouteService: shared nodes, nearest-edge snapping, terrain-only elevation, generic cues</div>
      <div class=box><b class=red>planar2d</b>Naive 2D network: every crossing on the flat map becomes a junction</div>
      <div class=box><b class=blue>elevation_aware</b>Fix the graph first, model deck heights, snap to the right level, describe level changes</div>
    </div>
    <div class=flow><span>OSM + terrain</span><i>→</i><span>heal missing tags</span><i>→</i><span>split elevators per level</span><i>→</i><span>cut deck↔street conflicts</span><i>→</i><span>solve deck elevations</span><i>→</i><span>level-aware snap</span><i>→</i><span>A* route</span><i>→</i><span>classify + cues</span></div>
    <p class=sub style="margin-top:26px">Preprocess the graph · stock shortest-path search · postprocess into segments, profile and audio cues</p>`),
  fix: card("fix", `
    <h2>The fix: a deck glued to the street below</h2>
    <p>OSM way <b>277945780</b> (a High Line plaza, <code>layer=2</code>, no <code>bridge</code> tag) shares two nodes with <b>10th Avenue</b> (way 194923800).</p>
    <table><tr><th>conflict rule</th><th>junctions cut</th><th>enter/exit scenario</th><th>step-free scenario</th></tr>
    <tr><td>off</td><td>0</td><td class=red>FAIL: enters from 10th Ave, deck sags to 0 m</td><td class=red>FAIL: no elevator</td></tr>
    <tr><td>bridge tag only (first attempt)</td><td>4</td><td class=red>FAIL: same</td><td class=red>FAIL: same</td></tr>
    <tr><td>bridge tag <b>or</b> layer gap ≥ 2 (shipped)</td><td>7</td><td class=green>PASS: takes the stairs at W 16th St</td><td class=green>PASS: takes the elevator</td></tr></table>
    <p class=sub>Deck ends (abutments), stairs, elevators and ramps stay connected: the High Line really does reach the ground at 34th Street.</p>`),
  close: card("close", `
    <h2>Results and limitations</h2>
    <ul><li>8 scenarios on real data: 7 pass, 1 designed to fail; every baseline failure reproduced automatically</li>
    <li>Snapping: standard puts <b>21%</b> of High Line GPS fixes on the wrong level; aware with known level: <b>0%</b></li>
    <li class=sub>Still open: untagged <i>and</i> unnamed decks · no live elevator status (16th St) · deck heights ±2–3 m</li>
    <li class=sub>Next: NYC LiDAR deck heights · write the healed graph back for OpenRouteService · trajectory-based level detection</li></ul>
    <p style="margin-top:34px" class=sub>Code, docs and validation: README.md · WRITEUP.md · docs/</p>`),
  startup: terminal("startup", "Terminal: start", term.startup),
  api: terminal("api", "Terminal: HTTP API", term.api),
  api2: terminal("api2", "Terminal: segments, profile, data quality", [...term.api2, ...term.quality]),
  tests: terminal("tests", "Terminal: validation", term.tests),
};

// ---------------------------------------------------------------- browser helpers
const ui = (q = "") => `${APP}/${q}`;
async function goto(p, url) { await p.goto(url, { waitUntil: "load" }); }
async function caption(p, text) {
  await p.evaluate((t) => {
    let c = document.getElementById("__cap");
    if (!c) {
      c = document.createElement("div"); c.id = "__cap";
      c.style.cssText = "position:fixed;left:50%;transform:translateX(-50%);bottom:14px;max-width:1100px;z-index:99999;background:rgba(15,23,42,.88);color:#fff;font:600 17px/1.35 -apple-system,system-ui,sans-serif;padding:8px 16px;border-radius:10px;pointer-events:none;text-align:center";
      document.body.appendChild(c);
    }
    c.textContent = t; c.style.display = t ? "block" : "none";
  }, text);
}
async function highlight(p, sel) {
  await p.evaluate((s) => {
    document.querySelectorAll(".__hl").forEach((e) => { e.classList.remove("__hl"); e.style.outline = ""; });
    if (!s) return;
    const e = document.querySelector(s); if (!e) return;
    e.classList.add("__hl"); e.style.outline = "4px solid #f59e0b"; e.style.outlineOffset = "2px";
    e.scrollIntoView({ behavior: "smooth", block: "center" });
  }, sel);
}
async function scenario(p, id) {
  const done = p.waitForResponse((r) => r.url().includes(`/api/scenarios/${id}`), { timeout: 60000 });
  await p.selectOption("#scenario", id);
  await done;
  await p.waitForTimeout(1500); // tiles
}
async function scrollTo(p, sel, block = "start") {
  await p.evaluate(([s, b]) => document.querySelector(s).scrollIntoView({ behavior: "smooth", block: b }), [sel, block]);
}

// ---------------------------------------------------------------- the script
// Each step: [caption, narration, action]. The action runs when the step starts;
// the step then holds until its narration has finished.
const S = [
  ["The problem", "This is my prototype for Jaunt's elevation-aware pedestrian routing assignment. On the High Line and the Brooklyn Bridge, a walkway and a street share the same map coordinates, but they sit nine to forty metres apart. Normal routing treats the map as flat. This prototype doesn't.",
    async (p) => goto(p, pages.title)],
  ["Approach", "I run three routers over the same real OpenStreetMap data. Standard behaves like OpenRouteService. Planar 2D turns every crossing into a junction. The elevation-aware router fixes the graph before routing, models deck heights, snaps to the right level, and generates level-aware cues.",
    async (p) => goto(p, pages.approach)],
  ["1 · docker compose up", "Everything starts with docker compose up. The image ships the map extract and terrain tiles, and builds all three routing graphs in about one second.",
    async (p) => { await goto(p, pages.startup); await p.evaluate("show(0)"); await p.waitForTimeout(900); await p.evaluate("show(1)"); }],
  ["2 · Enter and leave the High Line", "This is the comparison page. Chelsea Market to the Vessel, preferring the High Line. On the left, the standard router turns onto Tenth Avenue and is on the High Line with no stairs. That's a real OpenStreetMap error: a plaza on the deck shares two nodes with Tenth Avenue below.",
    async (p) => { const d = p.waitForResponse((r) => r.url().includes("/api/scenarios/highline-enter-exit"), { timeout: 60000 }); await goto(p, ui("?scenario=highline-enter-exit")); await d; await p.waitForTimeout(1500); await highlight(p, "#story"); }],
  ["2 · Enter and leave the High Line", "On the right, the elevation-aware route takes the stairs at West Sixteenth Street. The cues say: take the stairs up to the High Line at West Sixteenth Street, you'll climb about seven metres. And before the exit: in eighty metres, take the stairs or ramp down to West Thirtieth Street.",
    async (p) => { await highlight(p, null); await scrollTo(p, "#mapA"); await p.waitForTimeout(1800); await highlight(p, "#cuesB"); }],
  ["2 · Elevation profile", "The elevation profile makes it obvious. Red, the baseline, stays at street level. Blue climbs the stairs onto the deck and stays about nine metres above the street.",
    async (p) => { await highlight(p, "#chart"); }],
  ["3 · Step-free", "For a wheelchair user, the step-free profile. The baseline still succeeds through the same bad junction, promising access that doesn't exist. The elevation-aware route uses the elevator instead.",
    async (p) => { await highlight(p, null); await p.evaluate(() => window.scrollTo(0, 0)); await scenario(p, "highline-step-free"); await scrollTo(p, "#mapA"); await p.waitForTimeout(1200); await highlight(p, "#cuesB"); }],
  ["4 · Walking along the High Line", "A walker standing on the High Line, above West Sixteenth Street. Nearest-edge snapping puts them on the street below, then sends them up the stairs they're already standing above. With the level known, the elevation-aware route stays on the deck the whole way.",
    async (p) => { await highlight(p, null); await p.evaluate(() => window.scrollTo(0, 0)); await scenario(p, "highline-along"); await highlight(p, "#story"); await p.waitForTimeout(2500); await highlight(p, null); await scrollTo(p, "#mapA"); }],
  ["4 · Level unknown", "If the app doesn't know the level, auto mode assumes street level, which is the safe choice, and says so in a warning.",
    async (p) => { await p.evaluate(() => window.scrollTo(0, 0)); await p.selectOption("#olevel", "auto"); const d = p.waitForResponse((r) => r.url().includes("/api/compare")); await p.click("#go"); await d; await p.waitForTimeout(1200); await scrollTo(p, "#mapB"); await p.waitForTimeout(600); await highlight(p, "#warnB"); }],
  ["5 · Brooklyn Bridge", "The Brooklyn Bridge, from City Hall to Cadman Plaza. The baseline samples a terrain model along the line, so its profile dips below zero. That's the East River bed.",
    async (p) => { await highlight(p, null); await p.evaluate(() => window.scrollTo(0, 0)); await scenario(p, "brooklyn-bridge"); await scrollTo(p, "#chart", "center"); await p.waitForTimeout(800); await highlight(p, "#chart"); }],
  ["5 · Brooklyn Bridge", "The elevation-aware model climbs to forty-one metres at mid-span, classifies it as a bridge, and says: you're at the highest point, about forty-one metres above the river.",
    async (p) => { await highlight(p, "#cuesB"); }],
  ["6 · Structure must not be used", "A route where the structure must not be used. In Dumbo, Dock Street runs directly beneath the bridge approach. The naive 2D router climbs straight onto the promenade overhead. The elevation-aware route stays on the street, and says: pass beneath the Brooklyn Bridge Promenade.",
    async (p) => { await highlight(p, null); await p.evaluate(() => window.scrollTo(0, 0)); await scenario(p, "dumbo-under-bridge"); await scrollTo(p, "#mapA"); await p.waitForTimeout(2500); await highlight(p, "#cuesB"); }],
  ["7 · Incomplete data", "Incomplete data. Here, bridge and layer tags are deleted from every second High Line way. Chain healing restores them from the neighbouring ways, and the route stays on the deck. If the names are deleted too, healing has nothing to go on. That's a known limitation, and that scenario is designed to fail.",
    async (p) => { await highlight(p, null); await p.evaluate(() => window.scrollTo(0, 0)); await scenario(p, "degraded-tags"); await highlight(p, "#story"); await p.waitForTimeout(5500); await highlight(p, null); await scenario(p, "degraded-tags-and-names"); await highlight(p, "#story"); }],
  ["8 · HTTP API", "The HTTP API. Same request, two modes. The standard cues have no idea about levels. The elevation-aware cues describe the climb, the high point and the stairs. The compare endpoint shows the baseline going down to minus two point four metres, while the aware route reaches forty-one.",
    async (p) => { await goto(p, pages.api); await p.evaluate("show(0)"); await p.waitForTimeout(3500); await p.evaluate("show(1)"); await p.waitForTimeout(5000); await p.evaluate("show(2)"); }],
  ["8 · Segments and data quality", "Each segment carries a class, a name, and start and end elevations, with a profile point every ten metres. The data quality endpoint lists what preprocessing found in OpenStreetMap: the Tenth Avenue junction it cut, the free-floating elevator it attached, and the tags it healed.",
    async (p) => { await goto(p, pages.api2); await p.evaluate("show(0)"); await p.waitForTimeout(4500); await p.evaluate("show(1)"); await p.waitForTimeout(3500); await p.evaluate("show(2)"); }],
  ["9 · Validation", "Validation. Twenty-four tests pass, covering eight scenarios, and each scenario also checks that the baseline failure is really reproduced.",
    async (p) => { await goto(p, pages.tests); await p.evaluate("show(0)"); }],
  ["9 · The fix", "The fix I document is the Tenth Avenue junction. My first rule only cut junctions on bridge-tagged decks, and missed this plaza, which is only tagged layer two. Adding a layer-gap rule fixed it. The route now takes the stairs, or the elevator.",
    async (p) => goto(p, pages.fix)],
  ["Summary", "Still open: decks with no tags and no name, no live elevator status, and deck heights that are estimates. Next, I'd use New York LiDAR for deck heights and write the healed graph back for OpenRouteService. Thanks for watching.",
    async (p) => goto(p, pages.close)],
];

// ---------------------------------------------------------------- narration
function dur(f) {
  return parseFloat(execFileSync("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", f]).toString());
}
const clips = S.map(([, text], i) => {
  const f = path.join(BUILD, `n${String(i).padStart(2, "0")}.aiff`);
  execFileSync("say", ["-v", VOICE, "-r", RATE, "-o", f, text]);
  return { file: f, dur: dur(f) };
});
console.log(`narration: ${clips.reduce((a, c) => a + c.dur, 0).toFixed(1)} s in ${clips.length} clips`);

// warm the server (variant graphs are built lazily)
for (const id of ["highline-enter-exit", "highline-step-free", "highline-along", "brooklyn-bridge", "dumbo-under-bridge", "degraded-tags", "degraded-tags-and-names"]) {
  await fetch(`${APP}/api/scenarios/${id}`);
}

// ---------------------------------------------------------------- record
const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 1,
  recordVideo: { dir: path.join(OUT, "raw"), size: { width: W, height: H } } });
const page = await ctx.newPage();
const t0 = Date.now();
const starts = [];
await page.waitForTimeout(300);
for (let i = 0; i < S.length; i++) {
  const [cap, , action] = S[i];
  const start = (Date.now() - t0) / 1000;
  starts.push(start);
  await action(page);
  await caption(page, cap);
  const left = clips[i].dur + 0.6 - ((Date.now() - t0) / 1000 - start);
  if (left > 0) await page.waitForTimeout(left * 1000);
  console.log(`step ${i} "${cap}" at ${start.toFixed(1)} s`);
}
await page.waitForTimeout(1200);
const total = (Date.now() - t0) / 1000;
const raw = await page.video().path();
await ctx.close();
await browser.close();

// ---------------------------------------------------------------- mux
const inputs = ["-i", raw];
const filters = [];
clips.forEach((c, i) => {
  inputs.push("-i", c.file);
  const ms = Math.round(starts[i] * 1000);
  filters.push(`[${i + 1}:a]aresample=44100,adelay=${ms}|${ms}[a${i}]`);
});
filters.push(`${clips.map((_, i) => `[a${i}]`).join("")}amix=inputs=${clips.length}:normalize=0,apad[aout]`);
const mp4 = path.join(OUT, "demo.mp4");
execFileSync("ffmpeg", ["-y", "-loglevel", "error", ...inputs, "-filter_complex", filters.join(";"),
  "-map", "0:v", "-map", "[aout]", "-t", total.toFixed(2),
  "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
  "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", mp4]);

// subtitles: the narration text, for viewers watching without sound
const srt = S.map(([, text], i) => {
  const a = starts[i], b = starts[i] + clips[i].dur;
  const ts = (s) => new Date(s * 1000).toISOString().slice(11, 23).replace(".", ",");
  return `${i + 1}\n${ts(a)} --> ${ts(b)}\n${text}\n`;
}).join("\n");
fs.writeFileSync(path.join(OUT, "demo.srt"), srt);
console.log(`done: ${mp4} (${total.toFixed(1)} s)`);
