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
  if(r.mentions) add(block,'p','Reviewers mentioned this competitor in their feedback.').className='note';
  const line=add(block,'p');
  if(r.prices.length){
    const [first,...rest]=r.prices;
    line.append(first.text+' ');
    cite(line,'Price saved '+first.date,first.url);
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
    const story=add(block,'p',timing+' · '+date+' · ');
    story.className='note';
    cite(story,r.post.title,r.post.url);
  }
}
function render(data){
  const delta=data.counts.after-data.counts.before;
  el('headline').textContent=delta<0?'Why did the customer count fall?':delta>0?'Your customer base grew':'Your customer count held steady';
  el('restore').hidden=!['simulate','paste'].includes(active.mode);
  el('upload-reviews').hidden=data.sample;
  el('upload-reviews').textContent=data.has_review_csv?'Replace review CSV':'Add review CSV';
  el('origin').textContent=data.review_source;
  el('origin').className=data.simulated||data.sample?'synthetic':'';
  el('simulate').textContent=data.simulated?'Try another sample':'Simulate reviews';
  el('summary').textContent=data.summary;
  el('quote').hidden=!data.quotes.length;
  el('quote').textContent='“'+(data.quotes[0]||'')+'”';
  el('reviews').replaceChildren();
  el('details').open=false;
  el('details').hidden=!data.reviews.length;
  for(const r of data.reviews){
    add(el('reviews'),'li',(r.day?r.day+' · ':'')+(r.stars?r.stars+'/5 · ':'')+(r.text||r.mood+' · '+r.topic));
  }
  el('details').querySelector('summary').textContent='View '+(data.reviews.length===100?'the first 100':'all')+(data.reviews[0]?.text?' reviews':' review labels');
  el('basis').textContent=data.rivals.length?'Market radar shows saved offers. Prices may have been different during the selected period, and some features may cost extra.':'';
  el('competitors').replaceChildren();
  data.rivals.forEach(describe);
  if(!data.rivals.length){
    const p=add(el('competitors'),'p',busy(data.status)?'Finding competitors for this product… ':'No competitor offers are available yet. ');
    if(data.status==='manual'&&!data.sample){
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
  el('tailor').hidden=!data.can_tailor||data.tailored;
  el('tailor-note').textContent=data.tailored?'Gemini suggested this experiment.':active.tailor?'Gemini could not provide a suitable test. Showing the local suggestion.':data.can_tailor?'Gemini receives only the issue category and public product information.':'';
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
  el('source').textContent=data.sample?'Sample CSVs':({csv:'Customer CSV',ledger:'Subscription CSV',business:'Daily metrics'})[c.source];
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
  el('trend').textContent=[tip,c.source==='csv'&&c.lost===undefined?'Totals show the net change. Account snapshots can also show how many left and joined.':''].filter(Boolean).join(' ');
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
    hasSaved=ready&&!result.sample;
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
    previewNote((data.snapshots?data.snapshots+' snapshots. ':'')+c.before.toLocaleString()+' customers on '+c.start+' and '+c.after.toLocaleString()+' on '+c.end+'. '+feedback);
    el('submit').disabled=false;
  }catch(e){if(seq===version)previewNote(e.message,true)}
}
el('customers').onchange=el('review-file').onchange=preview;
el('edit').onclick=()=>{version++;edit(el('inputs').hidden)};
el('sample').onclick=()=>analyze({source:'sample'});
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
analyze({});
