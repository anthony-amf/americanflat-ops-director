const { chromium } = require('playwright');
(async () => {
  const [src, pdf, pngBase] = process.argv.slice(2);
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 816, height: 1056 }, deviceScaleFactor: 2 });
  await p.goto('file://' + src); await p.evaluate(() => document.fonts.ready);
  await p.pdf({ path: pdf, format: 'Letter', printBackground: true, margin: { top: 0, bottom: 0, left: 0, right: 0 } });
  const pages = await p.$$('.page');
  for (let i = 0; i < pages.length; i++) await pages[i].screenshot({ path: `${pngBase}-p${i + 1}.png` });
  const over = await p.$$eval('.page', ps => ps.map(x => x.scrollHeight - x.clientHeight));
  console.log('overflow px per page', over);
  await b.close();
})();
