/** Run against an isolated test instance only. Never import data into the user's desk. */
import {chromium} from 'playwright-core';
import assert from 'node:assert/strict';
import {mkdirSync} from 'node:fs';
const origin='http://127.0.0.1:18766';
const browser=await chromium.launch({channel:'chrome',headless:true});
const page=await browser.newPage();
mkdirSync('private',{recursive:true});
try {
  const status=await (await page.request.get(origin+'/health')).json();
  assert(status.db_path.includes('ui-check-'));
  await page.goto(origin+'/tools#data');
  await page.click('[data-panel="daily-panel"]');
  const fields={currency:'USD',margin:82,monthly_churn:3,cac:180,cash:50000,monthly_opex:2000,monthly_ads:300};
  for(const [key,val] of Object.entries(fields)) await page.locator('[name='+key+']').fill(String(val));
  await page.locator('#tiers').fill('Pro = 20');
  await page.locator('#profile button').click();
  await page.getByText('Profile saved.').waitFor();
  const csv=['day,tier,mrr,active,failures'];
  for(let i=0;i<440;i++){
    const day=new Date(Date.UTC(2025,0,1+i)).toISOString().slice(0,10);
    csv.push([day,'Pro',1200+i*2+Math.round(80*Math.sin(i/12)),80,1].join(','));
  }
  await page.locator('#upload input[type=file]').setInputFiles({name:'sample.csv',mimeType:'text/csv',buffer:Buffer.from(csv.join('\n'))});
  await page.locator('#upload button').click();
  await page.getByText('440 rows accepted, 0 rejected.').waitFor();
  await page.locator('nav a[href="#decisions"]').click();
  await page.locator('[data-view=ask]').click();
  for(const n of [0,1,2]){
    await page.locator('#examples button').nth(n).click();
    await page.locator('#question button[type=submit], #question .row button').first().click();
    await page.locator('#answer summary').first().waitFor({timeout:90000});
    if(n){
      assert.equal(await page.locator('#chart polyline').count(),n===1?3:4);
      assert.match(await page.locator('#takeaway').innerText(),/Median estimate/);
      await page.selectOption('#quantile','p10');
      assert.match(await page.locator('#takeaway').innerText(),/Lower estimate/);
      if(n===2)assert.match(await page.locator('#takeaway').innerText(),/cash/i);
    }else{
      assert.match(await page.locator('#takeaway').innerText(),/seven days/);
    }
  }
  await page.screenshot({path:'private/test-forecast.png',fullPage:true});
  console.log('Isolated profile, CSV, diagnosis, matching, stress and chart checks passed');
}finally{await browser.close()}
