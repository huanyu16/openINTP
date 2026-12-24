'use strict';
const $=id=>document.getElementById(id);
const el=(tag,cls='',text)=>{
 const node=document.createElement(tag);
 if(cls)node.className=cls;
 if(text!==undefined)node.textContent=text;
 return node;
};
const box=(cls,...nodes)=>{const node=el('div',cls);node.append(...nodes.filter(Boolean));return node};
const svgNS='http://www.w3.org/2000/svg';
function icon(name){
 const node=document.createElementNS(svgNS,'svg'),use=document.createElementNS(svgNS,'use');
 node.setAttribute('class','i');node.setAttribute('aria-hidden','true');
 use.setAttribute('href','#i-'+name);node.append(use);return node;
}
function btn(op,title,symbol='',cls='subtle',id){
 const node=el('button',cls,title);node.type='button';node.dataset.op=op;
 if(id!=null)node.dataset.id=id;
 if(symbol)node.prepend(icon(symbol));
 return node;
}
const states={waiting:'等待线索',review:'待复核',paused:'已暂停',closed:'已归档'};
const verdicts={pending:'待判断',useful:'有启发',irrelevant:'无关',supports1:'支持 A',supports2:'支持 B',inconclusive:'证据不足'};
const origin={user:'我提出的',auto:'自动提出',branch:'派生问题',benchmark:'盲测回放'};
const modes={standby:'本机模型待命',ready:'本机模型就绪',loading:'模型加载中',busy:'正在分析',offline:'模型离线'};
const space='personal';
let tab='research',selected={questions:null,events:null,research:null};
let state=null,lastState='',busy=false,seq=0,dialog=null,toastTimer;
let guide=null,guideDraft='',checkedWelcome=false,requestedThread=null;
const drafts=new Map();
const records=(t,source=state)=>t==='research'?source?.research?.threads||[]:source?.[t]||[];
const shortId=id=>String(id).padStart(3,'0');
function when(value,long=false){
 const date=new Date(value);
 if(!value||Number.isNaN(+date))return '';
 return (long?date.getFullYear()+'年':'')+(date.getMonth()+1)+'月'+date.getDate()+'日'+(long?' '+date.toTimeString().slice(0,5):'');
}
function notify(s){
 clearTimeout(toastTimer);$('toast').textContent=s;$('toast').hidden=false;
 toastTimer=setTimeout(()=>$('toast').hidden=true,3900);
}
function warn(el,t){el.textContent=t||'';el.hidden=!t}
async function native(op,data={}){
 const app=window.webkit?.messageHandlers?.app;
 if(!app)throw Error('请从 openINTP 应用打开研究手记。');
 const reply=await app.postMessage({op,...data});
 if(reply?.error)throw Error(reply.error);
 return reply;
}
async function nativeUtility(op,params={}){
 try{
  const r=await native(op,params);
  if(r?.message)notify(r.message);
 }catch(e){notify(e.message)}
}
async function refresh(force=false){
 if(busy&&!force)return;
 const n=++seq;
 try{
  const data=await native('state',{space});
  if(n!==seq||data.space!==space)return;
  warn($('connection'),'');
  const s=JSON.stringify(data);if(lastState===s&&!force)return;
  const old=state;state=data;render(old,force);lastState=s;
  if(!checkedWelcome){
   checkedWelcome=true;
   if(data.desktop?.onboarded===false&&!$('modal').open&&!guide)startGuide();
  }
 }catch(e){if(n===seq)warn($('connection'),e.message||'暂时无法读取研究记录。')}
}
function findIn(t,id){return records(t).find(q=>q.id===id)}
function current(){return findIn(tab,selected[tab])}
function go(t,id){
 tab=t;selected[tab]=id;document.body.classList.add('inside');
 $('filter').value='';render(null,true);
 window.scrollTo(0,0);
 $('content').focus({preventScroll:true});
}
function tabRender(){
 const research=tab==='research';
 $('unread').hidden=!records('research').some(hasUnread);
 $('unread').setAttribute('aria-label','有未读发现');
 document.body.classList.toggle('research-view',research);
 if(research)document.body.classList.remove('inside');
 $('research-settings').hidden=!research;
 $('topic-picker').hidden=!research||!records('research').length;
 document.querySelectorAll('[data-tab]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.tab===tab));
 $('filter').placeholder=research?'搜索研究题目':tab==='questions'?'搜索问题或线索':'搜索观察或来源';
}
function render(old,force){
 $('export').disabled=false;
 $('auto').checked=state.auto;$('auto').disabled=busy;
 $('qn').textContent=state.questions.length;$('en').textContent=state.events.length;
 const jobs=state.jobs,errors=jobs.filter(j=>j.status==='error'),active=jobs.length-errors.length;
 const model=$('jobs');
 model.disabled=false;model.dataset.op='jobs';model.dataset.tone=state.model==='offline'||errors.length?'warn':active||state.model==='busy'||state.model==='loading'?'busy':'ready';
 model.replaceChildren(el('span','dot'),errors.length?errors.length+' 项需查看':active?'分析队列 · '+active:modes[state.model]||'任务队列');
 warn($('notice'),state.notice||(state.desktop?.model==='missing'?'本机模型缺失。你仍可查看记录和模拟实验。':state.model==='offline'?'本机模型暂不可用，仍可浏览已有记录。':''));
 if(state.notice&&findIn('questions',state.focus))$('notice').append(btn('question','查看问题','right','subtle',state.focus));
 if(dialog?.op==='jobs')jobFields();
 const previous=records(tab,old).find(q=>q.id===selected[tab]);
 if(!current()){
  const preferred=tab==='research'&&findIn('research',state.research?.active_id);
  selected[tab]=preferred?.id??records(tab)[0]?.id??null;
 }
 tabRender();
 if(tab==='research'){
  if(force||!old||JSON.stringify(old.desktop)!==JSON.stringify(state.desktop)||JSON.stringify(old.research)!==JSON.stringify(state.research)||JSON.stringify(old.questions)!==JSON.stringify(state.questions)||JSON.stringify(old.events)!==JSON.stringify(state.events)){
   list();renderResearch();
  }
  return;
 }
 $('reply-form').hidden=$('research-history').hidden=true;
 $('reply-text').value='';$('research-history').replaceChildren();
 if(force||!old||JSON.stringify(old[tab])!==JSON.stringify(state[tab]))list();
 if(force||!old||JSON.stringify(previous)!==JSON.stringify(current())||JSON.stringify(old.events)!==JSON.stringify(state.events)||JSON.stringify(old.questions)!==JSON.stringify(state.questions)||JSON.stringify(old.jobs)!==JSON.stringify(jobs)||JSON.stringify(linkedThread(current(),old))!==JSON.stringify(linkedThread(current())))detail(!force);
}
function list(){
 const term=$('filter').value.toLocaleLowerCase().trim();
 const items=records(tab).filter(x=>[x.title,x.cue,x.source,x.text,x.reason].some(t=>t?.toLocaleLowerCase().includes(term)));
 const buttons=items.map(q=>{
  if(tab==='research')return topicButton(q);
  const question=tab==='questions', name=question?q.title:q.text;
  const b=btn('choose','','','list-item',q.id);
  b.setAttribute('aria-current',String(q.id===selected[tab]));
  const meta=box('meta',question?el('span','dot '+q.status):null,el('span','clip',question?states[q.status]:q.source||'观察'),question&&q.links.length?el('span','',q.links.length+' 条关联'):null,el('time','',when(q.updated||q.created)));
  b.append(el('span','item-title',name),meta);return b;
 });
 if(!items.length)buttons.push(el('p','quiet',term?'没有匹配的记录。':'还没有'+(tab==='research'?'研究题目':tab==='questions'?'问题':'观察')+'。'));
 const active=document.activeElement.closest('#list button');
 $('list').replaceChildren(...buttons);
 if(active)buttons.find(b=>b.dataset.id===active.dataset.id)?.focus({preventScroll:true});
}
// Research topics and their conversations share the sidebar with local notes.
const topicKinds={simulation:'模拟实验',audit:'证据复核',question:'问题研究',reading:'资料研读'};
const topicStatuses={active:'研究中',waiting:'待推进',paused:'已暂停',finished:'已完成'};
const entryKinds={simulation:'模拟结果',audit:'复核记录',source:'资料摘录',hypothesis:'推测 · 待验证',user:'我的回复',reply:'模型回应 · 待核实'};
const isFinding=p=>p.kind!=='user'&&p.meaningful&&!!p.result?.trim();
const unreadPost=p=>isFinding(p)&&p.read===false;
function hasUnread(t){return t.posts.some(unreadPost)}
function linkedThread(q,source=state){
 return q&&records('research',source).find(t=>t.question_id===q.id);
}
function topicButton(t){
 const b=btn('choose','','','list-item',t.id);
 b.setAttribute('aria-current',String(t.id===selected.research));
 const active=t.id===state.research.active_id;
 b.append(el('span','item-title',t.title),box('meta',
  hasUnread(t)?el('span','new-dot'):null,
  el('span','clip',active&&t.status==='active'?'当前兴趣':topicStatuses[t.status]),
  el('span','',topicKinds[t.kind]),el('time','',when(t.updated))));
 return b;
}
function sourceAnchor(value){
 let source;
 try{source=new URL(value)}catch{return null}
 if(source.protocol!=='https:'||source.username||source.password)return null;
 const a=el('a','external',source.hostname);
 a.href=source.href;a.rel='noopener noreferrer';a.target='_blank';
 a.title='打开原始来源 · '+source.hostname;
 a.append(icon('external'));return a;
}
function waitChart(rows){
 const figure=el('figure','wait-chart'),title=el('figcaption','between');
 title.append(el('strong','','人均等待（拍）'),el('small','','越短越好'));
 const bars=el('dl'),max=rows.reduce((m,[,v])=>Math.max(m,v),0);
 for(const [label,v] of rows){
  const bar=el('span','wait-bar'),track=el('span','wait-track');
  bar.style.width=(max?100*(v/max):0)+'%';
  track.setAttribute('aria-hidden','true');track.append(bar);
  const detail=el('dd');detail.append(track,el('span','mono',v.toFixed(3)));
  bars.append(el('dt','',label),detail);
 }
 figure.append(title,bars,el('small','','一拍是一次到达和服务的模拟周期。'));
 return figure;
}
function postContent(p){
 const block=box('post-body');
 const rows=p.kind==='simulation'&&p.means?Object.entries(p.means):[];
 const showChart=rows.length&&rows.every(([,v])=>Number.isFinite(v)&&v>=0);
 let result=p.result||'';
 if(showChart){
  // Swift dictionary order can differ from the experiment's original order.
  const prefix=result.match(/^模拟中，(.+?)（人均等待拍数）。/);
  if(prefix){
   const labels=prefix[1].split('，');
   const index=([k,v])=>labels.indexOf(k+' '+v.toFixed(3));
   if(rows.length===labels.length&&rows.every(item=>index(item)!==-1)){
    rows.sort((a,b)=>index(a)-index(b));result=result.slice(prefix[0].length);
   }
  }
 }
 if(result)block.append(el('div','pre result',result));
 if(showChart)block.append(waitChart(rows));
 if(p.design){
  const detail=fold(p.kind==='simulation'?'实验设计与条件':p.kind==='hypothesis'?'推测依据':'原始材料与方法',p.design);
  detail.id='design-'+p.id;block.append(detail);
 }
 const source=sourceAnchor(p.url);
 if(source)block.append(box('wrap source-link',el('small','','原始来源'),source));
 const refs=(p.refs||[]).map(id=>findIn('events',id)).filter(Boolean);
 if(refs.length){
  const evidence=el('details','compact evidence');
  evidence.id='refs-'+p.id;
  const title=el('summary','','引用的观察 · '+refs.length);title.prepend(icon('right'));
  evidence.append(title);
  for(const ev of refs)evidence.append(box('note-quote',el('p','pre',ev.text),
   btn('event',ev.source||'查看原始观察','record','subtle',ev.id)));
  block.append(evidence);
 }
 if(p.limit)block.append(line('适用边界',p.limit,'limit'));
 if(p.next)block.append(line('下一步',p.next));
 return block;
}
function postMeta(p){
 return box('wrap entry-meta',el('span','pill '+(['simulation','hypothesis'].includes(p.kind)?'warm':''),entryKinds[p.kind]||'研究记录'),
  unreadPost(p)?el('span','new-dot'):null,el('time','quiet',when(p.created,true)));
}
function historyPost(p){
 const d=el('details','entry');d.id='entry-'+p.id;
 const summary=el('summary');
 summary.append(box('',postMeta(p),el('h3','item-title',p.kind==='user'?p.result:p.title||p.result)),icon('right'));
 d.append(summary,postContent(p));return d;
}
function topicSettings(r,t){
 $('research-enabled').setAttribute('aria-checked',String(!!r.enabled));
 const permission=state.desktop?.notifications,denied=permission==='denied';
 $('research-notify').setAttribute('aria-checked',String(!!r.notify&&permission==='authorized'));
 $('notification-note').textContent=denied?'系统通知已关闭。你仍可在这里查看新发现。':'新实验或复核有了结果，每天最多提醒一次。';
 $('notification-settings').hidden=!denied;
 $('research-enabled').disabled=$('research-notify').disabled=!state.research;
 const active=findIn('research',r.active_id);
 const status=box('activity-note');
 if(active&&active.id!==t?.id)status.append(btn('topic','当前兴趣 · '+active.title,'compass','subtle active-topic',active.id));
 if(r.message)status.append(el('p','pre',r.message));
 if(r.busy)status.append(el('p','quiet','正在处理研究任务，完成后自动更新。'));
 else if(r.enabled&&r.next_at)status.append(el('time','quiet','下次计划 · '+when(r.next_at,true)));
 else if(!r.enabled)status.append(el('p','quiet','自动推进已关闭，仍可手动推进。'));
 $('research-activity').replaceChildren(status);
 if(document.activeElement!==$('topic')){
  $('topic').replaceChildren(...records('research').map(item=>new Option((hasUnread(item)?'● ':'')+item.title,item.id)));
  $('topic').value=t?.id??'';
 }
}
function topicHead(t,r){
 const paused=t.status==='paused',finished=t.status==='finished',active=r.active_id===t.id;
 const status=t.status==='active'&&!r.enabled?'手动推进':topicStatuses[t.status];
 const meta=box('wrap',el('span','pill '+(paused||finished?'gray':active?'green':''),status),
  el('small','',topicKinds[t.kind]),active?el('small','current-interest','当前兴趣'):null,
  t.preferred?el('small','','优先研究'):null);
 const action=btn('r-advance',r.busy?'正在研究':'推进一步',r.busy?'clock':'forward','primary advance',t.id);
 action.disabled=!!r.busy;
 const source=findIn('questions',t.question_id),sourceInactive=['paused','closed'].includes(source?.status);
 const resume=sourceInactive?btn('question','先恢复原问题','record','soft',t.question_id):btn('r-resume','恢复研究','play','soft',t.id);
 const controls=box('wrap',hasUnread(t)?btn('r-read','标为已读','tick','subtle',t.id):null,
  paused?resume:finished?null:action);
 const info=box('head-note wrap',el('time','','更新于 '+when(t.updated,true)),
  el('span','',t.posts.length+' 条记录'),
  findIn('questions',t.question_id)?btn('question','回到原问题','record','',t.question_id):null);
 return box('topic-head',box('eyebrow',meta,controls),el('h1','',t.title),info,
  t.reason?el('p','source-text pre',t.reason):null);
}
function topicResult(t,p){
 const body=box('research dispatch');
 if(p){
  body.append(box('wrap dispatch-head',box('row',icon('waves'),el('h2','',isFinding(p)?'最近发现':'最新进展')),postMeta(p)));
  if(p.title&&p.title!==t.title)body.append(el('h2','report-title',p.title));
  body.append(postContent(p));
 }else{
  body.append(box('row',icon('compass'),el('h2','','从哪里开始')),
   el('p','quiet',t.status==='paused'?'这个题目已暂停。':state.research.busy?'研究队列正在处理任务，完成后这里会自动更新。':'还没有研究结果。可以先补充背景，或点「推进一步」开始。'));
 }
 if(t.next&&t.next!==p?.next&&t.next!==t.title)body.append(line('后续计划',t.next));
 const previousFinding=t.posts.find(isFinding);
 if(previousFinding&&previousFinding!==p){
  const jump=btn('entry','最近发现 · '+(previousFinding.title||previousFinding.result),'right','recent-finding',previousFinding.id);
  body.append(jump);
 }
 if(!['paused','finished'].includes(t.status)){
  const pause=btn('r-pause','不感兴趣','pause','subtle',t.id);
  pause.title='暂停这项研究，之后可以恢复';
  body.append(box('wrap reaction',btn('r-prefer','值得继续','tick','soft',t.id),pause));
 }
 return body;
}
function renderResearch(){
 const t=current(),r=state.research||{},content=$('content'),archive=$('research-history');
 topicSettings(r,t);
 const focus=document.activeElement.closest('#content button');
 const expanded=[...$('main').querySelectorAll('details[open]')].map(d=>d.id).filter(Boolean);
 archive.replaceChildren();archive.hidden=true;
 $('reply-form').hidden=!t||t.status==='paused';
 const draft=t?drafts.get(t.id)||'':'';
 if($('reply-text').value!==draft)$('reply-text').value=draft;
 if(!t){
  content.replaceChildren(box('empty hero',icon('compass'),el('h1','','想让它持续研究什么？'),
   el('p','','在问题详情里点「交给它研究」，就能在这里跟进新发现、核对依据，或继续追问。'),
   box('wrap',btn('ask','新问题','plus','primary'),state.questions.length?btn('pick-question','选择已有问题','record','border'):null)));
  return;
 }
 const p=t.posts.find(post=>post.kind!=='user');
 const pending=t.posts.slice(0,p?t.posts.indexOf(p):t.posts.length);
 const older=p?t.posts.slice(pending.length+1):[];
 content.replaceChildren(topicHead(t,r),topicResult(t,p));
 for(const u of pending.reverse())content.append(box('pending-reply',postMeta(u),el('p','pre',u.result)));
 if(older.length){
  archive.hidden=false;archive.append(heading('过往研究与对话','history',older.length),...older.map(historyPost));
 }
 for(const id of expanded){const d=$(id);if(d)d.open=true}
 if(focus)[...content.querySelectorAll('button')].find(b=>b.dataset.op===focus.dataset.op&&b.dataset.id===focus.dataset.id)?.focus({preventScroll:true});
}
function fold(name,txt){
 const f=el('details','compact');
 const summary=el('summary','',name);summary.prepend(icon('right'));f.append(summary,el('div','pre',txt));return f;
}
function fork(){
 const svg=document.createElementNS(svgNS,'svg');
 svg.setAttribute('class','fork');svg.setAttribute('viewBox','0 0 600 52');svg.setAttribute('preserveAspectRatio','none');svg.setAttribute('aria-hidden','true');
 const add=(name,attrs)=>{const n=document.createElementNS(svgNS,name);for(const a in attrs)n.setAttribute(a,attrs[a]);svg.append(n)};
 for(const [end,color] of [[145,'#668bb9'],[455,'#d19d52']]){
  add('path',{d:'M300 9 V15 Q300 24 '+(end<300?289:311)+' 24 H'+(end<300?157:443)+' Q'+end+' 24 '+end+' 36 V52',stroke:color,'stroke-width':'1.3',fill:'none'});
  add('path',{d:'M'+(end-4)+' 46 l4 5 4-5',stroke:color,fill:'none'});
 }
 add('circle',{cx:300,cy:10,r:5,fill:'#234a7d'});return svg;
}
function theories(q,inactive){
 const block=box('research');
 if(q.h1||q.h2){
  block.append(box('between',box('row',icon('branch'),el('h2','','两种可能的解释')),el('small','','假设与预测')),fork());
  const options=box('compared');
  for(const [tag,h,pred] of [['A',q.h1,q.prediction1],['B',q.h2,q.prediction2]]){
   options.append(box('option',box('o-tag',el('span','',tag),'假设 '+tag),el('div','o-desc pre',h||'暂无解释'),pred?box('pred',el('small','','如果成立，预计会看到'),el('p','pre',pred)):null));
  }
  block.append(options);
 }else block.append(el('h2','','待形成解释'),el('p','quiet',state.jobs.some(j=>j.status!=='error'&&j.target===q.id)?'分析任务正在处理，完成后自动更新。':'目前还没有可供比较的解释。'));
 if(q.test)block.append(box('test-block',icon('examine'),box('',el('strong','','怎样区分它们？'),el('p','pre',q.test))));
 const foot=box('card-foot');
 if(q.cue)foot.append(fold('查看跨领域检索线索',q.cue));
 if(!inactive){
  const actions=box('wrap research-actions');
  if(q.h1&&q.h2&&!q.inquiry){
   const job=state.jobs.find(j=>j.op==='deepen'&&j.target===q.id);
   if(job?.status==='error')actions.append(btn('jobs','追问失败，查看队列','clock','subtle warn'));
   else{
    const deepen=btn('deepen',job?'正在追问':'再想一步',job?'clock':'branch','soft',q.id);
    deepen.disabled=!!job;
    actions.append(deepen);
   }
  }
  actions.append(btn('evidence','补充直接证据','plus','border',q.id));
  foot.append(actions);
 }else foot.append(el('small','','恢复追踪后可补充直接证据。'));
 block.append(foot);return block;
}
function line(label,value,cls=''){
 return value?box('line '+cls,el('span','label',label),el('p','pre',value)):null;
}
function progress(next){
 const block=box('research progress',box('row',icon('clock'),el('h2','','现在追到哪了')),
  el('p','pre summary',next.summary));
 if(next.watch||next.caution||next.question){
  const ideas=box('ideas',el('small','','系统建议 · 有待核实'),
   line('留意条件',next.watch),line('可能盲点',next.caution,'limit'),line('继续追问',next.question));
  if(next.question&&next.link_id!=null)ideas.append(btn('preview','预览派生问题','branch','soft',next.link_id));
  block.append(ideas);
 }
 return block;
}
function inquiry(q){
 const {gap,signal,question,created}=q.inquiry;
 return box('research inquiry',
  box('wrap',box('row',icon('branch'),el('h2','','如果两个解释都漏了一件事')),el('span','pill warm','模型猜想 · 待核实')),
  line('可能盲点',gap,'limit'),line('如何核查',signal),line('继续追问',question),
  box('wrap',el('time','quiet',when(created,true)),question?btn('fork','编辑并派生子问题','branch','soft',q.id):null));
}
function linkCard(l){
 const ev=findIn('events',l.event_id),direct=l.kind==='evidence';
 const card=box('note'+(!direct?' relevant':''),
  box('between',box('wrap',el('span','pill '+(direct?'':'warm'),direct?'直接证据':'跨域联想 · 待验证'),el('small','',when(l.created))),
  ev?btn('event','查看观察','record','open-source',ev.id):null),
  l.quote||ev?.text?el('p','note-quote pre',l.quote||ev.text):null,
  l.mapping?el('p','pre',l.mapping):null,
  line('适用边界',l.limit,'limit'),line('下一步',l.probe),line('我的备注',l.note));
 const pending=!l.verdict||l.verdict==='pending';
 card.append(box('note-actions',el('span','quiet',pending?'尚未判断':'我的判断 · '+verdicts[l.verdict]),
 btn('feedback',pending?'给出判断':'修改判断',null,pending?'soft':'border',l.id),
 btn('branch','派生问题','branch','border',l.id)));
 card.id='link-'+l.id;
 card.tabIndex=-1;
 return card;
}
function heading(t,symbol,n){return box('section-heading',icon(symbol),el('h2','',t),el('span','mono',String(n)))}
function question(q){
 const inactive=['paused','closed'].includes(q.status);
 const controls=box('wrap');
 const t=linkedThread(q);
 if(t)controls.append(btn('topic','查看自主研究','compass','soft',t.id));
 else if(!inactive)controls.append(btn('r-follow','交给它研究','compass','soft',q.id));
 if(inactive)controls.append(btn('waiting','恢复追踪','play','soft',q.id));
 else controls.append(btn('paused','暂停','pause','subtle',q.id));
 if(q.status!=='closed')controls.append(btn('closed','归档','tick','subtle',q.id));
 const meta=box('wrap',el('span','mono','Q'+shortId(q.id)),el('span','pill '+(inactive?'gray':q.status==='review'?'warm':''),states[q.status]));
 const parent=findIn('questions',q.parent_id);
 const info=box('head-note wrap',el('span','',origin[q.origin]||'问题'),el('time','',when(q.created,true)),q.source?el('small','',q.source):null,parent?btn('question','来自 Q'+shortId(q.parent_id),'branch','',q.parent_id):null);
 if(findIn('events',q.from_event))info.append(btn('event','追溯原始观察','record','',q.from_event));
 const block=box('',box('eyebrow',meta,controls),el('h1','',q.title),info,
 q.text&&q.text.trim()!==q.title.trim()?el('p','source-text pre',q.text):null);
 const insight=q.links.find(l=>l.kind==='analogy'&&l.verdict!=='irrelevant');
 if(insight){
  const source=findIn('events',insight.event_id);
  const lead=box('insight',box('between',box('row',icon('waves'),el('strong','',insight.verdict==='useful'?'保留的联想':'有个联系值得核对')),btn('jump','看原文与边界','right','subtle',insight.id)),
   source?el('div','insight-quote','“'+insight.quote.slice(0,110)+(insight.quote.length>110?'…':'')+'”'):null,el('p','',insight.mapping));
  block.append(lead);
 }
 block.append(theories(q,inactive));
 if(q.next)block.append(progress(q.next));
 if(q.inquiry)block.append(inquiry(q));
 const links=box('block',heading('关联记录','waves',q.links.length));
 if(!q.links.length)links.append(box('empty',el('p','quiet',inactive?'已停止追踪，仍可查看历史记录。':'新的观察将与待研究的问题比对。跨领域的联想只提供研究方向，原问题仍需独立证据。'),inactive?null:btn('observe','记录一条观察','plus','soft')));
 else q.links.forEach(l=>links.append(linkCard(l)));
 block.append(links);
 const history=el('details','history'),head=el('summary','', '修订历史 · '+q.history.length);
 head.prepend(icon('history'));head.append(icon('right'));
 history.append(head,box('timeline',...q.history.map(h=>box('moment',el('time','quiet',when(h.created,true)),el('p','pre',h.body)))));
 if(q.history.length)block.append(history);
 return block;
}
function observation(e){
 const related=state.questions.filter(q=>q.from_event===e.id||q.links.some(l=>l.event_id===e.id));
 const links=box('block',heading('关联问题','branch',related.length));
 if(!related.length){
  const job=state.jobs.find(j=>j.target===e.id);
  const message=e.detached?'原问题已被撤回，这份直接材料保留在此，不自动匹配。'
   :job?.status==='error'?'分析失败。请在顶部分析队列内查看或重试。'
   :job?'正在分析这条观察，完成后自动更新。':'暂无关联。观察会保留在此空间，以便后续复查。';
  links.append(box('empty',el('p','quiet',message)));
 }
 related.forEach(q=>{
   const l=q.links.find(l=>l.event_id===e.id);
   links.append(box('note',el('small','',q.from_event===e.id?'由此派生':l.kind==='analogy'?'联想线索':'直接证据'),el('h2','',q.title),btn('question','查看问题','right','open-source',q.id)));
 });
 return box('',box('eyebrow',el('span','mono','OBS · '+shortId(e.id)),btn('withdraw','撤回观察',null,'subtle warn',e.id)),
 el('h1','',e.source||'观察记录'),el('p','head-note',when(e.created,true)),
 box('research',el('p','pre',e.text),e.cue?box('card-foot',fold('查看检索线索',e.cue)):null),links);
}
function detail(preserve=false){
 const content=$('content'),q=current();
 const open=preserve?[...content.querySelectorAll('details[open]')].map(x=>x.firstChild.textContent):[];
 const active=document.activeElement.closest('#content button');
 let child;
 if(q)child=tab==='questions'?question(q):observation(q);
 else{
  const ico=icon('branch');ico.classList.add('big');
  child=box('empty hero',ico,el('h1','',tab==='questions'?'留下一个还没想明白的问题。':'记录让你停下来想的事。'),
   el('p','',tab==='questions'?'把困惑写下来。等以后有了相关的观察，再回到这里比较解释、查看证据。':'可以是一段对话、一次失败，或一个跟预期不同的结果。'),
   box('wrap',btn('ask','新问题','plus','primary'),btn('observe','新观察','record','border')));
 }
 content.replaceChildren(child);
 content.querySelectorAll('details').forEach(d=>d.open=open.includes(d.firstChild.textContent));
 if(active)[...content.querySelectorAll('button')].find(b=>b.dataset.op===active.dataset.op&&b.dataset.id===active.dataset.id)?.focus({preventScroll:true});
}
function jobFields(){
 const fields=$('fields');
 fields.replaceChildren(el('p','quiet',modes[state.model]||'本机分析'));
 if(state.desktop?.model==='bundled')fields.append(el('p','quiet','首次提问或追问时载入本机模型。空闲 10 分钟后释放内存。'));
 if(!state.jobs.length)fields.append(el('p','dialog-info','当前没有等待处理的任务。'));
 for(const j of state.jobs){
  fields.append(box('job',box('between',el('p','',j.label),el('span','pill '+(j.status==='error'?'warm':''),({running:'分析中',queued:'排队中',error:'未完成'})[j.status])),
  j.error?el('p','warn',j.error):null,j.status==='error'?btn('retry','重新尝试',null,'soft',j.id):null));
 }
}
function field(name,label,tag,placeholder='',max=1500){
 const node=el(tag),caption=el('label','',label);
 caption.htmlFor=name;node.id=name;node.name=name;
 if(tag!=='select'){node.maxLength=max;node.placeholder=placeholder}
 $('fields').append(caption,node);return node;
}
function modal(op,id,draft){
 const form=$('form'),fields=$('fields'),save=$('submit');
 dialog={op,id};fields.replaceChildren();save.textContent='保存';
 save.className='primary';$('buttons').hidden=op==='jobs';warn($('form-error'),'');
 const link=['branch','feedback'].includes(op)?current().links.find(l=>l.id===id):null;
 const title=$('modal-title');
 if(op==='jobs'){title.textContent='分析队列';jobFields()}
 if(op==='quick'){
  title.textContent='追踪一个问题';
  const txt=field('text','你最近一直在想什么？','textarea','写下一个值得再想一想的问题。');
  txt.required=true;
  fields.append(el('p','quiet','按 ⌃⌥空格，随时快速提问。'));
  save.textContent='开始追踪';
 }
 if(['add','ask','observe','evidence'].includes(op)){
  title.textContent=op==='evidence'?'补充直接证据':'新记录';
  if(op==='evidence')fields.append(el('p','dialog-info','关联问题 · '+current().title));
  else{
   const k=field('kind','记录类型','select');
   k.add(new Option('问题 · 我想弄清楚什么','question'));k.add(new Option('观察 · 我注意到一件事','event'));
   k.value=op==='observe'||op==='add'&&tab==='events'?'event':'question';
  }
  const txt=field('text',op==='evidence'?'具体观察或结果':'内容','textarea');txt.required=true;
  const update=()=>txt.placeholder=op==='evidence'?'写下结果和它来自哪里，包含与预期相反的现象。':$('kind').value==='question'?'什么现象让你困惑？你已经试过什么？':'记录你实际看到的现象，尽量保留原话和背景。';
  if($('kind'))$('kind').onchange=update;update();
  field('source','来源（可选）','input','例如，昨天的实验记录',180);
  fields.append(el('p','quiet','内容最多 1500 字，保存在这台 Mac 上。本机分析可能需要一些时间。'));
  save.textContent='保存并分析';
 }
 if(op==='branch'||op==='fork'){
  title.textContent='派生新问题';
  fields.append(el('p','dialog-info','从 Q'+shortId(current().id)+' 出发，保留原问题。'));
  const txt=field('text','新问题','textarea','这条联系还能解释什么？');
  txt.value=(draft||link?.probe||'').slice(0,1500);txt.required=true;
  save.textContent='建立新问题';
 }
 if(op==='feedback'){
  title.textContent='记录判断';
  const evidence=link.kind==='evidence';
  fields.append(el('p','dialog-info',evidence?'根据原问题中的两种假设判断这条证据。':'跨领域类比只提供思路，不直接支持原问题中的假设。'));
  if(evidence)for(const [tag,val] of [['A',current().h1],['B',current().h2]])if(val)fields.append(line('假设 '+tag,val));
  const select=field('verdict',evidence?'这条证据更支持哪种解释？':'这条类比对你有帮助吗？','select');select.required=true;select.add(new Option('请选择',''));
  const options=evidence?(current().h1&&current().h2?['supports1','supports2','inconclusive','useful','irrelevant']:['inconclusive','useful','irrelevant']):['useful','irrelevant'];
  if(evidence&&!current().h1)fields.append(el('p','quiet','两种假设生成后，可以标记支持 A 或 B。'));
  for(const v of options)select.add(new Option(verdicts[v],v));
  select.value=link.verdict==='pending'?'':link.verdict;
  field('note','理由或补充条件（可选）','textarea','我的判断依据…',600).value=link.note||'';
 }
 if(op==='withdraw'){
  title.textContent='确认撤回这条观察？';save.textContent='确认撤回';
  const removed=new Set(state.questions.filter(q=>q.from_event===id).map(q=>q.id));
  for(let last=-1;last!==removed.size;){last=removed.size;state.questions.forEach(q=>{if(removed.has(q.parent_id))removed.add(q.id)})}
  fields.append(el('p','warn','这条观察及相关判断将被移除。'+(removed.size?'还会移除由它产生的 '+removed.size+' 个问题及其分支。':'')+'此操作无法撤销。'),el('p','note-quote',current().text.slice(0,260)));
  if(removed.size)fields.append(el('p','quiet','受影响的问题包括 '+state.questions.filter(q=>removed.has(q.id)).slice(0,4).map(q=>q.title).join('、')));
 }
 $('modal').showModal();
 (form.elements.namedItem('text')||form.elements.namedItem('verdict'))?.focus();
}
async function post(action,data={},onSuccess){
 if(busy)return;busy=true;seq++;$('submit').disabled=$('auto').disabled=$('reply-submit').disabled=true;
 warn($('form-error'),'');
 try{
  const r=await native('action',{body:{space,action,...data}});
  if($('modal').open&&action!=='retry')$('modal').close();
  if(onSuccess)onSuccess(r);
  await refresh(true);
  if(action!=='retry'||!$('modal').open)notify(r.message||({add:'记录已保存',review:'复查请求已提交',auto:'复查设置已更新',withdraw:'观察已撤回',feedback:'判断已保存',branch:'已建立新问题',deepen:'已加入追问队列',fork:'已建立子问题',status:'状态已更新'}[action]||'已完成'));
 }catch(e){
  if($('modal').open)warn($('form-error'),e.message);else notify(e.message);
  $('auto').checked=state.auto;
 }finally{busy=false;$('submit').disabled=$('auto').disabled=$('reply-submit').disabled=false;resumeRequestedThread()}
}
function researchAction(command,id,text){
 if(!state.research||busy)return;
 if(command==='notify')return toggleNotifications();
 const data={command};
 if(command==='enabled'||command==='notify')data.value=!state.research[command];
 else if(Number.isSafeInteger(id))data.id=id;
 if(command==='reply')data.text=text;
 post('research',data,r=>{
  if(command==='follow'&&r.id!=null){
   tab='research';selected.research=r.id;$('filter').value='';window.scrollTo(0,0);
  }
  if(command==='reply'&&drafts.get(id)?.trim()===text){
   drafts.delete(id);$('reply-text').value='';
  }
 });
}
$('reply-text').oninput=e=>{if(tab==='research'&&current())drafts.set(current().id,e.target.value)};
$('reply-form').onsubmit=e=>{
 e.preventDefault();
 if(busy||tab!=='research'||!current())return;
 const text=$('reply-text').value.trim();
 if(!text){notify('请先写下想聊的内容。');$('reply-text').focus();return}
 drafts.set(current().id,$('reply-text').value);
 researchAction('reply',current().id,text);
};
$('topic').onchange=e=>{
 if(!busy&&tab==='research')go('research',Number(e.target.value));
 else e.target.value=selected.research;
};
$('form').onsubmit=event=>{
 event.preventDefault();if(busy||!dialog||!state)return;
 const {op,id}=dialog,fields=Object.fromEntries(new FormData($('form')));
 for(const k of Object.keys(fields))fields[k]=fields[k].trim();
 if('text' in fields&&!fields.text)return warn($('form-error'),'请写下内容。');
 const select=t=>r=>{tab=t;selected[t]=r.id??null;$('filter').value='';document.body.classList.add('inside');window.scrollTo(0,0)};
 if(op==='quick')return post('quick',{text:fields.text},select('research'));
 if(op==='branch'||op==='fork')return post(op,{id,...fields},select('questions'));
 if(op==='feedback'||op==='withdraw')return post(op,{id,...fields});
 if(op==='evidence')return post('add',{kind:'event',question_id:id,...fields});
 if(fields.kind)post('add',fields,select(fields.kind==='event'?'events':'questions'));
};
$('modal').onclose=()=>{dialog=null;$('fields').replaceChildren();resumeRequestedThread()};
$('modal').oncancel=e=>{if(busy)e.preventDefault()};
$('auto').onchange=e=>post('auto',{enabled:e.target.checked});
$('filter').oninput=()=>{if(state)list()};
document.addEventListener('click',e=>{
 const b=e.target.closest('button');
 if(!b||busy||b.disabled)return;
 if(!state){notify('正在读取本机研究记录。');return}
 if(b.dataset.tab){tab=b.dataset.tab;$('filter').value='';render(null,true);window.scrollTo(0,0);return}
 const op=b.dataset.op,id=Number(b.dataset.id);
 if(!op)return;
 if(op==='cancel')$('modal').close();
 else if(op==='guide')window.openINTPGuide();
 else if(op.startsWith('guide-'))guideAction(op.slice(6));
 else if(op==='export')nativeUtility('export',{space});
 else if(op==='settings')nativeUtility('settings');
 else if(op.startsWith('r-'))researchAction(op.slice(2),id);
 else if(op==='topic')go('research',id);
 else if(op==='pick-question'){tab='questions';$('filter').value='';render(null,true);window.scrollTo(0,0)}
 else if(op==='entry'){
  const entry=$('entry-'+id);
  if(entry){entry.open=true;entry.firstChild.focus({preventScroll:true});entry.scrollIntoView({block:'start'})}
 }
 else if(op==='choose'||op==='event'||op==='question')go(op==='choose'?tab:op+'s',id);
 else if(op==='jump'){const node=$('link-'+id);node?.focus({preventScroll:true});node?.scrollIntoView({block:'center'})}
 else if(op==='back'){document.body.classList.remove('inside');window.scrollTo(0,0)}
 else if(['waiting','paused','closed'].includes(op))post('status',{id,status:op});
 else if(op==='review')post(op);
 else if(op==='retry'||op==='deepen')post(op,{id});
 else if(op==='preview')modal('branch',id,current().next.question);
 else if(op==='fork')modal(op,id,current().inquiry.question);
 else modal(op,id);
});
// The first page is a draft. Only a confirmed question enters personal research.
function page(step){
 guide.step=step;
 warn($('guide-error'),'');
 $('guide').dataset.step=step;
 $('guide-step').textContent='第 '+step+' 步，共 2 步';
 document.querySelectorAll('.guide-dots span').forEach((s,i)=>s.classList.toggle('filled',i<step));
 const first=step===1;
 $('guide-art').hidden=$('guide-personal').hidden=$('guide-replay').hidden=!first;
 $('guide-bell').hidden=$('guide-summary').hidden=$('guide-later').hidden=$('guide-back').hidden=first;
 $('guide-skip').textContent=first?(state.desktop?.onboarded?'关闭引导':'跳过引导'):'跳过通知设置并追踪';
 if(first){
  $('guide-title').textContent='有什么事，你一直想弄明白？';
  $('guide-subtitle').textContent='我是 openINTP。留下一个问题，我会在这台 Mac 上接着研究，比较不同的解释，和你一起找证据。';
  $('guide-next').textContent='继续';
 }else{
  const enabled=state.desktop?.notifications==='authorized'&&state.research?.notify;
  const denied=state.desktop?.notifications==='denied';
  $('guide-title').textContent='有新发现时，提醒你吗？';
  $('guide-subtitle').textContent='关闭窗口后，我会在菜单栏继续研究。退出应用会暂停研究。'+(denied?
    'Mac 已关闭通知。前往系统设置允许通知，回来后我会开启提醒。':'每天最多提醒一次，只在 9 点到 21 点之间。');
  $('guide-summary').replaceChildren(icon('write'),box('',el('small','','即将追踪'),el('strong','',$('guide-question').value.trim())));
  $('guide-next').textContent=denied?'打开系统设置':enabled?'保留通知并进入':'开启通知并进入';
  $('guide-later').textContent=enabled?'关闭通知并进入':'暂不开启';
 }
 $('guide-body').scrollTop=0;
 (first?$('guide-question'):$('guide-title')).focus({preventScroll:true});
}
function startGuide(){
 if(guide||busy||$('modal').open||!state)return;
 guide={step:1};
 $('guide-question').value=guideDraft;
 $('guide').showModal();page(1);
}
function dismissGuide(){
 guideDraft=guide.saved?.text===$('guide-question').value.trim()?'':$('guide-question').value;
 $('guide').close();guide=null;
 $('guide-question').value='';$('guide-summary').replaceChildren();
}
async function finishGuide(enabled){
 if(!guide||busy)return;
 const submit=guide.step===2,text=$('guide-question').value.trim();
 busy=true;seq++;warn($('guide-error'),'');
 $('guide').setAttribute('aria-busy','true');
 let denied=false;
 try{
  if(submit&&guide.saved?.text!==text){
   const result=await native('action',{body:{action:'quick',space,text}});
   guide.saved={text,id:result.id};
  }
  if(enabled!=null){
   if(enabled&&state.desktop?.notifications==='denied')await native('settings');
   else{
    const result=await native('notify',{enabled});
    denied=enabled&&!result.enabled;
   }
  }
  if(!state.desktop?.onboarded)await native('onboarded');
  const destination=guide.saved?.id;
  dismissGuide();
  if(destination!=null){tab='research';selected.research=destination;$('filter').value='';window.scrollTo(0,0)}
  await refresh(true);
  if(denied)notify('通知暂未开启。你仍可在“自主研究”中查看新发现。');
 }catch(e){warn($('guide-error'),e.message)}
 finally{busy=false;$('guide').removeAttribute('aria-busy');$('auto').disabled=!state;resumeRequestedThread()}
}
function guideAction(op){
 if(!guide||busy)return;
 if(op==='skip')return finishGuide(null);
 if(op==='back')return page(1);
 if(guide.step===2)return finishGuide(op==='next');
 if(op!=='next')return;
 if(!$('guide-question').value.trim()){
  warn($('guide-error'),'请先写下问题，或跳过引导。');$('guide-question').focus();return;
 }
 page(2);
}
$('guide').oncancel=e=>{e.preventDefault();if(!busy){dismissGuide();resumeRequestedThread()}};
$('guide-question').oninput=()=>warn($('guide-error'),'');
async function toggleNotifications(){
 if(state.desktop?.notifications==='denied')return nativeUtility('settings');
 const enabled=!(state.research.notify&&state.desktop?.notifications==='authorized');
 busy=true;seq++;
 try{
  const r=await native('notify',{enabled});
  await refresh(true);
  notify(r.enabled?'新发现通知已开启':enabled?'请在系统设置中允许通知。':'新发现通知已关闭');
 }catch(e){notify(e.message)}
 finally{busy=false;$('auto').disabled=false;resumeRequestedThread()}
}
function resumeRequestedThread(){
 if(requestedThread==null||busy||guide||$('modal').open)return;
 const id=requestedThread;requestedThread=null;
 window.openINTPThread(id);
}
window.openINTPGuide=async()=>{
 if(busy||guide||$('modal').open)return;
 if(!state)await refresh(true);
 startGuide();
};
window.openINTPThread=async id=>{
 if(!Number.isSafeInteger(id))return;
 if(guide||busy||$('modal').open){requestedThread=id;return}
 tab='research';selected.research=id;$('filter').value='';
 await refresh(true);window.scrollTo(0,0);
};
window.openINTPHome=()=>{
 if(busy||guide||$('modal').open)return;
 tab='research';selected.research=null;$('filter').value='';window.scrollTo(0,0);refresh(true);
};
window.openINTPQuick=()=>{if(state&&!guide&&!busy&&!$('modal').open)modal('quick')};
window.openINTPNew=()=>{if(state&&!guide&&!busy&&!$('modal').open)modal('add')};
window.openINTPRefresh=()=>refresh();
document.addEventListener('keydown',e=>{
 if(e.isComposing||e.key!=='Enter'||busy)return;
 if(guide&&(e.metaKey||e.target===document.body||e.target===$('guide-title'))){
  e.preventDefault();guideAction('next');
 }else if(e.metaKey&&$('modal').open&&dialog?.op!=='jobs'){
  e.preventDefault();$('form').requestSubmit();
 }else if(e.metaKey&&e.target===$('reply-text')){
  e.preventDefault();$('reply-form').requestSubmit();
 }
});
$('auto').disabled=true;refresh(true);
setInterval(()=>{if(!document.hidden)refresh()},2300);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
