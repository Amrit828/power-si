/** Live smoke test. Only run against a disposable instance with a configured Gemini route. */
import {chromium} from 'playwright-core';
import assert from 'node:assert/strict';
import {mkdirSync} from 'node:fs';
const origin='http://127.0.0.1:18766';
const browser=await chromium.launch({channel:'chrome',headless:true});
const page=await browser.newPage({viewport:{width:1360,height:860}});
mkdirSync('private',{recursive:true});
const errors=[];
page.on('pageerror',e=>errors.push(e.message));
try {
  const status=await (await page.request.get(origin+'/health')).json();
  assert(status.db_path.includes('ui-check-'));
  await page.goto(origin+'/tools#data');
  await page.locator('#fields input').first().waitFor();
  const fields={company:'Dispatch Finch',product:'Email newsletter publishing, subscriber management and paid subscription tools for independent writers and online creators.',segments:'Independent writers, newsletter publishers'};
  for(const [key,val] of Object.entries(fields)) await page.locator('[name='+key+']').fill(String(val));
  await page.locator('#startup button').click();
  await page.waitForURL('**/tools#radar');
  await page.click('[data-panel="discovery"]');
  await page.locator('#rediscover').waitFor({timeout:170000});
  const data=await (await page.request.get(origin+'/api/saas')).json();
  console.log(data.discovery.status,data.discovery.competitors.map(c=>[c.name,c.pricing,c.changelog]),data.sentiment.refresh);
  assert(data.discovery.competitors.length>0);
  assert.equal(data.events.length,0);
  assert.equal(data.rows.length,0);
  assert.equal(data.profile,null);
  assert.equal(await page.locator('.rival').count(),data.discovery.competitors.length);
  for (const width of [1360,390]){
    await page.setViewportSize({width,height:900});
    await page.evaluate(()=>window.scrollTo(0,0));
    await page.screenshot({path:'private/discovery-'+width+'.png'});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
  await page.locator('#scan').click();
  await page.locator('#notice:not(:empty)').waitFor({timeout:125000});
  console.log(await page.locator('#notice').innerText());
  assert.deepEqual(errors,[]);
}finally{await browser.close()}
