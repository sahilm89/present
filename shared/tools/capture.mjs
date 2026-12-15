// Drive a deck in real time through the Chrome DevTools Protocol and photograph it. The way to check a slide without
// opening a browser: run a plan, then look at the PNGs.
//
//   node shared/tools/capture.mjs <url> <plan.json> <outdir>
//   VIEWPORT=1920x1080   page size, exactly (also check 1280x720)
//   CDP_PORT=9333        debugging port; give parallel runs different ports
//
// A plan is a list of steps, run in order:
//   {"wait": 1500}                      pause, in ms
//   {"eval": "Reveal.next(); 1", "print": true}   run JS in the page; print returns the value
//   {"shot": "name.png"}                save a screenshot into <outdir> (name.jpg: JPEG, quality 82, for exports;
//                                       "scale": 0.35 shrinks it, e.g. for a filmstrip)
// Within one step the eval runs before the shot, so to photograph the result of a click put the shot in its own step
// after a wait. Each eval runs in the page's global scope, so `const x = ...` in two steps collides: wrap in
// `(() => { ... })()`.
//
// Chrome is started with every host but 127.0.0.1 mapped to NOTFOUND, so a deck that reaches for a CDN fails here
// rather than at the venue. The run prints "no console errors or exceptions", or every problem it saw.
//
// Serve the deck first: python3 shared/serve.py

import { spawn } from "node:child_process";
import { mkdirSync, rmSync, writeFileSync, readFileSync } from "node:fs";

const [url, planPath, outdir] = process.argv.slice(2);
const plan = JSON.parse(readFileSync(planPath, "utf8"));
const port = Number(process.env.CDP_PORT || 9333);
const profile = `${outdir}/cdp-profile`;
rmSync(profile, { recursive: true, force: true });
mkdirSync(outdir, { recursive: true });
const chrome = spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", [
  "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
  `--user-data-dir=${profile}`, "--window-size=1920,1080", "--force-device-scale-factor=1",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
  `--remote-debugging-port=${port}`, url,
], { stdio: "ignore" });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let target;
// Chrome can take a while to come up on a loaded machine (a long render or a parallel job), so wait up to a
// minute and say so plainly rather than failing with "cannot read webSocketDebuggerUrl".
for (let i = 0; i < 300 && !target; i += 1) {
  await sleep(200);
  try {
    const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    target = list.find((t) => t.type === "page");
  } catch {}
}
if (!target) {
  console.log(`PROBLEMS:\nChrome did not open a page on port ${port} within 60s. ` +
              `Another capture may be using the port, or the machine is too loaded to start it.`);
  chrome.kill();
  process.exit(1);
}
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const pending = new Map();
const problems = [];
ws.addEventListener("message", (event) => {
  const msg = JSON.parse(event.data);
  if (msg.id && pending.has(msg.id)) {
    pending.get(msg.id)(msg);
    pending.delete(msg.id);
  } else if (msg.method === "Runtime.exceptionThrown") {
    problems.push(msg.params.exceptionDetails.exception?.description ?? msg.params.exceptionDetails.text);
  } else if (msg.method === "Runtime.consoleAPICalled" && ["error", "warning"].includes(msg.params.type)) {
    problems.push(msg.params.args.map((a) => a.value ?? a.description).join(" "));
  } else if (msg.method === "Log.entryAdded" && msg.params.entry.level === "error") {
    problems.push(`${msg.params.entry.text} ${msg.params.entry.url ?? ""}`);
  }
});
const send = (method, params = {}) =>
  new Promise((resolve) => {
    id += 1;
    pending.set(id, resolve);
    ws.send(JSON.stringify({ id, method, params }));
  });
if (process.env.VIEWPORT) {
  const [w, h] = process.env.VIEWPORT.split("x").map(Number);
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: false });
  await send("Page.reload");
  await sleep(500);
}
await send("Runtime.enable");
await send("Log.enable");
for (const step of plan) {
  if (step.wait) await sleep(step.wait);
  if (step.eval) {
    const r = await send("Runtime.evaluate", { expression: step.eval, awaitPromise: true, returnByValue: true });
    if (step.print) console.log(step.eval.slice(0, 60), "->", JSON.stringify(r.result?.result?.value));
  }
  if (step.shot) {
    const jpeg = /\.jpe?g$/i.test(step.shot);
    const options = jpeg ? { format: "jpeg", quality: 82 } : { format: "png" };
    if (step.scale) {   // a smaller picture of the whole page, e.g. a filmstrip frame
      const [w, h] = (process.env.VIEWPORT || "1920x1080").split("x").map(Number);
      options.clip = { x: 0, y: 0, width: w, height: h, scale: step.scale };
    }
    const r = await send("Page.captureScreenshot", options);
    writeFileSync(`${outdir}/${step.shot}`, Buffer.from(r.result.data, "base64"));
  }
}
console.log(problems.length ? `PROBLEMS:\n${problems.join("\n")}` : "no console errors or exceptions");
ws.close();
chrome.kill();
