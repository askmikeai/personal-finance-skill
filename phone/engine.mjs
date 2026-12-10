// Starts Python inside the browser and loads the program into it.
//
// Pyodide is Python built to run in a browser. Its files sit next to this one, in pyodide/, copied there by
// phone/build.py from the exact version named in phone/pyodide.lock.json. Nothing is fetched from anywhere else,
// and loadPackage is never called: it could fall back to an outside site.
import { loadPyodide } from "./pyodide/pyodide.mjs";

const SAVE_WAIT = 8000;   // ms to wait for the phone's storage before going on without it

// Why starting failed: "download" when a file did not arrive, "browser" when this browser cannot run it.
function problem(reason) {
  const error = new Error(reason);
  error.reason = reason;
  return error;
}

function within(promise, ms) {
  return Promise.race([promise, new Promise((_, reject) => setTimeout(() => reject(new Error("timeout")), ms))]);
}

function sync(FS, fromPhone) {
  return new Promise((resolve, reject) => FS.syncfs(fromPhone, (err) => (err ? reject(err) : resolve())));
}

// Pyodide does not report a file of its own that fails to arrive, or a browser that cannot run it: it writes a
// warning to the console and then waits forever. So while it starts, its downloads go through here, where each
// file is read to the end (a connection that drops midway is noticed) and counted, and its warning is listened
// for. Both are put back as they were once it has started.
async function loadWatched(options, onBytes) {
  let stop;
  const stopped = new Promise((_, reject) => { stop = reject; });
  stopped.catch(() => {});
  const realFetch = self.fetch;
  const realWarn = console.warn;
  self.fetch = async (input, init) => {
    try {
      const response = await realFetch.call(self, input, init);
      if (!response.ok || !response.body) throw problem("download");
      const reader = response.body.getReader();
      const parts = [];
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        parts.push(value);
        onBytes(value.byteLength);
      }
      // The browser only compiles a file that says it is WebAssembly, whatever the host called it.
      const wasm = new URL(response.url || String(input), self.location.href).pathname.endsWith(".wasm");
      const type = wasm ? "application/wasm" : response.headers.get("Content-Type") || "application/octet-stream";
      return new Response(new Blob(parts), { headers: { "Content-Type": type } });
    } catch {
      stop(problem("download"));
      return new Promise(() => {});   // Pyodide would only swallow the failure. The line above has reported it.
    }
  };
  console.warn = (...words) => {
    if (String(words[0]).includes("wasm instantiation failed")) stop(problem("browser"));
    realWarn.apply(console, words);
  };
  try {
    return await Promise.race([loadPyodide(options), stopped]);
  } finally {
    self.fetch = realFetch;
    console.warn = realWarn;
  }
}

// rulesOn: what the page's check of its own rules found (worker.mjs). Unless it is true, the program sends nothing
// to a bank, whatever it is asked.
export async function startEngine({ base, say = () => {}, build = {}, pythonBytes = 0, rulesOn = false }) {
  let got = 0;
  let shown = -1;
  const pyodide = await loadWatched({ indexURL: new URL("pyodide/", base).href, stdout: () => {}, stderr: () => {} }, (bytes) => {
    got += bytes;
    if (!pythonBytes || shown === 100) return;
    if (got >= pythonBytes) {
      shown = 100;
      say("Starting Python…");   // everything has arrived; what is left is the browser getting it ready, which has no percentage
      return;
    }
    const percent = Math.min(99, Math.floor((got / pythonBytes) * 100));
    if (percent > shown) {
      shown = percent;
      say(`Loading Python… ${percent}%`);
    }
  });
  const FS = pyodide.FS;

  // /keep is saved on the phone between visits. /session is this page's memory only.
  FS.mkdirTree("/keep");
  FS.mkdirTree("/session");
  let canSave = false;
  try {
    FS.mount(FS.filesystems.IDBFS, {}, "/keep");
    await within(sync(FS, true), SAVE_WAIT);
    canSave = true;
  } catch {
    canSave = false;   // private browsing, or storage switched off: the page still works, it just forgets
  }

  say("Loading the program…");
  let program;
  try {
    const response = await fetch(new URL("finlib.zip", base));
    if (!response.ok) throw new Error("status");
    program = await response.arrayBuffer();
  } catch {
    throw problem("download");
  }
  pyodide.unpackArchive(program, "zip", { extractDir: "/app" });
  pyodide.globals.set("_build", JSON.stringify(build));
  pyodide.globals.set("_rules_on", rulesOn === true);
  const app = pyodide.runPython(`
import json, sys
sys.path.insert(0, "/app")
sys.dont_write_bytecode = True
from finlib import browser_http, phone
browser_http.install(_rules_on)
phone.Phone("/keep", "/session", build=json.loads(_build))
`);

  return {
    pyodide,
    canSave,
    version: pyodide.version,
    // One command in, one screen out. Text on both sides keeps the two languages apart.
    call(cmd, args) {
      return JSON.parse(app.handle_json(String(cmd), JSON.stringify(args || {})));
    },
    // Picked files go in under a number, never under a name the file brought with it.
    putFiles(files) {
      FS.mkdirTree("/session/incoming");
      return files.map((file, slot) => {
        FS.writeFile(`/session/incoming/${slot}`, new Uint8Array(file.data));
        return { slot, name: String(file.name || "") };
      });
    },
    async save() {
      if (!canSave) return false;
      try {
        await within(sync(FS, false), SAVE_WAIT);
        return true;
      } catch {
        return false;
      }
    },
  };
}
