// Exports the vehicle image SVGs to PNG, 512 px wide, transparent background (Playwright's bundled Chromium):
//   node tools/ui_svg_kit/vehicle_images_png.js openpilot/selfdrive/assets/c3xl/vehicles/*/*.svg
// (if `require('playwright')` is not found, run with NODE_PATH=$(npm root -g))
const { chromium } = require('playwright');
const path = require('path');
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 512, height: 412 }, deviceScaleFactor: 1 });
  for (const f of process.argv.slice(2)) {
    const abs = path.resolve(f);
    await p.goto('file://' + abs);
    await p.screenshot({ path: abs.replace(/\.svg$/, '.png'), omitBackground: true, clip: { x: 0, y: 0, width: 512, height: 412 } });
  }
  await b.close();
})();
