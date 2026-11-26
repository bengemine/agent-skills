/* Opens a persistent browser profile at a Microsoft sign-in URL and prints the
 * address the browser lands on (the one carrying ?code=).
 *
 * Usage: node browser_login.cjs <authorize-url> <profile-dir> [wait-seconds] [headed] [email]
 *
 * The profile keeps the Microsoft sign-in session cookie, so after one sign-in a
 * later run goes straight through without a password. Prints one JSON line:
 *   {"url": "<final address>"}                      when it has the code
 *   {"url": "...", "needs_login": true, ...}        when a sign-in is still required
 */
const { chromium } = require("@playwright/test");

const [url, profile, waitArg, mode, email] = process.argv.slice(2);
const headed = mode === "headed";
const waitMs = (parseInt(waitArg || "60", 10)) * 1000;

const visible = async (locator) => (await locator.count()) && locator.first().isVisible().catch(() => false);

(async () => {
  let context;
  const options = {
    headless: !headed,
    args: ["--no-first-run", "--no-default-browser-check"],
    viewport: { width: 1100, height: 800 },
  };
  try {
    context = await chromium.launchPersistentContext(profile, { ...options, channel: "chrome" });
  } catch (error) {
    context = await chromium.launchPersistentContext(profile, options);
  }

  const page = context.pages()[0] || (await context.newPage());
  let landed = "";

  const look = (target) => {
    if (!landed && /[?&]code=/.test(target)) landed = target;
  };
  page.on("request", (request) => look(request.url()));
  page.on("framenavigated", (frame) => {
    if (frame === page.mainFrame()) look(frame.url());
  });

  try {
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 30000 });
  } catch (error) {
    /* the page may abort its own navigation; the listeners still see the address */
  }

  const deadline = Date.now() + waitMs;
  while (!landed && Date.now() < deadline) {
    if (/[?&]code=/.test(page.url())) {
      landed = page.url();
      break;
    }
    const password = page.locator("input[type=password]");
    const user = page.locator("input[type=email], input[name=loginfmt]");
    if (!(await visible(password))) {
      if (email && (await visible(user)) && !(await user.first().inputValue().catch(() => ""))) {
        await user.first().fill(email).catch(() => {});
      }
      for (const label of ["Next", "Yes", "Continue"]) {
        const button = page.getByRole("button", { name: label, exact: true });
        if (await visible(button)) {
          await button.first().click().catch(() => {});
          break;
        }
      }
    }
    await page.waitForTimeout(750);
  }

  if (landed) {
    console.log(JSON.stringify({ url: landed }));
  } else {
    const title = await page.title().catch(() => "");
    const needsLogin = await page
      .locator("input[type=password], input[type=email], input[name=loginfmt]")
      .count()
      .then((count) => count > 0)
      .catch(() => false);
    console.log(JSON.stringify({ url: page.url(), title, needs_login: needsLogin }));
  }
  await context.close();
})().catch((error) => {
  console.log(JSON.stringify({ error: String(error && error.message ? error.message : error) }));
  process.exit(1);
});
