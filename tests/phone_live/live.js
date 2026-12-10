// The screen side of the live check (tests/phone_live.test.cjs, and by hand in a phone simulator).
// It gets a setup token for SimpleFIN's made-up demo bank from the test server, hands it to the worker, and shows
// what happened. The worker is started the same way the phone page starts its own.
const verdict = document.getElementById("verdict");
const list = document.getElementById("steps");

function show(steps) {
  list.replaceChildren(...steps.map((step) => {
    const li = document.createElement("li");
    li.textContent = `${step.ok ? "PASS" : "FAIL"}: ${step.name}${step.detail ? ` (${step.detail})` : ""}`;
    return li;
  }));
}

function finish(steps) {
  show(steps);
  const pass = steps.length > 0 && steps.every((step) => step.ok);
  verdict.textContent = pass ? "PASS: every step worked in this browser." : "FAIL: see the steps below.";
  document.body.dataset.result = JSON.stringify(steps);
  document.body.dataset.done = pass ? "pass" : "fail";
}

async function token() {
  const response = await fetch(new URL("/__test__/demo-token", location.href));
  const answer = await response.json();
  if (!answer.token) throw new Error(answer.error || "no token");
  return answer.token;
}

const address = new URL("live-worker.mjs", import.meta.url).href;
const blob = URL.createObjectURL(new Blob([`await import(${JSON.stringify(address)});\n`], { type: "text/javascript" }));
const worker = new Worker(blob, { type: "module" });
worker.onerror = (event) => {
  event.preventDefault();
  finish([{ name: "Start the worker", ok: false, detail: "it did not start" }]);
};
worker.onmessage = async (event) => {
  if (event.data.event === "ready") {
    list.replaceChildren(Object.assign(document.createElement("li"), { textContent: "Asking SimpleFIN's demo bank…" }));
    try {
      worker.postMessage({ token: await token() });
    } catch {
      finish([{ name: "Get a demo token from SimpleFIN's developer page", ok: false, detail: "the test server could not get one" }]);
    }
  } else if (event.data.event === "done") {
    finish(event.data.steps);
  } else if (event.data.event === "failed") {
    finish([{ name: "Start Python", ok: false, detail: "it did not start" }]);
  }
};
