// Run against npm run preview or a Vercel preview. All form submissions here
// are intercepted: this smoke test must not create leads or send email.
import assert from "node:assert/strict";
import AxeBuilder from "@axe-core/playwright";
import { chromium } from "@playwright/test";
import { pages } from "../src/publicSite/catalog.js";

const baseURL = process.env.PUBLIC_TEST_URL || "http://127.0.0.1:4189";
const browser = await chromium.launch({channel:process.env.PLAYWRIGHT_CHANNEL || "chromium"});
const extraHTTPHeaders = process.env.VERCEL_AUTOMATION_BYPASS_SECRET
  ? {"x-vercel-protection-bypass": process.env.VERCEL_AUTOMATION_BYPASS_SECRET} : {};
const client = await browser.newContext({baseURL, extraHTTPHeaders});
const errors = [];
async function checkAccessibility(page) {
  const {violations} = await new AxeBuilder({page}).withTags(["wcag2a","wcag2aa","wcag21aa"]).analyze();
  assert.deepEqual(violations.map(v=>({rule:v.id,targets:v.nodes.map(n=>n.target)})), [], page.url());
}
try {
  await client.route("**/api/marketing/interactions", route => route.fulfill({status:204}));
  const page = await client.newPage();
  await page.emulateMedia({reducedMotion:"reduce"});
  page.on("pageerror", err=>errors.push(err.message));
  for (const lang of ["es","en","pt"]) {
    await page.goto(pages.home[lang]);
    await page.locator(".hm-menu-trigger, .hm-language a").first().waitFor({state:"attached"});
    assert.equal(await page.locator("html").getAttribute("lang"),lang);
    assert.ok(await page.getByRole("heading",{level:1}).isVisible());
    await checkAccessibility(page);
    await page.keyboard.press("Tab");
    assert.ok(await page.locator(":focus").count());
    await page.locator(".hm-hero__actions a").last().click();
    await page.waitForURL(url=>url.pathname===pages.studio[lang]);
    assert.equal(await page.locator("html").getAttribute("lang"),lang);
    await checkAccessibility(page);
    await page.locator("#name").fill("Studio QA");
    await page.locator("#email").fill("qa@example.org");
    await page.locator("#company").fill("Example");
    await page.locator('#brief button[type="submit"]').click();
    await page.locator("#prepared-message").fill("Edited QA inquiry");
    const payloads = [];
    await page.route("**/api/leads", async route=>{
      payloads.push(route.request().postDataJSON());
      if (payloads.length===1) await route.abort();
      else await route.fulfill({json:{ok:true}});
    });
    await page.locator("#send-lead").click();
    await page.locator("#send-lead:enabled").waitFor();
    assert.equal(await page.locator("#prepared-message").inputValue(),"Edited QA inquiry");
    await page.locator("#send-lead").click();
    await page.locator("#brief-preview").waitFor({state:"hidden"});
    assert.equal(payloads.length,2);
    assert.deepEqual(payloads[0],payloads[1]);
    assert.equal(payloads[0].message,"Edited QA inquiry");
    await page.unroute("**/api/leads");
  }
  assert.equal((await client.request.get("/page-that-does-not-exist-seo-test")).status(),404);
  assert.equal((await client.request.get("/videos/dummy/edit-lyrics")).status(),200);
  const callback = await client.request.get("/?reset_password=example");
  assert.match(await callback.text(),/name="robots" content="noindex/);
  assert.deepEqual(errors,[]);
  const timings = [];
  for (let i=0;i<5;i++) {
    const ctx = await browser.newContext({baseURL,extraHTTPHeaders, viewport:{width:390,height:844},deviceScaleFactor:2,isMobile:true,hasTouch:true,serviceWorkers:"block"});
    await ctx.route("**/api/marketing/interactions", route => route.fulfill({status:204}));
    const mobile = await ctx.newPage();
    const cdp = await ctx.newCDPSession(mobile);
    await cdp.send("Network.enable");
    await cdp.send("Network.emulateNetworkConditions",{offline:false,latency:120,downloadThroughput:200000,uploadThroughput:93750});
    await cdp.send("Emulation.setCPUThrottlingRate",{rate:4});
    const requests = [];
    mobile.on("request",req=>requests.push(new URL(req.url()).pathname));
    await mobile.addInitScript(()=>{
      window.measure = {cta:null, cls:0};
      const check = () => {
        const links = [...document.querySelectorAll(".hm-hero__actions a")];
        if (links.length === 2 && links.every(a=>{
          const r = a.getBoundingClientRect();
          return r.top>=0 && r.bottom<=innerHeight && a.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        }) && performance.getEntriesByName("first-contentful-paint").length)
          window.measure.cta = performance.now();
        else requestAnimationFrame(check);
      };
      requestAnimationFrame(check);
      let start=-Infinity,last=-Infinity,score=0;
      new PerformanceObserver(list=>{
        for(const shift of list.getEntries()) {
          if(shift.hadRecentInput) continue;
          if(shift.startTime-last>=1000 || shift.startTime-start>=5000){ start=shift.startTime; score=0; }
          last=shift.startTime; score+=shift.value;
          window.measure.cls=Math.max(score,window.measure.cls);
        }
      }).observe({type:"layout-shift",buffered:true});
    });
    await mobile.goto("/",{waitUntil:"commit"});
    await mobile.waitForTimeout(8000);
    timings.push(await mobile.evaluate(()=>window.measure));
    assert.ok(!requests.includes("/samples/sample-reef.png"));
    assert.ok(!requests.includes("/landing/hero/estilos-genly.mp4"));
    await ctx.close();
  }
  console.log(JSON.stringify({baseURL,timings},null,2));
  const median = values=>values.sort((a,b)=>a-b)[2];
  assert.ok(timings.every(x=>x.cta!==null),"Both CTAs must be visible");
  assert.ok(median(timings.map(x=>x.cta))<=2500,"CTA median exceeds 2.5 s");
  assert.ok(median(timings.map(x=>x.cls))<=0.1,"CLS median exceeds 0.1");
} finally {
  await browser.close();
}
