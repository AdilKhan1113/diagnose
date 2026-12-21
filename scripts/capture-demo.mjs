// Capture frames of the web UI running the "Hotel Wi-Fi" demo, for docs/img/demo.gif.
// Usage: node scripts/capture-demo.mjs <base-url> <out-dir>   (needs a running `diagnose serve`)
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const [base = "http://127.0.0.1:8801", out = "frames"] = process.argv.slice(2);
mkdirSync(out, { recursive: true });

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 900, height: 760 }, deviceScaleFactor: 1 });
let n = 0;
const frame = async (repeat = 1) => {
  const buf = await page.screenshot();
  for (let i = 0; i < repeat; i++) {
    require("node:fs").writeFileSync(`${out}/frame-${String(n++).padStart(3, "0")}.png`, buf);
  }
};

await page.goto(base);
await page.getByRole("radio", { name: /Hotel Wi-Fi/ }).check();
await frame(6);
await page.getByRole("button", { name: "Start diagnosis" }).click();
const results = page.getByRole("heading", { name: "Most likely causes" });
await results.waitFor();
await results.evaluate((el) => el.scrollIntoView({ block: "start" }));
const verdict = page.getByRole("region", { name: /sign in/ });
for (let i = 0; i < 60 && !(await verdict.isVisible()); i++) {
  await page.waitForTimeout(220);
  await frame();
}
await page.getByRole("button", { name: "Why this test?" }).last().click();
await page.getByRole("region", { name: /was chosen/ }).last().scrollIntoViewIfNeeded();
await frame(10);
await verdict.scrollIntoViewIfNeeded();
await page.evaluate(() => window.scrollBy(0, -20));
await frame(14);
await browser.close();
console.log(`${n} frames`);
