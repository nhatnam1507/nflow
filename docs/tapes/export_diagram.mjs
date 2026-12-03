// Export a finished diagram page to a PNG or a looping GIF with headless Chrome.
// Usage: node export_diagram.mjs <page.html> <out.png|out.gif>
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const DOWNLOAD_WAIT_MS = 60000;
const SCALE = "scale='min(1000,iw)':-1:flags=lanczos";
const PALETTE = "split[a][b];[a]palettegen[p];[b][p]paletteuse";

let chrome = null;
let tmpDir = null;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function cleanup() {
  if (chrome) {
    try {
      process.kill(-chrome.pid, "SIGKILL");
    } catch {
      try {
        chrome.kill("SIGKILL");
      } catch {}
    }
    chrome = null;
  }
  if (tmpDir) {
    fs.rmSync(tmpDir, { recursive: true, force: true });
    tmpDir = null;
  }
}

function fail(reason) {
  process.stderr.write(`error: ${reason}\n`);
  cleanup();
  process.exit(1);
}

process.on("SIGINT", () => fail("interrupted"));
process.on("SIGTERM", () => fail("terminated"));

function onPath(name) {
  return spawnSync("which", [name], { stdio: "ignore" }).status === 0;
}

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

async function waitFor(check, timeoutMs, intervalMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const value = await check();
    if (value) return value;
    await sleep(intervalMs);
  }
  return null;
}

async function version(port) {
  try {
    const res = await fetch(`http://127.0.0.1:${port}/json/version`);
    return res.ok ? await res.json() : null;
  } catch {
    return null;
  }
}

// Returns send(method, params) that resolves with the reply result.
function connect(url) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    const pending = new Map();
    let nextId = 0;
    ws.onerror = () => reject(new Error("devtools connection failed"));
    ws.onclose = () => {
      for (const { reject: rej } of pending.values()) rej(new Error("devtools connection closed"));
      pending.clear();
    };
    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      const entry = pending.get(msg.id);
      if (!entry) return;
      pending.delete(msg.id);
      if (msg.error) entry.reject(new Error(`${entry.method}: ${msg.error.message}`));
      else entry.resolve(msg.result);
    };
    ws.onopen = () =>
      resolve((method, params = {}) =>
        new Promise((res, rej) => {
          const id = ++nextId;
          pending.set(id, { resolve: res, reject: rej, method });
          ws.send(JSON.stringify({ id, method, params }));
        }),
      );
  });
}

function downloaded(dir) {
  const names = fs.readdirSync(dir).filter((n) => !n.endsWith(".crdownload"));
  return names.length > 0 ? path.join(dir, names[0]) : null;
}

async function clickFormat(send, format) {
  const expression = `(() => { const b = document.querySelector('button[data-format="${format}"]'); if (!b) return false; b.click(); return true; })()`;
  return waitFor(async () => {
    const r = await send("Runtime.evaluate", { expression, returnByValue: true });
    return r.result.value === true;
  }, 15000, 250);
}

async function navigate(send, pageUrl) {
  await send("Page.navigate", { url: pageUrl });
  await sleep(1000);
}

function ffmpeg(args) {
  const r = spawnSync("ffmpeg", args, { encoding: "utf8" });
  if (r.status !== 0) fail(`ffmpeg failed: ${(r.stderr || "").trim().split("\n").pop()}`);
}

async function screenshotGif(send, pageUrl, outFile) {
  await navigate(send, pageUrl);
  const frames = path.join(tmpDir, "frames");
  fs.mkdirSync(frames);
  for (let i = 0; i < 40; i++) {
    const { data } = await send("Page.captureScreenshot", { format: "png" });
    fs.writeFileSync(path.join(frames, `f${String(i).padStart(3, "0")}.png`), Buffer.from(data, "base64"));
    await sleep(500);
  }
  ffmpeg([
    "-y", "-framerate", "2", "-i", path.join(frames, "f%03d.png"),
    "-vf", `${SCALE},${PALETTE}`, "-loop", "0", outFile,
  ]);
}

function deliver(from, to) {
  try {
    fs.renameSync(from, to);
  } catch {
    fs.copyFileSync(from, to);
    fs.rmSync(from, { force: true });
  }
}

async function main() {
  const args = process.argv.filter((_, i) => i >= 2);
  if (args.length !== 2) fail("usage: node export_diagram.mjs <page.html> <out.png|out.gif>");
  const page = path.resolve(args[0]);
  const out = path.resolve(args[1]);
  const ext = path.extname(out).toLowerCase();
  if (ext !== ".png" && ext !== ".gif") fail("output must end in .png or .gif");
  if (!fs.existsSync(page)) fail(`page not found: ${page}`);
  if (!fs.existsSync(CHROME)) fail(`Chrome not found: ${CHROME}`);
  if (ext === ".gif" && !onPath("ffmpeg")) fail("ffmpeg not found");

  tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "export-diagram-"));
  const profile = path.join(tmpDir, "profile");
  const downloads = path.join(tmpDir, "downloads");
  fs.mkdirSync(downloads);
  const result = path.join(tmpDir, `result${ext}`);

  const port = await freePort();
  chrome = spawn(
    CHROME,
    [
      "--headless=new",
      `--remote-debugging-port=${port}`,
      `--user-data-dir=${profile}`,
      "--force-prefers-color-scheme=light",
      "--no-first-run",
      "--no-default-browser-check",
      "about:blank",
    ],
    { stdio: "ignore", detached: true },
  );
  chrome.on("error", (err) => fail(`cannot start Chrome: ${err.message}`));

  const info = await waitFor(() => version(port), 10000, 250);
  if (!info) fail("Chrome DevTools endpoint did not start");

  const browser = await connect(info.webSocketDebuggerUrl);
  await browser("Browser.setDownloadBehavior", {
    behavior: "allowAndName",
    downloadPath: downloads,
    eventsEnabled: false,
  });

  const created = await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" });
  const target = await created.json();
  const send = await connect(target.webSocketDebuggerUrl);
  await send("Page.enable");
  await send("Emulation.setEmulatedMedia", {
    features: [{ name: "prefers-color-scheme", value: "light" }],
  });
  await send("Emulation.setDeviceMetricsOverride", {
    width: 1400, height: 900, deviceScaleFactor: 1, mobile: false,
  });

  const pageUrl = `file://${page}`;
  await navigate(send, pageUrl);

  if (ext === ".png") {
    if (!(await clickFormat(send, "png"))) fail('button[data-format="png"] not found');
    const file = await waitFor(() => downloaded(downloads), DOWNLOAD_WAIT_MS, 250);
    if (!file) fail("no PNG download arrived");
    fs.copyFileSync(file, result);
  } else {
    let webm = null;
    if (await clickFormat(send, "webm")) {
      webm = await waitFor(() => downloaded(downloads), DOWNLOAD_WAIT_MS, 250);
    }
    if (webm) {
      ffmpeg(["-y", "-i", webm, "-vf", `fps=10,${SCALE},${PALETTE}`, "-loop", "0", result]);
    } else {
      await screenshotGif(send, pageUrl, result);
    }
  }

  deliver(result, out);
  cleanup();
  process.exit(0);
}

main().catch((err) => fail(err.message));
