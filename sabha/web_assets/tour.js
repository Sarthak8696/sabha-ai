import {
  EXAMPLE_REQUEST, STORAGE_KEY, advance, currentStep, dismiss, forCall, onPage, onSignals, position, signalsFor, startOn,
} from "./tour-flow.mjs";

const SEEN = "sabhaTourSeen";
const VENDOR = "/assets/vendor/driver/";
const WAIT_MS = 5000;
const FALLBACK_AFTER_MS = 600;
let driverReady;

function addStyles() {
  for (const href of [`${VENDOR}driver.css`, "/assets/tour.css"]) {
    if (document.querySelector(`link[href="${href}"]`)) continue;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = href;
    document.head.append(link);
  }
}

function loadDriver() {
  driverReady ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = `${VENDOR}driver.js.iife.js`;
    script.onload = () => resolve(window.driver.js.driver);
    script.onerror = () => { driverReady = undefined; reject(new Error("The tour couldn’t load.")); };
    document.head.append(script);
  });
  return driverReady;
}

const read = () => {
  try { return JSON.parse(sessionStorage.getItem(STORAGE_KEY)); } catch { return null; }
};

const visible = element => element.getClientRects().length > 0;

/** The last visible match for a selector, waiting for the page to render it. */
async function waitForTarget(selector, stale, wait = WAIT_MS) {
  if (!selector) return null;
  const until = performance.now() + wait;
  while (performance.now() < until && !stale()) {
    const match = [...document.querySelectorAll(selector)].filter(visible).at(-1);
    if (match) return match;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  return null;
}

function describe(step, popover) {
  const body = document.createElement("p");
  body.textContent = step.body;
  popover.description.replaceChildren(body);
  if (step.hint) {
    const hint = document.createElement("p");
    hint.className = "tour-hint";
    hint.textContent = step.hint;
    popover.description.append(hint);
  }
  if (step.example) {
    const fill = document.createElement("button");
    fill.type = "button";
    fill.className = "tour-example";
    fill.textContent = "Type it for me";
    fill.addEventListener("click", () => {
      const field = document.getElementById("message");
      if (!field || field.disabled) return;
      field.value = EXAMPLE_REQUEST;
      field.dispatchEvent(new Event("input", { bubbles: true }));
      field.focus();
    });
    const quote = document.createElement("q");
    quote.textContent = EXAMPLE_REQUEST;
    popover.description.append(quote, fill);
  }
}

/**
 * Shows the guided tour on one page. The tour continues across pages through sessionStorage, and a step that
 * waits for the visitor to act finishes by itself when `sync` reports that they have.
 */
export function initTour(page, { mount, auto = false, live = false }) {
  addStyles();
  let state = onPage(read(), page);
  let token = 0;
  let driver;
  let context = { live };

  const button = document.createElement("button");
  button.type = "button";
  button.className = "button quiet secondary tour-button";
  button.textContent = "Tour";
  button.setAttribute("aria-label", "Start the guided tour");
  mount.prepend(button);

  function save(next) {
    state = next;
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    if (next.status !== "active") localStorage.setItem(SEEN, "1");
  }

  function change(next) {
    if (next === state) return;
    save(next);
    void show();
  }

  async function show() {
    const mine = ++token;
    driver?.destroy();
    driver = undefined;
    const step = forCall(currentStep(state, page), context.live);
    if (!step) return;
    const Driver = await loadDriver().catch(() => null);
    if (!Driver || mine !== token) return;
    if (step.goto && location.hash !== step.goto) location.hash = step.goto;
    let element = await waitForTarget(step.target, () => mine !== token, step.fallback ? FALLBACK_AFTER_MS : WAIT_MS);
    let shown = step;
    if (!element && step.fallback && mine === token) {
      // The target sits behind a control, such as the phone menu: point at the control, then switch to the target.
      element = await waitForTarget(step.fallback.target, () => mine !== token);
      if (element) {
        shown = { ...step, hint: step.fallback.hint };
        watchFor(step.target, mine);
      }
    }
    if (mine !== token) return;
    const acting = Boolean(step.advanceOn || step.hint);
    const { number, total } = position(state);
    driver = Driver({
      animate: !matchMedia("(prefers-reduced-motion: reduce)").matches,
      allowClose: true,
      allowKeyboardControl: false,
      allowPageInteraction: true,
      overlayClickBehavior: "none",
      overlayOpacity: 0.55,
      stagePadding: 6,
      stageRadius: 10,
      popoverClass: "sabha-tour",
      focus: acting ? "none" : "popover",
      showProgress: true,
      closeBtnLabel: "Close the tour",
      onDestroyed: (_, __, { reason }) => {
        if (mine === token && (reason === "escape" || reason === "close")) change(dismiss(state));
      },
    });
    driver.highlight({
      element: element ?? undefined,
      popover: {
        title: step.title,
        description: step.body,
        side: step.side ?? "bottom",
        align: "center",
        showProgress: true,
        progressText: `Step ${number} of ${total}`,
        showButtons: ["next", "close"],
        nextBtnText: step.nextLabel ?? (acting ? "Skip this step" : "Next"),
        onPopoverRender: popover => {
          describe(shown, popover);
          popover.nextButton.classList.toggle("tour-skip", acting);
        },
        onNextClick: () => change(advance(state)),
        onCloseClick: () => change(dismiss(state)),
      },
    });
  }

  function watchFor(selector, mine) {
    const timer = setInterval(() => {
      if (mine !== token) clearInterval(timer);
      else if ([...document.querySelectorAll(selector)].some(visible)) { clearInterval(timer); void show(); }
    }, 300);
  }

  function sync(update = {}) {
    context = { ...context, ...update };
    change(onSignals(state, signalsFor(page, context)));
  }

  function start() {
    // Begin after whatever the visitor has already done, so the tour never points at a form they filled in.
    save(onSignals(startOn(page), signalsFor(page, context)));
    void show();
  }

  button.addEventListener("click", start);
  if (page === "admin") {
    context = { ...context, hash: location.hash, askAnswered: false };
    window.addEventListener("hashchange", () => sync({ hash: location.hash }));
    document.addEventListener("sabha-tour", event => { if (event.detail === "ask-answered") sync({ askAnswered: true }); });
  }
  if (state) save(state);
  if (!state && auto && !localStorage.getItem(SEEN)) start();
  else void show();
  return { sync, start };
}
