const $ = id => document.getElementById(id);
const esc = v => String(v).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const dateText = d => new Date(d).toLocaleString(undefined,{month:'short',day:'numeric',year:'numeric',hour:'2-digit',minute:'2-digit'});
const json = x => '<pre>'+esc(JSON.stringify(x,null,2))+'</pre>';
const money = v => v.toLocaleString(undefined,{maximumFractionDigits:2});
const fields = {currency:'Currency code',margin:'Gross margin (%)',monthly_churn:'Monthly churn (%)',cac:'Acquisition cost',cash:'Cash balance',monthly_opex:'Monthly costs excluding ads',monthly_ads:'Monthly ad spend'};
const percent = k => ['margin','monthly_churn'].includes(k);
let database;
function notice(text,error=false) {
  $('notice').textContent=text;
  $('notice').className=error?'error':'';
}
async function api(path,body,method='POST') {
  const file=body instanceof FormData;
  const res=await fetch('/api/'+path,body===undefined?{}:{method,body:file?body:JSON.stringify(body),headers:file?{}:{'Content-Type':'application/json'}});
  const data=await res.json();
  if(!res.ok) throw Error(Array.isArray(data.detail)?data.detail.map(x=>x.loc.join('.')+' '+x.msg).join(', '):data.detail);
  return data;
}
function action(id,callback){
  const el=$(id);
  el.addEventListener(el.tagName==='FORM'?'submit':'click',async e=>{
    e.preventDefault();
    const btn=el.tagName==='FORM'?el.querySelector('button'):el;
    const label=btn.textContent;
    btn.disabled=true;btn.textContent='Working…';notice('');
    try{await callback()}catch(err){
      if(id==='question')$('answer').textContent='Couldn’t display this answer. Try a different question.';
      notice(err.message,true);
    }
    finally{btn.disabled=false;btn.textContent=label}
  });
}
function navigate(){
  window.scrollTo(0,0);
  if(location.hash==='#demo')return location.replace('/');
  const page=['radar','data'].includes(location.hash.slice(1))?location.hash.slice(1):'decisions';
  for(const s of document.querySelectorAll('section')) s.hidden=s.id!==page;
  for(const a of document.querySelectorAll('nav a')) {
    if(a.hash==='#'+page) a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');
  }
  notice('');
}
window.addEventListener('hashchange',navigate);
for(const tab of document.querySelectorAll('[data-panel]')){
  tab.onclick=()=>{
    if(tab.closest('#market-tabs'))$('stamp').hidden=!['prices','releases','events'].includes(tab.dataset.panel);
    for(const item of tab.parentElement.querySelectorAll('button')){
      item.setAttribute('aria-pressed',String(item===tab));
      $(item.dataset.panel).hidden=item!==tab;
    }
  };
}
function meta(page){
  return '<div class="meta">'+esc(new URL(page.url).hostname)+'<a target="_blank" rel="noopener noreferrer" href="'+esc(page.url)+'">View source ↗</a></div>';
}
function events(items){
  return items.map(e=>'<details><summary>'+esc(e.day+' · '+e.kind.replaceAll('_',' ')+' · '+e.tier)+'</summary>'+json(e)+'</details>').join('');
}
function renderActivity(data){
  const company=$('news-company'),category=$('news-category'),period=$('news-period');
  const options=(select,title,values)=>{
    const previous=select.value;
    select.replaceChildren(new Option(title,''));
    for(const [value,label] of values)select.add(new Option(label,value));
    if(values.some(([v])=>v===previous))select.value=previous;
  };
  options(company,'All competitors',data.companies.map(c=>[c.domain,c.name]));
  const categories=[...new Set(data.companies.flatMap(c=>c.items.map(i=>i.category)))].sort();
  options(category,'All activities',categories.map(s=>[s,s]));
  const sources=data.companies.some(c=>['ok','failed'].includes(c.release_status))?'Google News RSS and GitHub releases':'Google News RSS';
  $('news-stamp').textContent=sources+' · '+(data.checked?'Last check '+dateText(data.checked):'No feed checks yet')+
    (database.page_monitor?' · Page monitoring enabled':' · Page checks off');
  $('scan').disabled=!data.companies.length;
  function show(){
    const companies=data.companies.filter(c=>!company.value||company.value===c.domain);
    const group=companies.flatMap(c=>c.items.map(i=>({...i,company:c.name})));
    const interval=Number(period.value)*86400000;
    const cutoff=Date.parse(data.as_of)-interval;
    const items=group.filter(i=>Date.parse(i.published)>cutoff&&(!category.value||category.value===i.category))
      .sort((a,b)=>b.published.localeCompare(a.published));
    const pending=companies.filter(c=>c.status==='pending');
    const incomplete=companies.filter(c=>['failed','partial'].includes(c.status));
    const coverage=incomplete.map(c=>'<p>'+esc(c.name)+' · '+(c.status==='failed'?'Feed unavailable':'Some feeds unavailable')+
      (c.last_success?' · Last results '+dateText(c.last_success):'')+'</p>').join('');
    const busy=['pending','discovering','sampling','verifying'].includes(database.discovery.status);
    const empty=!companies.length?busy?'Finding competitors and checking feeds…':'<a href="#data">Add your product details</a> or open Watchlist to find competitors.':
      pending.length?'Use Refresh news to check the latest announcements.':'No matching headlines. Try a longer period or a different filter.';
    const count=new Set(items.map(i=>i.company)).size;
    const comparisons=companies.map(c=>{
      const posts=c.items.filter(i=>!category.value||category.value===i.category);
      const total=posts.filter(i=>Date.parse(i.published)>cutoff).length;
      const prior=posts.filter(i=>Date.parse(i.published)<=cutoff&&Date.parse(i.published)>cutoff-interval).length;
      const detail=c.status!=='ok'?'Incomplete coverage':period.value==='90'?'In this period':prior+' in prior '+period.value+' days';
      return '<div><b>'+esc(c.name)+'</b><strong>'+total+' '+(total===1?'post':'posts')+'</strong><small>'+detail+'</small></div>';
    }).join('');
    const topics=items.reduce((acc,i)=>acc.set(i.category,(acc.get(i.category)||0)+1),new Map());
    const tags=Array.from(topics,([k,n])=>esc(k)+' · '+n).join(' &nbsp; ');
    $('news-results').innerHTML=coverage+
      (items.length?'<div class="news-summary"><strong>'+items.length+' published '+(items.length===1?'update':'updates')+' from '+count+' '+(count===1?'competitor':'competitors')+'</strong><span>'+tags+'</span></div>':
      '<div class="empty">'+empty+'</div>')+
      (companies.length&&data.checked?'<div class="news-compare">'+comparisons+'</div>':'')+
      '<p class="news-note">Counts cover indexed posts only. Dates are publication dates in UTC. A post can describe an existing feature.</p>'+
      items.map(i=>'<article class="news-item"><div><b>'+esc(i.company)+'</b><time datetime="'+esc(i.published)+'">'+
        new Date(i.published).toLocaleDateString(undefined,{day:'numeric',month:'short',year:'numeric',timeZone:'UTC'})+'</time></div>'+
        '<div><a href="'+esc(i.url)+'" target="_blank" rel="noopener noreferrer">'+esc(i.title)+' ↗</a><small>'+
        esc(i.publisher)+' · '+(i.source==='github'?'GitHub release':i.channel?'Update channel':'Company publication')+'</small></div><span>'+esc(i.category)+'</span></article>').join('');
  }
  company.onchange=category.onchange=period.onchange=show;
  show();
}
let poll;
function renderDiscovery(record){
  clearTimeout(poll);
  const status=record.status;
  const messages={
    pending:'Discovery queued…',
    discovering:'Gemini is finding alternatives for your customers…',
    verifying:'Checking competitor websites, pricing and release pages…',
    researching:'Checking Gemini’s citations against the original pages…',
    sampling:'Collecting public mentions on Hacker News…',
  };
  $('rediscover').hidden=status==='manual'||!!messages[status];
  const details=status==='manual'?'Showing manually configured sources. <a href="#data">Add your product details</a> to find competitors with Gemini.':
    messages[status]||esc(record.message||'Gemini suggested these competitors. Check each match below.');
  $('progress').innerHTML='<p>'+details+'</p>';
  const link=(url,text)=>'<a target="_blank" rel="noopener noreferrer" href="'+esc(url)+'">'+esc(text)+' ↗</a>';
  $('research').hidden=!database.page_monitor||!record.competitors.length||!!messages[status];
  const research=database.page_monitor?record.research:null;
  const explanation={
    disabled:'Google Search is disabled or Gemini is unavailable.',
    rate_limited:'Gemini reached its request limit. Next retry available '+(research?.next_check?dateText(research.next_check):'after the cooldown')+'. Direct monitoring continues.',
    unavailable:'Search is unavailable. Direct monitoring continues.',
    unverified:'No cited excerpts could be confirmed on the original pages.',
    checked:'Matched '+research?.sources?.length+' of '+research?.proposed+' citations against live pages. Summaries are AI interpretations. Individual opinions are excluded from sentiment scores.'
  };
  const origin=research?.metadata===false?' Google search metadata was unavailable.':'';
  $('search-result').innerHTML='<p>'+esc((explanation[research?.status]||'Ask Gemini to find sources and compare its citations with the original pages.')+origin)+'</p>'+
    (research?.sources||[]).map(s=>'<details><summary>'+esc(s.domain+' · '+s.kind+' · '+s.summary)+'</summary><blockquote>'+esc(s.quote)+'</blockquote>'+link(s.url,'Original page')+' · Excerpt matched '+dateText(s.checked)+'</details>').join('');
  $('rivals').innerHTML=record.competitors.map(c=>{
    const source=(key,label)=>{
      const page=database.pages.find(p=>p.url===c[key]);
      return page?link(c[key],label+(page.last_failed?' (last check failed)':'')):'';
    };
    const feed=database.sentiment.refresh.find(f=>f.company===c.name && f.source==='hackernews');
    const count=database.sentiment.groups.find(g=>g.company===c.name && g.source==='hackernews')?.current.n||0;
    const tone=feed?.status==='failed'?'Mention check failed':!feed?'Checking mentions…':count?count+(count===1?' mention':' mentions')+' in 90 days':'No recent matches'+(feed.latest?' · Last '+feed.latest:'');
    const role=({direct:'Direct alternative',suite:'Larger suite',substitute:'Substitute'})[c.role]||'Direct alternative';
    return '<div class="rival"><b>'+link(c.homepage,c.name)+'</b><details><summary>'+role+' · Why this match?</summary>'+esc(c.reason)+'</details><div>'+source('pricing','Pricing')+source('changelog','Changelog')+link('https://hn.algolia.com/?type=comment&query='+encodeURIComponent(c.query||c.domain),tone)+'</div></div>';
  }).join('');
  if(messages[status]) poll=setTimeout(async()=>{
    try{
      const update=await api('saas/discovery');
      if(messages[update.status])renderDiscovery(update);
      else await load(true);
    }catch(err){notice(err.message,true)}
  },2000);
  else if(research?.status==='rate_limited')poll=setTimeout(async()=>{
    try{await load(true)}catch(err){notice(err.message,true)}
  },Math.min(3600000,Math.max(60000,Date.parse(research.next_check)-Date.now()+65000)));
}
async function load(marketOnly=false){
  database=await api('saas');
  const {pages,rows,profile}=database;
  $('workspace-name').textContent=database.product?.company||'Power SI';
  renderDiscovery(database.discovery);
  renderActivity(database.activity);
  renderFeedback(database.sentiment);
  const info=database.analyst_provider==='freellmapi'?
    (database.llm_configured?'FreeLLMAPI sends your question and evidence labels to the configured provider. Only verified Gemini responses are used.':'FreeLLMAPI key missing. Local rules are active.'):
    database.analyst_provider==='gemini'?
    (database.llm_configured?'Gemini receives your question and evidence labels. Leave sensitive details out of questions.':'Gemini key missing. Local rules are active.'):
    database.llm_configured?'Local language model available · Calculations run in Python.':'Local rules active.';
  $('llm-mode').textContent=info;
  $('validation').innerHTML=validation(database.calibration.horizons);
  $('stamp').textContent=pages.length?'Saved snapshots through '+dateText(pages.map(p=>p.checked).sort().at(-1))+' · '+(database.page_monitor?'Page checks enabled':'Page checks off. Refresh news updates the feed only.'):'No page snapshots saved.';
  let prices='',news='';
  for(const page of pages){
    const entries=Object.entries(page.observed);
    if(typeof entries[0]?.[1]==='object'){
      prices+=meta(page)+entries.map(([name,v])=>v.excerpts?'<details><summary>Pricing text · billing terms unclear</summary>'+v.excerpts.map(t=>'<p>'+esc(t)+'</p>').join('')+'</details>':'<div class="price"><div><b>'+esc(name)+'</b><small>'+esc(v.billing)+'</small></div><div><strong>'+esc(v.symbol+money(v.amount))+'</strong> '+esc(v.terms)+'</div></div>').join('');
    }else{
      const stamp=url=>url.match(/\d{4}-\d{2}-\d{2}/)?.[0]||'';
      entries.sort((a,b)=>stamp(b[1]).localeCompare(stamp(a[1])));
      news+=meta(page)+entries.map(([title,url])=>{
        const d=url.match(/\/(\d{4}-\d{2}-\d{2})/);
        return '<a class="release" rel="noopener noreferrer" target="_blank" href="'+esc(url)+'"><span>'+esc(d?d[1]:'Release')+'</span>'+esc(title)+'</a>';
      }).join('');
    }
  }
  $('prices').innerHTML=prices||'<p>No pricing snapshots yet.</p>';
  $('releases').innerHTML=news||'<p>No releases captured yet.</p>';
  $('events').innerHTML=events(database.events)||'<div class="empty">No recorded price or release changes. See Recent activity for published announcements.</div>';
  if(marketOnly)return;
  window.updateAnalysis(database);
  for(const key of ['company','website','product'])$('startup').elements[key].value=database.product?.[key]||'';
  $('startup').elements.segments.value=(database.product?.customer_segments||profile?.segments||[]).join(', ');
  $('fields').innerHTML=Object.entries(fields).map(([key,label])=>'<label>'+label+'<input required name="'+key+'" '+(key==='currency'?'pattern="[A-Z]{3}" maxlength="3" placeholder="USD"':'type="number" min="0" step="any" '+(percent(key)?'max="100"':''))+' value="'+(profile?esc(percent(key)?+(profile[key]*100).toFixed(6):profile[key]):'')+'"></label>').join('');
  $('tiers').value=profile?Object.entries(profile.tiers).map(([name,value])=>name+' = '+value).join('\n'):'';
  const count=new Set(rows.map(r=>r.day)).size;
  $('billing').textContent=rows.length?count+' days imported →':'No billing data →';
  $('coverage').innerHTML=rows.length?'Using '+count+' days of business data · '+esc(profile.currency):'You can ask about competitor activity and public feedback. For revenue forecasts, <a id="add-daily" href="#data">add daily metrics</a>.';
  if($('add-daily'))$('add-daily').onclick=()=>document.querySelector('[data-panel="daily-panel"]').click();
  $('prompt').placeholder=rows.length?'What if we double ad spend?':'What is the public sentiment?';
  for(const b of $('examples').children)b.hidden=!rows.length&&!/sentiment|competitors/.test(b.textContent);
  $('loaded').textContent=rows.length?rows.length+' observations across '+count+' days.':'No private data imported.';
}
action('rediscover',async()=>renderDiscovery(await api('saas/discovery',{})));
action('search-sources',async()=>{
  await api('saas/research',{});
  await load(true);
});
action('scan',async()=>{
  const data=await api('saas/activity',{});
  database.activity=data;
  renderActivity(data);
  document.querySelector('[data-panel="activity"]').click();
  const passed=data.companies.filter(c=>c.status==='ok').length;
  notice(passed+' of '+data.companies.length+' competitors fully checked. Saved results are kept if a feed fails.',!passed);
});
function productDetails(){
  const data=Object.fromEntries(new FormData($('startup')));
  data.segments=data.segments.split(',').map(s=>s.trim()).filter(Boolean);
  return data;
}
action('startup',async()=>{
  const data=productDetails();
  if(![data.company,data.website,data.product].some(s=>s.trim())&&!database.product)throw Error('Enter a product description, website or startup name.');
  await api('saas/product',data,'PUT');
  location.hash='radar';
  await load(true);
});
action('profile',async()=>{
  const data={...productDetails(),...Object.fromEntries(new FormData($('profile')))};
  for(const key of Object.keys(fields)) if(key!=='currency')data[key]=Number(data[key])/(percent(key)?100:1);
  data.tiers=Object.create(null);
  for(const line of $('tiers').value.trim().split('\n')){
    const parts=line.split('=').map(t=>t.trim());
    if(parts.length!==2||!parts[0]||!parts[1]||parts[0] in data.tiers||!Number.isFinite(+parts[1]))throw Error('Enter each tier once, in the form Basic = 10.');
    data.tiers[parts[0]]=Number(parts[1]);
  }
  await api('saas/profile',data,'PUT');await load();notice('Profile saved.');
});
action('upload',async()=>{
  const report=await api('saas/csv',new FormData($('upload')));
  await load();$('imports').innerHTML='<a href="#decisions">See what changed →</a><details><summary>Import details</summary>'+json(report)+'</details>';
  notice(report.accepted+' rows accepted, '+report.errors.length+' rejected.',report.errors.length>0);
});
for(const text of ['How did revenue change?','Match a 20% cut or a 15% annual discount?','Double ad spend if churn hits 6%?','What is the public sentiment?','What have competitors announced recently?']){
  const button=document.createElement('button');button.type='button';button.textContent=text;
  button.onclick=()=>{$('prompt').value=text;$('prompt').focus()};
  $('examples').append(button);
}
function plot(scenarios,key){
  const palette=['#0b6f88','#ad3e2e','#246d3a','#78579f'];
  const series=Object.entries(scenarios).map(([name,values])=>[name,values[key]]);
  const metric=scenarios.stress?'cash':'net_mrr';
  const all=series.flatMap(([,s])=>s.path.map(p=>p[metric]));
  const low=Math.min(...all),high=Math.max(...all);
  const y=v=>215-180*(v-low)/(high-low||1);
  const x=(i,n)=>120+645*(n===1?.5:i/(n-1));
  const lines=series.map(([,s],index)=>{
    const points=s.path.map((p,i)=>[x(i,s.path.length),y(p[metric])]);
    return '<polyline fill="none" stroke="'+palette[index]+'" stroke-width="3" points="'+points.map(p=>p.join(',')).join(' ')+'"/>'+points.map(([a,b])=>'<circle r="4" cx="'+a+'" cy="'+b+'" fill="'+palette[index]+'"/>').join('');
  }).join('');
  const labels=[...new Set([low,(high+low)/2,high])].map(v=>'<path d="M110 '+y(v)+'H780" stroke="#d2ccbb"/><text x="102" text-anchor="end" y="'+(y(v)+5)+'">'+money(v)+'</text>').join('');
  $('chart').innerHTML='<b>'+(scenarios.stress?'Projected cash balance':'Projected monthly revenue')+' · '+esc(database.profile.currency)+'</b><svg viewBox="0 0 800 260" role="img" aria-label="Forecasts by scenario">'+labels+lines+series[0][1].path.map((p,i)=>'<text x="'+x(i,series[0][1].path.length)+'" y="246" text-anchor="middle">'+(i+1)*30+'d</text>').join('')+'</svg><div class="scroll"><table><thead><tr><th>Scenario</th><th>'+(scenarios.stress?'Final cash balance':'Final monthly revenue')+'</th><th>Total revenue</th><th>Gross margin</th><th>Cash runs out</th></tr></thead><tbody>'+series.map(([name,s],i)=>'<tr><td style="color:'+palette[i]+'">'+esc(scenarioNames[name])+'</td><td>'+money(s.path.at(-1)[metric])+'</td><td>'+money(s.revenue)+'</td><td>'+(s.margin==null?'—':(100*s.margin).toFixed(1)+'%')+'</td><td>'+(s.cash_exhausted_month?'Month '+s.cash_exhausted_month:'Still funded')+'</td></tr>').join('')+'</tbody></table></div>';
}
const scenarioNames={baseline:'Keep current plan',match:'Match price',annual:'Annual plan',stress:'Stress test'};
function answerBox(headline,reason,action,date){
  return '<div class="answer-box"><h2>'+esc(headline)+'</h2><p>'+esc(reason)+'</p>'+
    '<p class="next"><b>Next step</b>'+esc(action)+'</p><small>Data through '+esc(date)+'</small></div>';
}
function explainAnswer(a,key='p50'){
  const cash=v=>new Intl.NumberFormat(undefined,{style:'currency',currency:database.profile.currency,minimumFractionDigits:0,maximumFractionDigits:2}).format(v);
  const box=(headline,reason,next)=>answerBox(headline,reason,next||a.brief.next_step,a.as_of);
  if(a.sentiment){
    const sample=a.sentiment;
    const n=sample.groups.reduce((total,g)=>total+g.current.n,0);
    const negative=sample.groups.reduce((total,g)=>total+g.current.negative,0);
    const sources=sample.groups.filter(g=>g.current.n).map(g=>g.company+' on '+g.source+' had '+g.current.negative+' negative out of '+g.current.n+'.');
    return box(n?negative+' of '+n+' sampled mentions were negative.':'No mentions found in the last '+sample.days+' days.',
      n?'Over '+sample.days+' days, '+sources.slice(0,3).join(' '):'The available comments are too sparse to judge public opinion.',
      n?'Read the original comments in Market radar before drawing conclusions.':'Check the monitored sources and refresh mentions in Market radar.');
  }
  if(a.scenarios){
    const s=a.scenarios,base=s.baseline[key],months=base.path.length;
    const period=months+(months===1?' month':' months');
    const lead={p10:'Lower estimate',p50:'Median estimate',p90:'Upper estimate'}[key];
    const stress=s.stress?.[key];
    const ranked=Object.entries(s).map(([name,row])=>({name,...row[key]})).sort((x,y)=>y.revenue-x.revenue);
    const best=ranked[0];
    const chosen=stress||best;
    const cashOut=chosen.cash_exhausted_month;
    const balance=cashOut?'Cash runs out in month '+cashOut+'.':'Cash stays positive for '+period+'.';
    const final=chosen.path.at(-1);
    let title,reason;
    if(stress){
      const difference=Math.round((final.cash-base.path.at(-1).cash)*100)/100;
      title=difference?'After '+period+', you’d have '+cash(Math.abs(difference))+(difference<0?' less':' more')+' cash than under your current plan.':'Both plans end with the same cash balance.';
      reason=lead+' with '+money(a.assumptions.ad_multiplier)+'× ad spend and '+money((a.assumptions.churn??database.profile.monthly_churn)*100)+'% monthly churn. '+balance+' No extra sales from ads are assumed.';
    }else{
      const winners=ranked.filter(s=>s.revenue===best.revenue);
      const names={baseline:'Keeping your current plan',annual:'Offering an annual plan',match:'Matching the price'};
      title=winners.length>1?winners.map(w=>scenarioNames[w.name]).join(' and ')+' tie for the most revenue.':
        names[best.name]+' brings in '+cash(best.revenue-ranked[1].revenue)+' more than the next best option over '+period+'.';
      reason=lead+' for '+(winners.length>1?'each leading option':scenarioNames[best.name].toLowerCase())+' is '+cash(best.revenue)+' in total revenue over '+period+'. '+
        (winners.length===1?balance+' ':'')+'The model assumes discounts bring in no extra customers.';
    }
    return box(title,reason,cashOut&&(stress||best.revenue!==ranked[1].revenue)?'Review spending before month '+cashOut+' and check the lower estimate.':stress?'Compare the lower estimate with your cash buffer before increasing spend.':'Test the offer with a small group to see whether more customers stay.');
  }
  const conversion=a.metric==='conversion';
  const fmt=v=>conversion?money(100*v)+'%':cash(v);
  const diff=a.after-a.before;
  const metric=conversion?'Trial conversion':'Monthly recurring revenue';
  const change=diff?(diff>0?' rose from ':' fell from ')+fmt(a.before)+' to '+fmt(a.after):' stayed at '+fmt(a.after);
  const group=diff>0?a.cohorts.at(-1):a.cohorts[0];
  const main=group.change?'The '+group.tier+' tier had the largest '+(group.change<0?'drop':'gain')+', from '+fmt(group.before)+' to '+fmt(group.after)+'. ':'';
  const billing={increased:'Payment failures increased.',unknown:'Payment failure data is missing.', 'no increase':'Payment failures didn’t increase.', 'nearly stable':'The payment failure rate was steady.'}[a.billing.status];
  const event=a.candidate?.event_type?' A '+a.candidate.event_type.replaceAll('_',' ')+' on '+a.candidate.event_date+' may be relevant. Timing alone doesn’t explain the change.':'';
  return box(metric+change+' in seven days.',main+billing+event,a.billing.status==='increased'?'Check failed invoices before changing prices.':diff<0?conversion?'Review where trial users stopped during signup.':'Check cancellations and downgrades in the '+group.tier+' tier.':diff>0?'Check whether the gain continues next week.':'Compare individual tiers for changes that offset one another.');
}
action('question',async()=>{
  const question=$('prompt').value;
  if(!/\b(what if|spend|scenario|forecast|double|simulate)\b|%/i.test(question)&&/\b(customers?|users?|subscribers?|churn)\b/i.test(question)&&/\b(losing|lost|leaving|left|declin\w*|drop\w*|cancel\w*|churn\w*|shrinking)\b/i.test(question)){
    location.assign('/');
    return;
  }
  if(!/\bwhat if\b/i.test(question)&&/\b(competitors?|rivals?)\b/i.test(question)&&/\b(actions?|recently|recent|news|announc\w*|launch\w*|moves?|changes?|changed|updates?|doing)\b/i.test(question)){
    $('answer').replaceChildren();
    $('news-company').value=$('news-category').value='';
    $('news-period').value=question.match(/\b(7|30|90)\s+days?\b/i)?.[1]||'30';
    $('news-period').dispatchEvent(new Event('change'));
    document.querySelector('[data-panel="activity"]').click();
    location.hash='radar';
    return;
  }
  $('answer').textContent='Checking the numbers…';
  let result;
  try{result=await api('saas/ask',{question:$('prompt').value})}
  catch(err){
    $('answer').textContent=err.message;
    if(!database.rows.length)$('answer').append(' Add daily metrics in Business data to analyze revenue.');
    return;
  }
  const {answer,trace}=result;
  if(answer.calibration)$('validation').innerHTML=validation(answer.calibration);
  $('answer').innerHTML='<div id="takeaway">'+explainAnswer(answer)+'</div>'+
    (answer.scenarios?'<label>Forecast <select id="quantile"><option value="p10">Lower estimate</option><option value="p50" selected>Median estimate</option><option value="p90">Upper estimate</option></select></label><div id="chart"></div>':'')+
    (answer.sentiment?'<p><a href="#radar" id="see-mentions">See public comments →</a></p>':'')+
    '<details><summary>Evidence and assumptions</summary>'+
    (answer.assumptions?'<p>Prices drop '+money(answer.assumptions.discount*100)+'% when matching. The annual plan gives '+money(answer.assumptions.annual_discount*100)+'% off on '+money(answer.assumptions.annual_share*100)+'% of starting monthly revenue. The lower, median and upper estimates use the 10th, 50th and 90th percentiles.</p>':'')+
    renderBrief(answer.brief)+renderTrace(trace)+'</details>';
  if(answer.sentiment)$('see-mentions').onclick=()=>document.querySelector('[data-panel="mentions"]').click();
  if(answer.scenarios){
    $('quantile').onchange=()=>{
      const key=$('quantile').value;
      $('takeaway').innerHTML=explainAnswer(answer,key);
      plot(answer.scenarios,key);
    };
    plot(answer.scenarios,'p50');
  }
});
function renderTrace(trace){
  return '<details><summary>Execution trace · '+trace.length+' steps</summary>'+trace.map(t=>'<details><summary>'+esc(t.tool+' · '+t.timestamp)+'</summary>'+json(t.output)+'</details>').join('')+'</details>';
}
function renderBrief(brief){
  if(!brief)return '';
  return '<div class="empty"><b>Analyst · '+esc(brief.engine)+'</b>'+(brief.fallback?'<p>'+esc(brief.fallback)+'</p>':'')+brief.lines.map(r=>'<p>'+esc(r.text)+' <small>['+esc(r.citation)+']</small></p>').join('')+'<p><b>Next step</b> &nbsp;'+esc(brief.next_step)+'</p></div>';
}
function renderFeedback(sample){
  const refresh=sample.refresh.map(s=>esc(s.company)+' · '+esc(s.source)+' · '+esc(s.status)+' · '+dateText(s.checked)).join('<br>');
  $('feedback').innerHTML='<p>'+sample.days+' days through '+esc(sample.end)+' · Scores describe the tone of each comment.</p>'+
    (sample.groups.map(g=>'<b>'+esc(g.company)+' · '+esc(g.source)+'</b><p>'+g.current.n+' mentions · '+g.current.positive+' positive · '+g.current.neutral+' neutral · '+g.current.negative+' negative</p>'+
    '<p>'+(g.delta==null?'Too few mentions to compare periods. At least five are needed in each window.':(g.alert?'Declining tone · ':'')+'Mean score change '+g.delta+' vs. prior '+sample.days+' days')+'</p>'+
    '<details><summary>Review source comments</summary>'+g.examples.map(r=>'<p><a target="_blank" rel="noopener noreferrer" href="'+esc(r.url)+'">'+esc(r.published+' · '+r.label)+' ↗</a><br>'+esc(r.snippet)+'</p>').join('')+'</details>').join('')||'<p>No dated mentions in this window.</p>')+'<p>'+refresh+'</p>';
}
action('refresh-feedback',async()=>{
  const results=await api('saas/sentiment/refresh',{});
  await load(true);
  const failed=results.some(r=>r.status==='failed');
  notice(failed?'A feed was unavailable. Previous mentions are retained.':'Feedback updated.',failed);
});
function validation(report){
  const rows=Object.entries(report);
  if(!rows.length)return '';
  const pct=n=>n==null?'—':(100*n).toFixed(1)+'%';
  return '<details><summary>How accurate were earlier forecasts?</summary><p>Coverage shows how often revenue landed between the lower and upper estimates. The target is 80%. Short histories use the original model.</p><div class="scroll"><table><tr><th>Horizon</th><th>Raw</th><th>Candidate</th><th>Validation days</th><th>Decision</th></tr>'+
  rows.map(([h,v])=>'<tr><td>'+h+' days</td><td>'+pct(v.raw?.coverage)+'</td><td>'+pct(v.adjusted?.coverage)+'</td><td>'+(v.validation_n??'—')+'</td><td>'+esc(v.status.replaceAll('_',' '))+'</td></tr>').join('')+'</table></div></details>';
}
navigate();
const initialPanel=new URLSearchParams(location.search).get('panel');
if(['customer','daily'].includes(initialPanel))document.querySelector('[data-panel="'+initialPanel+'-panel"]').click();
load().catch(err=>notice(err.message,true));
