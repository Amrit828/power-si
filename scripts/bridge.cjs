const fs = require('node:fs');
const {computeMrr} = require('../.bridge/metrics/mrr');
const {computeRevenueByPlan} = require('../.bridge/metrics/plans');
const {extractStructuredData,scrapeSemanticHTML} = require('../.bridge/watch');

async function main() {
  const input = JSON.parse(fs.readFileSync(0,'utf8'));
  if (input.action === 'changelog') {
    const updates = [...extractStructuredData(input.html),...scrapeSemanticHTML(input.url,input.html)];
    return updates.filter(u => u.title && /^https:\/\//.test(u.url)).slice(0,20);
  }
  let subs = input.subscriptions, failures = [];
  if (input.action === 'pull') {
    const {fetchAllSubscriptions,fetchFailedInvoices} = require('../.bridge/stripe/client');
    const Stripe = require('stripe');
    const key = process.env.STRIPE_SECRET_KEY;
    if (!key) throw Error('No Stripe key');
    const client = new Stripe(key,{apiVersion:'2025-02-24.acacia',maxNetworkRetries:2});
    [subs,failures] = await Promise.all([fetchAllSubscriptions(client),fetchFailedInvoices(client,30)]);
  } else if (input.action !== 'replay') throw Error('Unknown action');
  const total = computeMrr(subs);
  if (!['usd','eur','gbp','cad','aud','inr'].includes(total.currency.toLowerCase()))
    throw Error('Unsupported currency');
  const {plans} = computeRevenueByPlan(subs);
  const bySubscription = new Map(subs.map(s=>[s.id,s.items[0]?.planName]));
  const rows = plans.map(p => ({
    tier:p.planName, mrr:p.mrrCents/100, active:p.activeSubscribers,
    ...(input.action==='pull' ? {open_failed_invoices_30d:
      failures.filter(f=>bySubscription.get(f.subscriptionId)===p.planName).length} : {})
  }));
  return {rows,currency:total.currency,total_mrr:total.totalMrrCents/100,status:total.statusBreakdown};
}
main().then(result=>process.stdout.write(JSON.stringify(result))).catch(()=>{
  console.error('Connector failed. Check credentials, permissions, currency and input schema.');
  process.exitCode=1;
});
