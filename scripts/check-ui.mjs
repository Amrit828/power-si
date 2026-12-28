import {chromium} from 'playwright-core';
import assert from 'node:assert/strict';
import {mkdirSync} from 'node:fs';

const browser=await chromium.launch({channel:'chrome',headless:true});
const error=[];
const page=await browser.newPage();
page.on('pageerror', e=>error.push(e.message));
mkdirSync('private',{recursive:true});
try {
  await page.goto('http://127.0.0.1:8765/tools');
  await page.waitForFunction(()=>!document.getElementById('stamp').textContent.includes('Reading'));
  for (const width of [1360,390]) {
    await page.setViewportSize({width,height:900});
    for(const name of ['radar','decisions','data']){
      await page.locator('nav a[href="#'+name+'"]').click();
      await page.locator('#'+name).waitFor({state:'visible'});
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),name+' overflows');
      await page.screenshot({path:'private/'+name+'-'+width+'.png',fullPage:true});
    }
    await page.click('nav a[href="/"]');
    await page.locator('#story:visible,#inputs:visible').first().waitFor();
    if(await page.locator('#inputs').isVisible())await page.click('#sample');
    await page.locator('#story').waitFor();
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Story overflow');
    await page.screenshot({path:'private/story-'+width+'.png',fullPage:true});
    await page.click('a[href="/tools#radar"]');
    await page.locator('#radar').waitFor();
  }
  assert.deepEqual(error,[]);
  console.log('Desktop and mobile checks passed.');
} finally {await browser.close()}
