'use strict';
const el=id=>document.getElementById(id);
if(['#radar','#decisions','#data'].includes(location.hash)) location.replace('/tools'+location.hash);

function add(parent,tag,text=''){
  const node=document.createElement(tag);
  node.textContent=text;
  parent.append(node);
  return node;
}
function cite(parent,label,url){
  if(!url||!url.startsWith('https://')) return parent.append(label);
  const link=add(parent,'a',label+' ↗');
  link.href=url;
  link.rel='noopener noreferrer';
  link.target='_blank';
}
function describe(r){
  const block=add(el('competitors'),'div');
  const p=add(block,'p');
  if(r.description.startsWith(r.name)){
    cite(p,r.name,r.homepage);
    p.append(r.description.slice(r.name.length));
  }else p.append(r.description);
  add(block,'p',({direct:'Direct alternative',suite:'Larger suite',substitute:'Different way to solve the same task'})[r.role]+' · Suggested match').className='note';
  if(r.mentions) add(block,'p','Reviewers mentioned this competitor in their feedback.').className='note';
  const line=add(block,'p');
  if(r.prices.length){
    const [first,...rest]=r.prices;
    line.append(first.text+' ');
    const outside=first.date>current.counts.end||first.date<=current.counts.start;
    cite(line,'Price saved '+first.date+(outside?' · outside this period':''),first.url);
    if(rest.length){
      const details=add(block,'details');
      add(details,'summary','See other saved plans');
      for(const price of rest)add(details,'p',price.text);
    }
  }else if(r.lead){
    line.append('Google Search suggested “'+r.lead.text+'”. ');
    cite(line,'Check this unverified quote',r.lead.url);
  }else line.textContent='No saved price is available for this product.';
  if(r.post){
    const date=r.post.published.slice(0,10);
    const timing=date>current.counts.end?'After this period':date<=current.counts.start?'Before this period':'During this period';
    const story=add(block,'p',timing+' · '+date+' · '+(r.post.source==='github'?'GitHub release':'Google News')+' · ');
    story.className='note';
    cite(story,r.post.title,r.post.url);
  }
}
function explain(data){
  const {counts:c,diagnosis:d,review_evidence:e}=data;
  const list=el('evidence');
  list.replaceChildren();
  const item=text=>add(list,'li',text);
  if(data.sample||data.simulated)item('This example includes synthetic data. Check actual records before acting.');
  if(c.lost!==undefined){
    item(c.start+' to '+c.end+' · '+c.before+' starting accounts + '+c.joined+' new or returning − '+c.lost+' inactive = '+c.after+' active accounts.');
  }else item('The two totals show a net change of '+(c.after-c.before)+'. They do not show how many accounts left.');
  if(d.previous_start){
    const prior=c.joined-d.arrival_delta-(c.lost-d.departure_delta);
    item(d.previous_start+' to '+d.previous_end+' · Net change was '+prior+'. The selected period had a net change of '+(c.after-c.before)+'.');
  }
  if(e.duplicates)item('Skipped '+e.duplicates+' repeated review rows across the import.');
  if(e.total){
    const matched=e.left.reviews+e.stayed.reviews;
    item(matched+' of '+e.total+' reviews matched opening accounts. Counts refer to reviews. One person may write several.');
    const topics=Object.entries(data.topics).sort((a,b)=>b[1]-a[1]);
    if(topics.length)item('Complaint mentions by topic · '+topics.map(([topic,n])=>topic+' ('+n+')').join(', ')+'. A review can mention multiple topics.');
  }
  if(data.rivals.length)item('Only news published after '+c.start+' through '+c.end+' can support a comparison. A similar announcement does not establish a switch.');
  item('The suggested action is a test. Customer movements show what changed, and feedback suggests what to investigate.');
}
function usage(data){
  const node=el('usage'),c=data.collection;
  node.replaceChildren();
  node.hidden=!c;
  if(!c)return;
  const money=n=>c.currency+' '+(n/100).toLocaleString('en-US',{maximumFractionDigits:2});
  const change=c.closing-c.opening;
  const title=change<0?'fell by '+money(-change):change>0?'grew by '+money(change):'held steady';
  add(node,'h3','Monthly recurring revenue '+title);
  add(node,'p','Accounts that left took '+money(c.departed)+' in recurring revenue. New or returning accounts added '+money(c.arrived)+'. Continuing accounts changed by '+money(c.retained_delta)+'.');
  if(c.detail)add(node,'p',c.detail);
  const details=add(node,'details');
  add(details,'summary','Trace product activity and revenue');
  add(details,'p',money(c.opening)+' opening MRR − '+money(c.departed)+' lost + '+money(c.arrived)+' added '+(c.retained_delta<0?'− ':'+ ')+money(Math.abs(c.retained_delta))+' from continuing accounts = '+money(c.closing)+'.');
  const stages=f=>f.visit+' visitors → '+f.signup+' signups → '+f.activated+' activated → '+f.paid+' paid';
  add(details,'p','This period · '+stages(c.funnel));
  if(c.previous_funnel)add(details,'p','Previous period · '+stages(c.previous_funnel));
  add(details,'p','Only people completing the steps in order in the same period count. Feature figures count distinct accounts active at the start.');
  for(const f of c.features)add(details,'p',f.feature+' · '+f.feature_used+' used it · '+f.feature_liked+' explicitly liked it · '+f.feature_error+' encountered an error');
  add(details,'p',(data.sample?'Synthetic export':c.domain)+' · '+c.events+' events this period · '+c.duplicate_events+' duplicate events skipped across the export · Compiled '+new Date(c.collected).toLocaleString()).className='note';
}
function render(data){
  usage(data);
  el('connected').hidden=!data.has_connection||(!data.sample&&!!data.collection);
  el('saved').hidden=!(data.sample||(data.has_manual&&data.collection));
  el('saved').textContent=data.has_manual?'Use saved CSVs':'Exit demo';
  const delta=data.counts.after-data.counts.before;
  el('headline').textContent=delta<0?'Why did the customer count fall?':delta>0?'Your customer base grew':'Your customer count held steady';
  el('restore').hidden=!['simulate','paste'].includes(active.mode);
  el('upload-reviews').hidden=data.sample||!!data.collection;
  el('upload-reviews').textContent=data.has_review_csv?'Replace review CSV':'Add review CSV';
  el('origin').textContent=data.review_source;
  el('origin').className=data.simulated||data.sample?'synthetic':'';
  el('simulate').textContent=data.simulated?'Try another sample':'Simulate reviews';
  el('summary').textContent=data.summary;
  el('movement').textContent=data.diagnosis.detail;
  el('linked').textContent=data.review_evidence.detail;
  el('linked').hidden=!data.review_evidence.detail;
  el('quote').hidden=!data.quotes.length;
  el('quote').textContent='“'+(data.quotes[0]||'')+'”';
  el('reviews').replaceChildren();
  el('details').open=false;
  el('details').hidden=!data.reviews.length;
  for(const r of data.reviews){
    add(el('reviews'),'li',(r.day?r.day+' · ':'')+(r.stars?r.stars+'/5 · ':'')+(r.outcome?'Account '+r.outcome+' · ':'')+(r.text||r.mood+' · '+r.topic));
  }
  el('details').querySelector('summary').textContent='View '+(data.reviews.length===100?'the first 100':'all')+(data.reviews[0]?.text?' reviews':' review labels');
  el('basis').textContent=data.rivals.length?'Only announcements published during this period are shown. Saved prices are for comparison and may have changed.':'';
  el('competitors').replaceChildren();
  data.rivals.forEach(describe);
  if(!data.rivals.length){
    const p=add(el('competitors'),'p',busy(data.status)?'Finding competitors for this product… ':'No competitor offers are available yet. ');
    if(data.status==='demo'){
      p.textContent='This synthetic export has no market sources. No competitor change can be inferred from these records.';
    }else if(data.status==='manual'&&!data.sample){
      const open=add(p,'button','Add your product');
      open.onclick=()=>{edit(true);el('product-fields').open=true;el('name').focus()};
    }else{
      const a=add(p,'a',data.status==='manual'?'Add your product':'Check the watchlist');
      a.href=data.status==='manual'?'/tools#data':'/tools#radar';
    }
  }
  el('lookup').hidden=!data.can_search;
  el('lookup-note').textContent=active.search_prices&&!data.rivals.some(r=>r.lead)?'No usable search citation came back. Missing prices are still unknown.':'';
  el('lead').textContent=data.takeaway;
  el('recommendation').textContent=data.recommendation;
  explain(data);
  el('tailor').hidden=!data.can_tailor||data.tailored;
  el('tailor-note').textContent=data.tailored?'Gemini suggested this experiment.':active.tailor&&data.can_tailor?'Gemini could not provide a suitable test. Showing the local suggestion.':data.can_tailor?'Gemini receives only the issue category and public product information.':'';
  el('story').hidden=false;
}
function edit(open){
  clearTimeout(timer);
  el('inputs').hidden=!open;
  el('edit').setAttribute('aria-expanded',String(open));
  el('edit').textContent=open?'Cancel':current?.sample?'Use my files':'Change files';
  el('story').hidden=el('history').hidden=open;
  el('paste').hidden=true;
  el('status').textContent='';
  if(open){
    el('customers').value=el('review-file').value='';
    const product=current.product;
    el('name').value=product.company||'';
    el('site').value=product.website||'';
    el('description').value=product.product||'';
    el('product-name').textContent=current.company==='Your product'?'Add your product for competitor comparisons':'Comparing '+current.company+' · Edit product';
    el('product-fields').open=!Object.keys(product).length;
    el('saved-history').textContent=hasSaved?'Leave blank to keep saved history.':'';
    el('saved-reviews').textContent=hasSaved&&current.has_review_csv?'New customer history starts a fresh review set.':'';
    el('customers').required=!hasSaved;
    el('preview').hidden=true;
    el('submit').disabled=false;
  }
  window.scrollTo(0,0);
}
const busy=status=>['pending','discovering','sampling','verifying','researching'].includes(status);
let active={},timer,current,hasSaved=false,version=0;
function timeline(data){
  const c=data.counts,points=data.history;
  el('source').textContent=data.sample?(data.collection?'Synthetic product demo':'Sample CSVs'):({csv:'Customer CSV',ledger:'Subscription CSV',business:'Daily metrics',connected:'Connected export'})[c.source];
  el('source').className=data.sample?'synthetic':'';
  el('period-label').hidden=points.length<3;
  el('period').replaceChildren();
  let worst=null;
  for(let i=1;i<points.length;i++){
    const a=points[i-1],b=points[i],drop=a.active-b.active;
    el('period').add(new Option(a.day+' → '+b.day,b.day,false,b.day===c.end));
    if(drop>0&&(!worst||drop>worst.drop))worst={drop,a,b};
  }
  const tip=points.length>2?(worst?(worst.b.day===c.end?'This was the largest drop in the file.':'The largest drop was '+worst.drop.toLocaleString()+' between '+worst.a.day+' and '+worst.b.day+'.'):'No drop appeared between consecutive snapshots.'):'';
  el('trend').textContent=[tip,c.lost!==undefined?'This assumes complete snapshots. Missing accounts count as departures.':''].filter(Boolean).join(' ');
  el('largest').hidden=!worst||worst.b.day===c.end;
  el('largest').onclick=()=>{el('period').value=worst.b.day;el('period').onchange()};
}
async function response(res){
  const result=await res.json();
  if(!res.ok)throw Error(typeof result.detail==='string'?result.detail:'Check the product details and CSV format.');
  return result;
}
async function analyze(input,retry=0){
  clearTimeout(timer);
  const seq=++version;
  el('status').className='';
  el('status').textContent=input.search_prices?'Looking for cited prices on Google Search…':retry?'':'Reading your customer history…';
  if(input.tailor)el('tailor-note').textContent='Developing a test for this product…';
  for(const b of document.querySelectorAll('button,#period'))b.disabled=true;
  try{
    const result=await response(await fetch('/api/analysis/retention',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(input)}));
    if(seq!==version)return;
    active=input;
    current=result;
    const ready=result.counts.after!=null;
    hasSaved=ready&&!result.sample&&!result.collection;
    el('edit').hidden=!ready;
    el('company').textContent=result.company==='Your product'?'Customer retention':result.company;
    el('balance').textContent=result.customer_text;
    el('status').textContent='';
    if(!ready){
      el('headline').textContent='Track customer changes';
      edit(true);
      return;
    }
    render(result);
    timeline(result);
    if(!retry)edit(false);
    if(busy(result.status)&&retry<12&&!input.search_prices&&!input.tailor)timer=setTimeout(()=>analyze(input,retry+1),5000);
  }catch(e){
    if(input.tailor)el('tailor-note').textContent='Gemini could not provide a suitable test.';
    el('status').className='error';
    el('status').textContent=e.message;
    if(current?.counts.end)el('period').value=current.counts.end;
  }finally{
    if(seq===version)for(const b of document.querySelectorAll('button,#period'))b.disabled=false;
  }
}
function uploads(){
  const form=new FormData();
  const customers=el('customers').files[0],reviews=el('review-file').files[0];
  if(customers)form.append('customers',customers);
  if(reviews)form.append('reviews',reviews);
  return form;
}
function previewNote(text,error=false){
  el('preview').hidden=false;
  el('preview').className=error?'error':'';
  el('preview').textContent=text;
}
async function preview(){
  const seq=++version;
  if(!el('customers').files.length&&!hasSaved){
    el('preview').hidden=true;
    el('submit').disabled=false;
    return;
  }
  el('submit').disabled=true;
  previewNote('Checking files…');
  try{
    const data=await response(await fetch('/api/analysis/retention/import?preview=true',{method:'POST',body:uploads()}));
    if(seq!==version)return;
    const c=data.counts;
    const feedback=data.reviews?(data.dated?data.matched+' of '+data.reviews+' reviews fall in this period.':data.reviews+' undated reviews will be included.'):'We’ll check for saved feedback in this period.';
    const checks=[data.duplicates?data.duplicates+' duplicate reviews skipped.':'',data.linked?data.linked+' reviews matched to account history across all periods.':''].filter(Boolean).join(' ');
    previewNote((data.snapshots?data.snapshots+' snapshots. ':'')+c.before.toLocaleString()+' customers on '+c.start+' and '+c.after.toLocaleString()+' on '+c.end+'. '+feedback+' '+checks);
    el('submit').disabled=false;
  }catch(e){if(seq===version)previewNote(e.message,true)}
}
el('customers').onchange=el('review-file').onchange=preview;
el('edit').onclick=()=>{version++;edit(el('inputs').hidden)};
el('sample').onclick=()=>analyze({source:'sample'});
el('flow-demo').onclick=()=>analyze({source:'pipeline_demo'});
el('connected').onclick=()=>analyze({source:'connected'});
el('saved').onclick=()=>analyze({});
el('upload-reviews').onclick=()=>{edit(true);el('review-file').focus()};
el('period').onchange=()=>analyze({...active,end:el('period').value,search_prices:false,tailor:false});
el('paste-button').onclick=()=>{clearTimeout(timer);el('paste').hidden=false;el('comments').focus()};
el('cancel-paste').onclick=()=>{el('paste').hidden=true};
el('paste').onsubmit=e=>{
  e.preventDefault();
  analyze({...active,mode:'paste',reviews:el('comments').value,search_prices:false,tailor:false});
};
el('simulate').onclick=()=>analyze({...active,mode:'simulate',seed:(active.seed||0)+1,reviews:'',search_prices:false,tailor:false});
el('restore').onclick=()=>analyze({...active,mode:'auto',reviews:'',search_prices:false,tailor:false});
el('lookup').onclick=()=>analyze({...active,search_prices:true,tailor:false});
el('tailor').onclick=()=>analyze({...active,search_prices:false,tailor:true});
el('inputs').onsubmit=async e=>{
  e.preventDefault();
  const form=uploads(),p=current.product;
  const product={company:el('name').value.trim(),website:el('site').value.trim(),product:el('description').value.trim()};
  if(Object.keys(product).some(k=>product[k]!== (p[k]||''))){
    product.segments=product.company===p.company?(p.customer_segments||[]):[];
    form.append('product',JSON.stringify(product));
  }
  const controls=el('inputs').querySelectorAll('button,input,textarea');
  for(const node of controls)node.disabled=true;
  el('edit').disabled=true;
  previewNote('Saving validated files…');
  try{
    await response(await fetch('/api/analysis/retention/import',{method:'POST',body:form}));
    el('preview').hidden=true;
    await analyze({});
  }catch(e){previewNote(e.message,true)}
  finally{
    for(const node of controls)node.disabled=false;
    el('edit').disabled=false;
  }
};
analyze(new URLSearchParams(location.search).get('demo')==='flow'?{source:'pipeline_demo'}:{});
