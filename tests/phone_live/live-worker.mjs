// The worker side of the live check. It starts Python exactly as the phone page does (../engine.mjs), then asks the
// program to connect to SimpleFIN's demo bank and read it, and to try two things that must be refused.
import { startEngine } from "../engine.mjs";

const PROGRAM = `
import json
from urllib.parse import urlsplit
from finlib import simplefin


def live(token, rules_on):
    steps = []

    def step(name, ok, detail=""):
        steps.append({"name": name, "ok": bool(ok), "detail": detail})

    step("This page's rules are on", rules_on)
    access = None
    try:
        access = simplefin.claim(token)
        step("Trade the setup token for a key", True)
    except simplefin.SimpleFinError as e:
        step("Trade the setup token for a key", False, str(e))
    if access:
        try:
            found = len(simplefin.fetch(access).get("accounts") or [])
            step("Read the accounts", found > 0, f"{found} accounts")
        except simplefin.SimpleFinError as e:
            step("Read the accounts", False, str(e))
        # A refusal has to arrive as SimpleFIN's own answer, in words, not as a blank failure.
        password = urlsplit(access).password or ""
        wrong = access.replace(":" + password + "@", ":not-the-password@", 1)
        try:
            simplefin.fetch(wrong, balances_only=True)
            step("A wrong key is refused", False, "it was accepted")
        except simplefin.SimpleFinError as e:
            step("A wrong key is refused", "refused" in str(e), str(e))
        try:
            simplefin.claim(token)
            step("A used token is refused", False, "it was accepted")
        except simplefin.SimpleFinError as e:
            step("A used token is refused", "already used" in str(e), str(e))
    return json.dumps(steps)
`;

// The same check the phone page makes (phone/worker.mjs): a request the rules forbid is refused, and one they allow works.
async function rulesAreOn() {
  const arrives = async (address, options) => {
    try {
      return (await fetch(address, options)).ok;
    } catch {
      return false;
    }
  };
  if (await arrives("data:text/plain,rules-check")) return false;
  return (await arrives(new URL("../config.mjs", import.meta.url), { cache: "force-cache" })) ? true : null;
}

try {
  const rulesOn = await rulesAreOn();
  const engine = await startEngine({ base: new URL("../", import.meta.url), rulesOn });
  engine.pyodide.runPython(PROGRAM);
  const live = engine.pyodide.globals.get("live");
  self.onmessage = (event) => {
    let steps;
    try {
      steps = JSON.parse(live(String(event.data.token), rulesOn === true));
    } catch {
      steps = [{ name: "Run the check", ok: false, detail: "the program stopped" }];
    }
    postMessage({ event: "done", steps });
  };
  postMessage({ event: "ready" });
} catch {
  postMessage({ event: "failed" });
}
