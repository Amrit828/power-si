(() => {
  const el = id => document.getElementById(id);
  let report, view='why', revision=0, run=0, timer, source, initialized=false, hadMetrics=false, dirty=true;
  const strategies={hold_price:'Hold price',match_rival:'Match rival',annual_offer:'Annual offer'};
  const amount=(v,sign=false)=>{
    if(v==null)return '—';
    const f=new Intl.NumberFormat(undefined,{style:'currency',currency:report.currency,minimumFractionDigits:v%100?2:0,maximumFractionDigits:2});
    return (sign&&v>0?'+':'')+f.format(v/100);
  };
  const options=(items,selected)=>items.map(i=>'<option '+(i===selected?'selected':'')+' value="'+esc(i)+'">'+esc(i)+'</option>').join('');
  const table=(head,rows)=>'<div class="scroll"><table><thead><tr>'+head.map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(c=>'<td>'+c+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
  const delta=v=>'<span class="'+(v<0?'decline':v>0?'gain':'')+'">'+amount(v,true)+'</span>';
  function timeline(d){
    const max=Math.max(1,...d.history.map(p=>p.mrr));
    const x=i=>26+628*i/(d.history.length-1);
    const y=p=>151-126*p.mrr/max;
    const line=d.history.map((p,i)=>x(i)+','+y(p)).join(' ');
    const selected=d.history.map((p,i)=>({p,i})).filter(({p})=>p.day===d.start||p.day===d.end);
    return '<svg class="trend" role="img" aria-label="Monthly recurring revenue by snapshot. See history below for all values." viewBox="0 0 680 190">'+
      [25,88,151].map(v=>'<path d="M26 '+v+'H654" stroke="var(--line)"/>').join('')+
      '<polygon points="26,151 '+line+' 654,151" fill="var(--accent-soft)"/><polyline points="'+line+'" stroke="var(--accent-text)" stroke-width="3" fill="none"/>'+
      selected.map(({p,i})=>'<circle cx="'+x(i)+'" cy="'+y(p)+'" r="5" fill="var(--accent-text)"><title>'+p.day+' · '+amount(p.mrr)+'</title></circle>').join('')+
      '<text x="26" y="180">'+d.history[0].day+'</text><text x="654" y="180" text-anchor="end">'+d.history.at(-1).day+'</text></svg>';
  }
  function feedback(d){
    const [a,b]=d.reviews;
    const render=w=>'<div><span>'+w.start+' to '+w.end+'</span><b>'+(w.total?w.negative+' of '+w.total+' negative · '+w.negative_pct+'%':'No reviews')+'</b>'+
       Object.entries(w.topics).map(([topic,n])=>'<small>'+esc(topic)+' · '+n+'</small>').join('')+'</div>';
    return '<h2>Customer feedback</h2>'+(a.total||b.total?'<div class="review-grid">'+render(a)+render(b)+'</div>':'<p>No reviews for these dates.</p>')+
      '<small>Based on ratings and keywords. Reviews alone can’t explain a cancellation.</small>'+
      ([...a.reviews,...b.reviews].length?'<details><summary>Read recent reviews</summary>'+[...b.reviews,...a.reviews].map(r=>'<p><b>'+r.day+' · '+(r.stars?r.stars+'/5 · ':'')+esc(r.mood)+' · '+esc(r.topic)+'</b><br>'+esc(r.text)+'</p>').join('')+'</details>':'')+
      '<details id="add-feedback"><summary>Add a review to this dataset</summary><form id="review-form"><div class="grid"><label>Date<input name="day" type="date" min="'+a.start+'" max="'+d.end+'" value="'+d.end+'" required></label><label>Rating<select name="stars">'+[1,2,3,4,5].map(n=>'<option value="'+n+'">'+n+' / 5</option>').join('')+'</select></label></div><label>Customer comment<textarea name="body" minlength="2" maxlength="1000" required></textarea></label><button>Save and recheck</button></form></details>';
  }
  function showWhy(d){
    const diff=d.now.mrr-d.prior.mrr;
    const loss=d.bridge?-d.bridge.canceled:null;
    const canceled=d.accounts.filter(r=>r.movement==='canceled').length;
    const pct=d.prior.mrr?money(Math.abs(100*diff/d.prior.mrr)):'';
    const change=diff?(diff>0?'rose ':'fell ')+amount(Math.abs(diff))+(pct&&pct!=='0'?' ('+pct+'%)':''):'held steady';
    const first=d.groups[0],last=d.groups.at(-1);
    const group=diff>0?last:first;
    const segmentChange=group.after-group.before;
    const lead=loss&&diff<0&&loss===-diff&&!d.bridge.joined&&!d.bridge.expanded&&!d.bridge.contracted;
    const displayName=name=>esc(name.charAt(0).toUpperCase()+name.slice(1));
    const accountText=canceled===1?'1 account canceled':canceled+' accounts canceled';
    const movement=lead?accountText+'. '+(first.churn_mrr?displayName(first.name)+' accounted for '+amount(first.churn_mrr)+' of the loss.':''):
      segmentChange?displayName(group.name)+' had the largest '+(segmentChange<0?'drop':'gain')+', '+amount(Math.abs(segmentChange))+'.':'Revenue was unchanged in every group.';
    const recent=d.reviews[1];
    const topic=Object.keys(recent.topics)[0];
    const clue=d.billing&&d.billing[1]>d.billing[0]?'Failed payments rose from '+d.billing[0]+' to '+d.billing[1]+'.':
      d.focus==='mixed'?'Several complaints were equally common.':
      topic?recent.topics[topic]+' of '+recent.negative+' negative reviews mentioned '+esc(topic)+'.':'';
    const action=d.focus?esc(d.action):diff>0?'Check whether new customers or upgrades drove the increase.':
      diff<0?(d.bridge?esc(d.action):'Compare customer records to see who left or paid less.'):'Check for gains and losses that canceled each other out.';
    const movements=d.bridge?table(['Monthly revenue','Amount'],[['At the start',amount(d.prior.mrr)],['New or returning',delta(d.bridge.joined)],['Upgrades',delta(d.bridge.expanded)],['Downgrades',delta(d.bridge.contracted)],['Cancellations',delta(d.bridge.canceled)],['At the end',amount(d.now.mrr)]]):'<p>Tier totals alone can’t show which accounts left. <a href="#data">Import a subscription ledger</a> to see individual changes.</p>';
    const context=d.events.map(e=>{
      const title=esc(e.day+' · '+e.kind.replaceAll('_',' ')+' · '+e.tier);
      return '<p><b>'+title+'</b><br>'+(/^https:\/\//.test(e.source)?'<a href="'+esc(e.source)+'" target="_blank" rel="noopener noreferrer">'+esc(e.source)+' ↗</a>':esc(e.source))+'</p>';
    }).join('');
    const count=d.prior.active!=null&&d.now.active!=null?d.prior.active+' → '+d.now.active+' accounts':'';
    el('analysis-why').innerHTML='<div class="finding analysis-stats"><div><h2>Monthly recurring revenue '+change+'.</h2>'+
      '<p>'+movement+' '+clue+'</p><p class="next"><b>Check next</b> '+action+'</p>'+
      '<button id="to-offers">Compare offers →</button></div>'+
      '<div class="history"><b>'+amount(d.prior.mrr)+' → '+amount(d.now.mrr)+'</b><small>'+count+'</small>'+timeline(d)+'</div></div>'+
      '<div class="analysis-split"><div><h2>Revenue by '+(d.tier?'tier':'segment')+'</h2>'+
      table([d.tier?'Tier':'Segment','Before','After','Change'],d.groups.map(g=>[displayName(g.name),amount(g.before),amount(g.after),delta(g.after-g.before)]))+
      (d.accounts.length?'<details><summary>Account ledger · '+d.accounts.length+' accounts</summary><label>Show <select id="movement"><option value="">All movements</option>'+options(['canceled','joined','expanded','contracted','unchanged','at risk'])+'</select></label><div id="account-table"></div></details>':'')+
      '<details><summary>How revenue changed</summary>'+movements+'</details>'+
      '<details><summary>Revenue history · '+d.history.length+' dates</summary>'+table(['Date','Active','Monthly revenue'],d.history.map(r=>[r.day,r.active??'—',amount(r.mrr)]))+'</details></div>'+
      '<div>'+feedback(d)+
      '<details><summary>Payments and market events</summary><p>'+(d.billing?'Failed payments went from '+d.billing[0]+' to '+d.billing[1]+'.':'No payment counts to compare.')+'</p>'+(context||'<p>No linked events during these dates.</p>')+(context?'<p>Events around the same time are clues. They can’t prove why revenue changed.</p>':'')+'</details></div></div>'+
      (d.stress.limit?'<div class="stress-preview"><div><label for="extra">What if more customers cancel?</label><input type="range" min="0" max="'+d.stress.limit+'" value="0" id="extra"><small>'+(d.tier?'Uses the selected tier’s list price.':'Uses flagged accounts in ID order. Your records stay unchanged.')+'</small></div><div id="extra-result" aria-live="polite"></div></div>':'');
    if(el('movement')){
      el('movement').onchange=()=>{
        const filter=el('movement').value;
        const rows=d.accounts.filter(r=>!filter||(filter==='at risk'?r.risk:r.movement===filter));
        el('account-table').innerHTML=table(['ID','Segment','Opening','Closing','Status'],rows.slice(0,250).map(r=>[esc(r.id),esc(r.segment),amount(r.before),amount(r.after),r.movement+(r.risk?' · at risk':'')]))+(rows.length>250?'<p>Showing the first 250 of '+rows.length+' matching accounts.</p>':'');
      };
      el('movement').onchange();
    }
    el('review-form').onsubmit=async e=>{
      e.preventDefault();
      const form=e.currentTarget;
      const data=Object.fromEntries(new FormData(form));data.stars=+data.stars;
      form.querySelector('button').disabled=true;
      try{await api('analysis/reviews',{...data,source});await refresh(true)}
      catch(err){form.querySelector('button').disabled=false;el('analysis-error').textContent=err.message}
    };
    el('to-offers').onclick=()=>{switchView('if');el('analysis-tabs').scrollIntoView({block:'start'})};
    if(!d.stress.limit)return;
    const risks=d.accounts.filter(r=>r.risk);
    el('extra').oninput=()=>{
      const count=+el('extra').value;
      const lost=d.tier?Math.round(d.defaults.price*100)*count:risks.slice(0,count).reduce((v,r)=>v+r.after,0);
      el('extra-result').innerHTML='<b>'+count+' more cancellations → '+amount(d.now.mrr-lost)+'/month</b><br><small>'+amount(lost)+' less each month</small>';
    };
    el('extra').oninput();
  }

  const labels={customers:'Total accounts',at_risk:'At risk',price:'Your price / month',rival:'Rival price / month',hold:'Stay at your price',match:'Stay if you match',annual:'Sign up annually',monthly:'Stay monthly',discount:'Annual discount (%)'};
  function showIf(d){
    const prices=d.benchmarks.filter(p=>p.currency===d.currency&&/mo(nth)?\b/i.test(p.terms));
    const basis=d.tier?'Targeting '+esc(d.tier)+' only. Set the at-risk count and retention assumptions.':d.source==='ledger'?'The default targets the most common monthly rate among flagged accounts. Other revenue stays fixed.':'These are illustrative assumptions. Choosing a live reference changes only the rival price.';
    const formField=key=>'<label>'+labels[key]+'<input type="number" min="0" step="'+(['price','rival'].includes(key)?'0.01':'1')+'" name="'+key+'" required '+(key==='discount'?'max="100"':'')+' value="'+d.defaults[key]+'"></label>';
    const setup=!d.defaults.at_risk||d.target_count==null;
    el('analysis-if').innerHTML='<div class="comparison"><div aria-live="polite" id="offer-results"></div>'+
      '<div class="adjust"><form id="offer-question"><label for="offer-text">Try a change</label><div class="row"><input type="text" id="offer-text" required maxlength="600" placeholder="What if 7 sign up annually?"><button>Apply</button></div><small id="offer-note" role="status">The analyst may receive your question. Omit private details.</small></form>'+
      '<form id="offer-form"><div class="grid">'+['annual','discount','monthly','rival'].map(formField).join('')+'</div>'+
      (prices.length?'<label>Use a saved price from Market radar<select id="price-source"><option value="">Enter my own price</option>'+prices.map((p,i)=>'<option value="'+i+'">'+esc(p.name+' · '+p.plan+' · '+amount(p.amount*100)+' '+p.terms+' · '+p.billing)+'</option>').join('')+'</select></label><p id="price-evidence"></p>':'')+
      '<details id="advanced" '+(setup?'open':'')+'><summary>Customers, prices and retention</summary><p>'+basis+' Prices in '+esc(d.currency)+'.</p>'+
      '<div class="grid">'+['customers','at_risk','price','hold','match'].map(formField).join('')+'</div>'+
      '<label class="fixed"><input type="checkbox" id="fixed-mrr" '+(d.target_count==null?'':'checked')+'> Keep starting monthly revenue at '+amount(d.target_mrr)+'</label></details>'+
      '<div class="row"><button>Compare offers</button><button type="reset">Reset</button></div></form></div></div>';
    const form=el('offer-form');
    function showResult(){
      if(form.isConnected&&window.matchMedia('(max-width:860px)').matches)el('offer-results').scrollIntoView({block:'start'});
    }
    el('offer-question').onsubmit=async e=>{
      e.preventDefault();
      if(!form.reportValidity())return;
      const button=e.currentTarget.querySelector('button'),note=el('offer-note');
      const original=JSON.stringify(readInputs(form));
      button.disabled=true;note.textContent='Checking the request…';
      try{
        const answer=await api('analysis/interpret',{question:el('offer-text').value,assumptions:readInputs(form)});
        if(!form.isConnected||JSON.stringify(readInputs(form))!==original){note.textContent='Inputs changed. Apply again to use the current numbers.';return}
        for(const [key,value] of Object.entries(answer.changes))form.elements[key].value=value;
        if('rival' in answer.changes&&el('price-source')){el('price-source').value='';el('price-evidence').textContent=''}
        note.textContent=Object.entries(answer.changes).map(([k,v])=>labels[k]+' → '+v).join(' · ')+' · '+answer.engine;
        clearTimeout(timer);await compare(answer.comparison);showResult();
      }catch(err){note.textContent=err.message}
      finally{button.disabled=false}
    };
    if(el('price-source')){
      el('price-source').onchange=()=>{
        const index=el('price-source').value,p=prices[index];
        el('price-evidence').innerHTML=p?esc(p.billing)+' · '+esc(p.terms)+' · <a target="_blank" rel="noopener noreferrer" href="'+esc(p.url)+'">Checked '+dateText(p.checked)+' ↗</a>. Confirm the billing cycle, currency and unit match your plan.':'';
        form.elements.rival.value=p?p.amount:d.defaults.rival;
        schedule();
      };
      form.elements.rival.oninput=()=>{el('price-source').value='';el('price-evidence').textContent=''};
    }
    function schedule(){
      clearTimeout(timer);run++;
      el('offer-results').setAttribute('aria-busy','true');
      timer=setTimeout(compare,180);
    }
    form.oninput=e=>{
      if(e.target.name==='customers'||e.target.name==='price')el('fixed-mrr').checked=false;
      schedule();
    };
    form.onsubmit=async e=>{e.preventDefault();clearTimeout(timer);await compare();showResult()};
    form.onreset=()=>{if(el('price-evidence'))el('price-evidence').textContent='';el('offer-text').value='';el('offer-note').textContent='Original assumptions restored.';schedule()};
    if(d.target_count==null){form.elements.customers.value=''}
    compare();
  }
  function readInputs(form){
    const payload=Object.fromEntries(Array.from(new FormData(form),([k,v])=>[k,Number(v)]));
    if(el('fixed-mrr').checked)payload.starting_mrr=report.target_mrr/100;
    payload.currency=report.currency;
    return payload;
  }
  async function compare(precomputed){
    const form=el('offer-form');
    if(!form)return;
    const token=++run;
    const output=el('offer-results');
    output.removeAttribute('aria-busy');
    if(!form.checkValidity()){
      const field=form.querySelector(':invalid');
      if(field.closest('details'))el('advanced').open=true;
      output.textContent='Check “'+labels[field.name]+'”. '+field.validationMessage;
      return;
    }
    const payload=readInputs(form);
    if(!payload.at_risk||payload.at_risk>payload.customers||Math.max(payload.hold,payload.match,payload.annual+payload.monthly)>payload.at_risk){
      el('advanced').open=true;
      output.textContent=!payload.at_risk?'Enter how many customers are at risk and estimate how many would stay under each offer.':
        payload.at_risk>payload.customers?'At-risk customers can’t exceed the total number of accounts.':
        payload.annual+payload.monthly>payload.at_risk?'You have '+payload.at_risk+' at-risk customers. Annual signups and customers staying monthly must fit within that group.':
        'Each option can keep at most '+payload.at_risk+' at-risk customers.';
      return;
    }
    try{
      const r=precomputed||await api('analysis/compare',payload);
      if(token!==run)return;
      const top=names=>names.map(n=>strategies[n]).join(' and ');
      const [winner,second]=[...r.options].sort((a,b)=>b.mrr-a.mrr);
      const allTie=r.mrr_leaders.length===3;
      const label={annual_offer:'The annual plan',hold_price:'Keeping your price',match_rival:'Matching the rival'};
      const headline=allTie?'All three options bring in the same monthly revenue.':
        r.gap?label[winner.strategy]+' brings in '+amount(r.gap)+' more per month than '+label[second.strategy].toLowerCase()+'.':
        top(r.mrr_leaders)+' tie at '+amount(winner.mrr)+' a month.';
      const threshold=r.annual_min==null?'The annual plan can’t beat both alternatives with this many customers staying monthly.':
        r.annual_min?'You need at least '+r.annual_min+(r.annual_min===1?' annual signup':' annual signups')+' to beat both alternatives.':'The customers staying monthly already put this offer ahead.';
      const monthCash=Math.max(...r.options.map(o=>o.cash));
      const cash=r.cash_leaders.length===3?'All three collect '+amount(monthCash)+' next month.':
        r.cash_leaders.length===2?top(r.cash_leaders)+' collect the most cash next month, '+amount(monthCash)+'.':
        label[r.cash_leaders[0]]+' collects the most cash next month, '+amount(monthCash)+'.';
      output.innerHTML='<div class="answer-box"><h2 class="offer-lead">'+headline+'</h2>'+
        '<p>'+cash+(payload.annual?' Annual customers pay for 12 months upfront.':'')+'</p>'+
        '<p class="next"><b>What matters</b> '+threshold+' This assumes '+payload.monthly+' stay monthly.</p></div>'+
        '<div class="compare-table">'+table(['Next month','Monthly revenue','Cash collected'],r.options.map(o=>[strategies[o.strategy],r.mrr_leaders.includes(o.strategy)?'<b>'+amount(o.mrr)+'</b>':amount(o.mrr),amount(o.cash)]))+'</div>'+
        '<details><summary>Customers and calculations</summary>'+
        table(['Offer','Retained','Lost','Monthly change vs. hold'],r.options.map(o=>[strategies[o.strategy],o.retained,o.lost,delta(o.delta)]))+
        '<p>'+(r.match_min==null?'Matching can’t beat both alternatives with this group.':'Matching needs at least '+r.match_min+' at-risk customers to stay to beat both alternatives.')+' Each threshold keeps the other assumptions fixed.</p>'+
        '<p>Starting monthly revenue is '+amount(r.starting)+'. '+amount(r.fixed)+' stays unchanged. Each annual invoice collects '+amount(r.invoice)+' upfront and counts toward revenue over 12 months. Assumes full payment, no new sales and no costs.</p></details>';
    }catch(err){if(token===run)output.textContent=err.message}
  }

  function switchView(next){
    view=next;
    document.querySelectorAll('#analysis-tabs button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.view===view)));
    el('analysis-work').hidden=view==='ask';el('analysis-ask').hidden=view!=='ask';
    el('analysis-source').parentElement.hidden=view==='ask';
    el('analysis-why').hidden=view!=='why';el('analysis-if').hidden=view!=='if';
  }
  async function refresh(keep=false){
    dirty=false;
    const token=++revision;
    const q={source};
    if(keep&&report){
      q.start=el('analysis-from').value;q.end=el('analysis-to').value;
      if(report.tier)q.tier=el('analysis-tier').value;
    }
    el('analysis-error').textContent='';
    try{
      const d=await api('analysis/diagnose',q);
      if(token!==revision)return;
      report=d;
      const dates=d.history.map(p=>p.day);
      el('analysis-from').innerHTML=options(dates.filter(day=>day<d.end),d.start);
      el('analysis-to').innerHTML=options(dates.filter(day=>day>d.start),d.end);
      el('tier-wrapper').hidden=!d.tier;el('analysis-tier').innerHTML=options(d.tiers,d.tier);
      el('provenance').innerHTML=d.source==='example'?'Sample figures · <a href="#data">Use your own data</a>':esc(d.currency)+' · '+(d.source==='business'?'All tiers':'Imported accounts');
      el('analysis-controls').hidden=false;
      showWhy(d);showIf(d);
    }catch(err){
      if(token!==revision)return;
      el('analysis-error').textContent=err.message;
      if(!keep)el('analysis-controls').hidden=true;
      el('analysis-why').innerHTML=el('analysis-if').innerHTML='<p><a href="#data">Manage business data →</a></p>';
    }
  }
  window.updateAnalysis=db=>{
    if(!initialized){
      window.addEventListener('hashchange',()=>{if(!el('decisions').hidden&&dirty)refresh()});
      el('analysis-source').onchange=e=>{source=e.target.value;refresh()};
      for(const id of ['analysis-from','analysis-to','analysis-tier'])el(id).onchange=()=>refresh(true);
      document.querySelectorAll('#analysis-tabs button').forEach(b=>b.onclick=()=>switchView(b.dataset.view));
      action('ledger-upload',async()=>{
        const code=el('ledger-currency').value;
        const result=await api('analysis/ledger?currency='+encodeURIComponent(code),new FormData(el('ledger-upload')));
        source='ledger';switchView('why');await load();location.hash='decisions';notice(result.rows+' subscription rows imported.');
      });
      initialized=true;
    }
    el('ledger-note').textContent=db.has_ledger?'Importing replaces the active ledger. Daily metrics stay separate.':db.legacy_ledger?'An older ledger has no verified company. Import its CSV again under the correct product to use it.':'This stays separate from daily metrics.';
    if(!source||db.rows.length&&!hadMetrics||source==='ledger'&&!db.has_ledger){
      const preferLedger=!source&&new URLSearchParams(location.search).get('source')==='ledger';
      source=preferLedger&&db.has_ledger?'ledger':db.rows.length?'business':db.has_ledger?'ledger':'example';
    }
    hadMetrics=!!db.rows.length;
    el('analysis-source').value=source;
    dirty=true;
    if(!el('decisions').hidden)refresh();
  };
})();
