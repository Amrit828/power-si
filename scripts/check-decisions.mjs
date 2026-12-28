/** Exercise the imported Power SI workflows on a disposable app instance. */
import {chromium} from 'playwright-core';
import assert from 'node:assert/strict';
import {mkdirSync} from 'node:fs';
const base='http://127.0.0.1:18766';
const browser=await chromium.launch({channel:'chrome',headless:true});
const page=await browser.newPage();
const errors=[];
page.on('pageerror',e=>errors.push(e.message));
page.on('response',r=>{if(r.status()>=400)console.log(r.status(),r.url())});
page.setDefaultTimeout(9000);
mkdirSync('private',{recursive:true});
async function shot(id,width){
  await page.setViewportSize({width,height:965});
  await page.evaluate(()=>scrollTo(0,0));
  await page.screenshot({path:'private/'+id+'-'+width+'.png'});
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),id+' overflows');
}
try{
  const status=await (await page.request.get(base+'/health')).json();
  assert(status.db_path.includes('ui-check-'));
  await page.goto(base+'/tools');
  await page.locator('.analysis-stats').waitFor();
  assert.match(await page.locator('.finding h2').innerText(),/fell \$500 \(10%\)/);
  assert.match(await page.locator('.finding').innerText(),/agency/i);
  assert.match(await page.locator('.finding').innerText(),/outages/);
  for(const width of [1360,390])await shot('why',width);
  await page.locator('#extra').fill('5');
  assert.match(await page.locator('#extra-result').innerText(),/4,250/);
  await page.locator('#add-feedback summary').click();
  await page.locator('#review-form textarea').fill('The price is too expensive.');
  await page.locator('#review-form button').click();
  await page.getByText(/4 of 5 negative/).waitFor();
  await page.locator('#to-offers').click();
  await page.getByText('The annual plan brings in $20 more per month than matching the rival.').waitFor();
  for(const width of [1360,390])await shot('whatif',width);
  await page.locator('#offer-form [name=annual]').fill('7');
  await page.getByText(/Matching the rival brings in \$22.50/).waitFor();
  await page.locator('#offer-form button[type=reset]').click();
  await page.getByText('The annual plan brings in $20 more per month than matching the rival.').waitFor();
  await page.locator('#offer-text').fill('What if seven customers take the annual offer and we give them 20% off?');
  await page.locator('#offer-question button').click();
  await page.getByText(/Matching the rival brings in \$40/).waitFor();
  assert.equal(await page.locator('#offer-form [name=discount]').inputValue(),'20');
  await page.locator('nav a[href="#data"]').click();
  await page.click('[data-panel="customer-panel"]');
  await page.locator('#ledger-upload input[type=file]').setInputFiles({name:'ledger.csv',mimeType:'text/csv',buffer:Buffer.from('day,customer_id,segment,mrr,at_risk\n2026-01-01,A,SMB,15,0\n2026-02-01,B,Large,100,1\n')});
  await page.locator('#ledger-upload button').click();
  await page.getByText(/Imported accounts/).waitFor();
  await page.getByText(/rose \$85/).waitFor();
  await page.locator('#analysis-why details').filter({hasText:'Account ledger ·'}).locator('summary').click();
  await page.selectOption('#movement','canceled');
  assert.match(await page.locator('#account-table').innerText(),/SMB/);
  await page.click('[data-view="if"]');
  await page.locator('#advanced summary').click();
  await page.locator('#offer-form [name=at_risk]').fill('0');
  await page.getByText(/Enter how many customers are at risk/).waitFor();
  await page.click('[data-view="ask"]');
  await page.locator('#examples button:visible').first().click();
  await page.locator('#question .row button').click();
  await page.locator('#takeaway h2').waitFor();
  await page.locator('#see-mentions').click();
  await page.locator('#mentions').waitFor();
  for(const panel of ['prices','events','releases','mentions']){
    await page.click('[data-panel='+panel+']');
    await page.locator('#'+panel).waitFor();
  }
  assert.deepEqual(errors,[]);
  console.log('Passed example, stress preview, reviews, price reversal, import, filters and mobile checks.');
}finally{console.log(errors);await browser.close()}
