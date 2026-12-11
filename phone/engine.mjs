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

// Whether this browser is applying the page's rules to the worker this runs in.
// ownFile: the address of one of the page's own files, which the rules let the worker ask for.
//
// The rules let a worker ask its own site for files, and nothing else. So two requests are made here that the
// rules have to refuse and that never leave the phone: for a few words written into an address, and for a piece
// of this worker's own memory. They are fetched by different parts of a browser, and with no rules a browser
// answers both.
//   false  one of them went through: the rules are not being applied in this browser.
//   true   both were refused, and a request the rules allow went through: this worker can make requests, and
//          the two it should not make were stopped.
//   null   nothing went through at all, so the refusals prove nothing.
// Only true lets the program send anything to a bank (finlib/browser_http.py).
//
// A browser can also tell a page that its rules refused something (a "securitypolicyviolation" event). That would
// be better proof, and it is not used: Safari on an iPhone refuses these requests and tells a worker nothing
// (tried on iOS Safari 26.5), so waiting for it would switch bank sync off on every iPhone.
export async function rulesAreOn(ownFile) {
  const arrives = async (address, options) => {
    try {
      return (await fetch(address, options)).ok;
    } catch {
      return false;
    }
  };
  const ownMemory = URL.createObjectURL(new Blob(["rules-check"], { type: "text/plain" }));
  try {
    if (await arrives("data:text/plain,rules-check")) return false;
    if (await arrives(ownMemory)) return false;
  } finally {
    URL.revokeObjectURL(ownMemory);
  }
  // A file the browser has just fetched and kept, so this is rarely a second trip to the site.
  return (await arrives(ownFile, { cache: "force-cache" })) ? true : null;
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
// keep: false when the page could not make sure it is the only open tab (phone/app.js). Then the phone's storage is
// not opened at all: nothing is read from it and nothing is written to it on this visit, so this tab cannot undo
// what another one saved.
export async function startEngine({ base, say = () => {}, build = {}, pythonBytes = 0, rulesOn = false, keep = true }) {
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
  if (keep === true) {
    try {
      FS.mount(FS.filesystems.IDBFS, {}, "/keep");
      await within(sync(FS, true), SAVE_WAIT);
      canSave = true;
    } catch {
      canSave = false;   // private browsing, or storage switched off: the page still works, it just forgets
    }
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
