/* Overview (SPEC D8): the first thing a stakeholder sees inside a project,
   and the only section with the big hero. Top to bottom: the title, the
   purpose and the properties, beside the number of memories and its weekly
   bars over the honeycomb; where things stand (one sentence for how the
   last chat ended, that chat's memories, the next step, up to four short
   "also" lines); the key numbers; then a short excerpt of every section,
   each row linking to its place. A project with no memories shows one calm
   empty state instead, never rows of zeros.
   Memory text goes through E() (plain() and refs() escape first), inl() or
   UI.when(). The other parts' functions (UI.resolve, UI.plan, UI.addMemory,
   UI.review) are called at render time or on a click, never while this
   file loads. Classes start with .ov-. */
(function(){
  /* ---------- words ---------- */
  var REF=/(^|[^&\w#])#(\d{1,6})\b/g;
  function later(err){setTimeout(function(){throw err;});}
  function cap(s){s=String(s||'');return s.charAt(0).toUpperCase()+s.slice(1);}
  function ms(x){var d=UI.date(x);return d?d.getTime():0;}
  /* "0003" -> "Problem 3" */
  function pnum(id){var k=parseInt(id,10);return 'Problem '+(isNaN(k)?String(id):k);}
  /* "#0003" names a problem when it is known, or has four digits (UI.text's rule) */
  function named(num){return !!UI.issue(num)||num.length===4;}
  /* memory text inside a link: escaped, "#0003" as the words "Problem 3" (a link may not hold a link) */
  function plain(s){return E(s).replace(REF,function(m,pre,num){return named(num)?pre+'Problem '+(+num):m;});}
  /* escaped HTML (from inl()) with "#0003" as a link to that problem */
  function refs(h){return String(h).replace(REF,function(m,pre,num){var it=UI.issue(num);
    if(it)return pre+'<a href="'+E(UI.href('problems',it.id))+'">'+E(pnum(it.id))+'</a>';return named(num)?pre+'Problem '+(+num):m;});}
  /* a full stop after a quoted name, unless the name already ends a sentence */
  function stop(raw){return /[.!?\u2026]["'\u201d\u2019)]*$/.test(String(raw||'').trim())?'':'.';}
  /* what a memory says; a saved code change's note drops its "Commit:" label (its source says so) */
  function said(ev){var t=String(ev&&ev.text||'');return ev&&ev.src&&/^git_/.test(ev.src)?t.replace(/^\s*commit:\s*/i,''):t;}
  function arrow(){return UI.ic('arrow','go');}
  /* "Today, 2:56–4:06 pm", "Yesterday, 2:14 pm to Today, 4:39 am", or one moment */
  function span(a,b){var x=UI.date(a),y=UI.date(b)||x;if(!x)return '';
    var ta=UI.time(x),tb=UI.time(y),head=UI.dayHead(x);
    if(y-x<6e4)return UI.when(x,head+', '+ta);
    if(UI.days(y,x)===0)return UI.when(x,head+', '+(ta.slice(-2)===tb.slice(-2)?ta.slice(0,-3):ta))+'\u2013'+UI.when(y,tb);
    return UI.when(x,head+', '+ta)+' to '+UI.when(y,UI.dayHead(y)+', '+tb);}
  /* "6 hours ago · Today, 4:06 pm"; "Yesterday, 9:10 am"; "13 June 2026 · 6 months ago" */
  function lastActive(ts){var d=UI.date(ts);if(!d)return '<span class="ink3">Never</span>';var dd=UI.days(UI.T0,d);
    if(dd===1)return UI.when(d,UI.stamp(d));
    if(dd<7)return '<span class="dots">'+UI.when(d,cap(UI.rel(d)))+'<span class="ink3">'+E(UI.stamp(d))+'</span></span>';
    return '<span class="dots">'+UI.when(d,UI.long(d))+'<span class="ink3">'+E(UI.gap(UI.T0-d.getTime()))+' ago</span></span>';}
  /* "7 hours ago", "yesterday", "3 days ago", then "17 Sep" (the year only when it is not this one) */
  function ago(ts){var d=UI.date(ts);if(!d)return UI.when(null,'never');return UI.when(d,UI.days(UI.T0,d)<7?UI.rel(d):UI.dm(d));}
  /* where a memory opens: decisions and notes in their panel, a problem's first memory as the problem, the rest in History */
  function hrefOf(ev){var t=ev.type,it=ev.issue?UI.issue(ev.issue):null;
    if(t==='decision'||t==='note'||t==='hypothesis')return UI.href('decisions',ev.id);
    if(t==='issue'&&it)return UI.href('problems',it.id);
    return UI.href('history',ev.id);}

  /* ---------- what the page is drawn from ---------- */
  /* the plan's open steps, Now first, then Next, then the rest; never those under Not planned.
     "next" is the Plan part's own pick (UI.plan(...).next), by the same rule */
  function rank(l){return l==='now'?0:l==='next'?1:2;}
  function planOf(D){var P=null;try{P=UI.plan(D.plan);}catch(err){later(err);}
    P=P||{};var steps=P.steps||[];
    var todo=steps.filter(function(s){return !s.done&&s.lane!=='dropped';}).map(function(s,i){return {s:s,i:i};})
      .sort(function(a,b){return rank(a.s.lane)-rank(b.s.lane)||a.i-b.i;}).map(function(o){return o.s;});
    return {steps:steps,todo:todo,next:P.next||todo[0]||null,open:+P.open||0,done:+P.done||0};}
  function model(D){var C=D.counts||{},EV=D.events||[],ISS=D.issues||[];
    var OPEN=ISS.filter(function(it){return it.status==='open';}).sort(function(a,b){return ms(b.last)-ms(a.last);});
    var DONE=ISS.filter(function(it){return it.status!=='open';}).sort(function(a,b){return ms(b.closed||b.last)-ms(a.closed||a.last);});
    var LIVE=EV.filter(function(ev){return ev.type==='decision'&&!ev.by;}).reverse();
    /* notes people and Claude wrote; automatic ones show in Recent activity and History */
    var NOTES=EV.filter(function(ev){return (ev.type==='note'||ev.type==='hypothesis')&&!ev.auto&&!ev.src;}).reverse();
    var st=UI.state(D),last=EV.length?EV[EV.length-1]:null,cur=null;
    /* the problem the last chat stopped in: its last memory's, while open, else the latest open one */
    if(st.k==='problem'){var li=last&&last.issue?UI.issue(last.issue):null;cur=li&&li.status==='open'?li:(OPEN[0]||null);}
    return {D:D,C:C,EV:EV,ISS:ISS,OPEN:OPEN,DONE:DONE,LIVE:LIVE,NOTES:NOTES,st:st,last:last,cur:cur,
      n:+C.events||EV.length,plan:planOf(D),lastTs:D.last_ts||(last&&last.ts)};}

  /* ---------- small pieces ---------- */
  function block(o){return '<section class="sec ov-b'+(o.cls?' '+o.cls:'')+'" aria-labelledby="'+o.id+'"><div class="sec-h"><h2 id="'+o.id+'">'+E(o.title)+'</h2>'+
    (o.count!=null&&o.count!==''?'<span class="c">'+E(o.count)+'</span>':'')+'<span class="sp"></span>'+
    (o.link?'<a class="link" href="'+E(o.link[0])+'">'+E(o.link[1])+arrow()+'</a>':'')+'</div>'+o.body+'</section>';}
  function addBtn(type){return '<button type="button" class="btn" data-ov="add" data-type="'+type+'">'+UI.ic('plus')+
    '<span class="bt">'+(type==='decision'?'Add a decision':'Add a note')+'</span></button>';}
  /* one memory: its mark, its words (a link to where it opens), then what it is and when */
  function memRow(ev,o){o=o||{};var k=UI.kind(ev),it=ev.issue?UI.issue(ev.issue):null,meta=[],src=UI.source(ev.src);
    /* a problem's own first memory says which problem it is */
    if(!o.noKind)meta.push('<span>'+E(ev.type==='issue'&&it?pnum(it.id):k.word)+'</span>');
    if(k.replaced)meta.push('<span>Replaced</span>');
    if(it&&ev.type!=='issue')meta.push('<a href="'+E(UI.href('problems',it.id))+'">'+E(pnum(it.id))+'</a>');
    var w=o.when==='time'?UI.time(ev.ts):o.when==='dm'?UI.dm(ev.ts):UI.stamp(ev.ts);
    if(w)meta.push(UI.when(ev.ts,w));
    if(src)meta.push('<span>'+E(cap(src))+'</span>');else if(k.tag)meta.push('<span>'+E(k.tag)+'</span>');
    return '<li><div class="row go'+(k.replaced?' old':'')+'"><span class="row-i">'+UI.mark(k.mark)+'</span><div class="row-b">'+
      '<a class="row-t" href="'+E(hrefOf(ev))+'" data-focus-key="'+E('ev:'+ev.id)+'">'+(UI.isNew(ev.ts)?UI.newDot()+' ':'')+plain(UI.cut(said(ev),o.cut||160))+'</a>'+
      '<div class="row-m dots">'+meta.join('')+'</div></div></div></li>';}
  /* one problem: the chain strip ("3 tried · 2 didn't work") and, while open, Mark as resolved… */
  function probRow(it){var open=it.status==='open',tr=+it.tried||0,fl=+it.failed||0,meta=['<span>'+E(pnum(it.id))+'</span>'];
    meta.push('<span>'+(tr?E(UI.n(tr))+' tried':'Nothing tried yet')+'</span>');
    if(fl)meta.push('<span class="ov-bad">'+UI.mark('failed')+E(UI.n(fl))+' didn\u2019t work</span>');
    meta.push(open?'<span>Last activity '+ago(it.last)+'</span>':'<span>Resolved '+ago(it.closed||it.last)+'</span>');
    return '<li><div class="row go"><span class="row-i">'+UI.mark(open?'open':'resolved')+'</span><div class="row-b">'+
      '<a class="row-t" href="'+E(UI.href('problems',it.id))+'" data-focus-key="'+E('pr:'+it.id)+'">'+plain(UI.cut(it.title,140))+'</a>'+
      '<div class="row-m dots">'+meta.join('')+'</div></div>'+
      (open?'<div class="row-a"><button type="button" class="btn sm" data-ov="resolve" data-id="'+E(it.id)+'">'+UI.ic('check')+
        '<span class="bt">Mark as resolved\u2026</span><span class="sr">: '+E(pnum(it.id))+'</span></button></div>':'')+'</div></li>';}

  /* ---------- the hero ---------- */
  function lead(D){var p=String(D.purpose||'').trim();
    if(!p)return '<p class="lead muted ov-lead">No description yet. Ask Claude to describe this project.</p>';
    if(p.length<=320)return '<p class="lead ov-lead">'+E(p)+'</p>';
    return '<p class="lead ov-lead" id="ov-lead"><span data-part="short">'+E(UI.cut(p,240))+'</span><span data-part="full" hidden>'+E(p)+'</span> '+
      '<button type="button" class="link ov-lead-b" data-ov="lead" aria-expanded="false" aria-controls="ov-lead">Show all</button></p>';}
  function props(M){var D=M.D,C=M.C,rows=[{icon:'status',label:'Status',html:UI.sw(M.st)}];
    if(M.n){rows.push({icon:'strength',label:'Memory strength',html:UI.strengthMeter(D.score)});
      rows.push({icon:'clock',label:'Last active',html:lastActive(M.lastTs)});}
    rows.push({icon:'lock',label:'Privacy',html:'<span>Kept on this computer. HiveMind uploads nothing.</span>'});
    var more=[];
    if(D.path)more.push({icon:'folder',label:'Folder',html:'<span class="ov-path">'+E(D.path)+'</span>'+
      '<button type="button" class="btn sm" data-ov="copy">'+UI.ic('copy')+'<span class="bt">Copy</span></button>'});
    if(M.n){var first=M.EV[0],all=!C.shown||C.shown>=C.events;
      if(first)more.push({icon:'calendar',label:'First memory',html:UI.when(first.ts,(all?'':'Before ')+UI.long(first.ts))});
      if(M.lastTs)more.push({icon:'calendar',label:'Latest memory',html:UI.when(M.lastTs,UI.long(M.lastTs)+', '+UI.time(M.lastTs))});
      more.push({icon:'refresh',label:'Added automatically',html:'<span>'+E(C.auto?UI.pl(C.auto,'memory','memories'):'None')+'</span>'});}
    return UI.props(rows)+(more.length?'<details class="disc ov-more"><summary>'+UI.ic('right')+'More</summary>'+UI.props(more)+'</details>':'');}
  function chart(band){var nb=band.length;if(!nb)return '';
    if(!band.some(function(v){return v>0;}))return '<p class="ov-quiet">'+E(UI.bandTake(band))+'.</p>';
    var zw=band.filter(function(v){return !v;}).length;
    function lab(i){return i===nb-1?'This week':'Week to '+UI.weekTo(i,nb);}
    return UI.bars(band,{title:UI.bandTake(band),sub:'Memories per week, last '+nb+' weeks',
      labels:band.map(function(v,i){return lab(i);}),tip:function(i,v){return lab(i)+': '+UI.pl(v,'memory','memories');},
      ticks:function(i,n){return i===0?'Week to '+UI.weekTo(0,n):i===n-1?'This week':null;},
      head:['Week','Memories'],height:104,cls:'ov-chart',
      zeroNote:zw===1?'1 week with nothing recorded is left out.':UI.n(zw)+' weeks with nothing recorded are left out.'});}
  function figure(M){var D=M.D,band=(D.band||[]).map(function(v){return +v||0;}),nb=band.length,wk=nb?band[nb-1]:0;
    var chats=+((D.session||{}).sessions)||0,first=M.EV[0],all=!M.C.shown||M.C.shown>=M.C.events;
    return '<div class="ov-fig"><div class="ov-tot"><p class="ov-big"><span class="fs-hero ov-n" id="ov-n">'+E(UI.n(M.n))+'</span>'+
      '<span class="ov-unit">'+(M.n===1?'memory':'memories')+'</span></p>'+
      '<p class="ov-wk">'+(wk?'<b>'+E(UI.n(wk))+'</b> this week':'None this week')+'</p>'+
      (chats?'<p class="ov-from">From '+E(UI.pl(chats,'chat'))+' with Claude'+(first&&all?' since '+UI.when(first.ts,UI.dm(first.ts)):'')+'</p>':'')+
      '</div>'+chart(band)+'</div>';}
  function hero(M){return '<div class="hero ov-hero'+(M.n?'':' ov-hero-0')+'">'+UI.honeycomb()+
    '<div class="ov-id">'+UI.head({title:M.D.name})+lead(M.D)+props(M)+'</div>'+(M.n?figure(M):'')+'</div>';}

  /* ---------- where things stand ---------- */
  function tried(it){var tr=+it.tried||0,fl=+it.failed||0;
    if(!tr)return 'Nothing tried yet.';return E(UI.pl(tr,'thing'))+' tried so far'+(fl?'; '+E(UI.n(fl))+' didn\u2019t work.':'.');}
  function sentence(M){var st=M.st,last=M.last,ses=M.D.session||{},t;
    if(st.k==='problem'){var it=M.cur;if(!it)return 'Work stopped partway through a problem.';
      t=UI.cut(it.title,100);return 'Work stopped partway through a problem: <b>'+plain(t)+'</b>'+stop(t)+' '+tried(it);}
    if(st.k==='fixed'){var fx=last&&last.type==='fix'?last:null,fi=fx&&fx.issue?UI.issue(fx.issue):null;
      if(fi){t=UI.cut(fi.title,100);return 'The last chat ended on a fix: <b>'+plain(t)+'</b> is resolved.';}
      t=UI.cut(fx?said(fx):ses.end_text||'',100);
      return t?'The last chat ended on a fix: <b>'+plain(t)+'</b>'+stop(t):'The last chat ended on a fix.';}
    t=UI.cut(last?said(last):ses.end_text||'',100);
    if(st.k==='quiet')return E(st.word)+'. The last memory, from '+UI.when(M.lastTs,UI.long(M.lastTs))+(t?': <b>'+plain(t)+'</b>'+stop(t):'.');
    return 'Work in progress. The last thing Claude saved, '+UI.when(M.lastTs,UI.rel(M.lastTs))+(t?': <b>'+plain(t)+'</b>'+stop(t):'.');}
  /* "Last chat with Claude: Today, 2:56–4:06 pm · 1 hour 10 minutes · 3 memories saved", then its memories */
  function lastChat(M){var ses=M.D.session;if(!ses||!ses.to)return '';
    var a=ms(ses.from)||ms(ses.to),b=ms(ses.to),n=+ses.n||0;
    var inChat=M.EV.filter(function(ev){var x=ms(ev.ts);return x>=a-1000&&x<=b+1000;}),shown=inChat.slice(-5).reverse();
    var h='<div class="ov-chat"><p class="ov-chat-h"><b>Last chat with Claude:</b> '+span(a,b)+(b-a>=6e4?' \u00b7 '+E(UI.dur(a,b)):'')+
      ' \u00b7 '+E(UI.pl(n||inChat.length,'memory','memories'))+' saved</p>';
    if(shown.length)h+='<ul class="rows">'+shown.map(function(ev){return memRow(ev,{when:UI.days(b,a)?'stamp':'time'});}).join('')+'</ul>';
    if(inChat.length>shown.length)h+='<p class="ov-cont"><a class="link" href="#history">'+E('See all '+UI.n(inChat.length)+' from this chat in History')+arrow()+'</a></p>';
    return h+'</div>';}
  function line(icon,html,cls){return '<li'+(cls?' class="'+cls+'"':'')+'>'+icon+'<span>'+html+'</span></li>';}
  /* a problem's name as a link, with how long it has been left alone */
  function plink(it){var t=UI.cut(it.title,90),d=UI.date(it.last),idle=d&&UI.days(UI.T0,d)>=14?', untouched since '+UI.when(d,UI.dm(d)):'';
    return {html:'<a href="'+E(UI.href('problems',it.id))+'">'+plain(t)+'</a>'+idle,end:idle?'.':stop(t)};}
  function problemsLine(M){var others=M.OPEN.filter(function(it){return it!==M.cur;}),k=others.length,word=M.cur?' other':'',mk=UI.mark('issue'),x,y;
    if(k===1){x=plink(others[0]);return line(mk,'1'+word+' problem is open: '+x.html+x.end);}
    if(k===2){x=plink(others[0]);y=plink(others[1]);return line(mk,'2'+word+' problems are open: '+x.html+' and '+y.html+y.end);}
    if(k>2){x=plink(others.slice().sort(function(a,b){return ms(a.opened)-ms(b.opened);})[0]);
      return line(mk,E(UI.n(k))+word+' problems are open. The oldest: '+x.html+x.end);}
    if(!M.OPEN.length&&M.ISS.length){var all=M.ISS.length;
      return line(UI.mark('resolved'),'No problems are open. '+(all===1?'The one on record is resolved.':all===2?'Both are resolved.':'All '+E(UI.n(all))+' are resolved.'));}
    return '';}
  /* up to four short lines: the latest decision, the other open problems, the next plan step and, once the check answers, Tidy up */
  function also(M){var out=[],dec=M.LIVE[0],nx=M.plan.next,t;
    if(dec){t=UI.cut(dec.text,110);out.push(line(UI.mark('dia'),'The latest decision, '+UI.when(dec.ts,UI.dm(dec.ts))+': <a href="'+E(UI.href('decisions',dec.id))+'">'+plain(t)+'</a>'+stop(t)));}
    var pr=problemsLine(M);if(pr)out.push(pr);
    /* the step's words as the link (plain words: a link may not hold the step's own Problem link) */
    if(nx){t=UI.cut(UI.stepWords(nx.text),110);
      out.push(line(UI.ic('flag'),'Next in the plan: <a href="'+E(rank(nx.lane)<2?UI.href('plan',nx.lane):'#plan')+'">'+plain(t)+'</a>'+stop(t)));}
    return '<ul class="ov-also"'+(out.length?'':' hidden')+'>'+out.join('')+'</ul>';}
  function stand(M){var st=M.st,fresh=0;M.EV.forEach(function(ev){if(UI.isNew(ev.ts))fresh++;});
    return '<section class="sec ov-stand" aria-labelledby="ov-stand-h"><div class="ov-kick"><h2 id="ov-stand-h">'+UI.mark(st.mark)+'Where things stand</h2>'+
      (fresh?'<p class="honey-pill"><span class="newdot" aria-hidden="true"></span>'+E(UI.pl(fresh,'new memory','new memories'))+' since your last visit</p>':'')+'</div>'+
      '<p class="sentence ov-sentence">'+sentence(M)+'</p>'+
      (st.k==='problem'&&M.cur?'<div class="btns ov-next"><a class="btn" href="'+E(UI.href('problems',M.cur.id))+'"><span class="bt">'+E('See '+pnum(M.cur.id))+'</span>'+UI.ic('arrow')+'</a></div>':'')+
      lastChat(M)+also(M)+'</section>';}

  /* ---------- the key numbers ---------- */
  function numbers(M){var C=M.C,open=C.open!=null?+C.open:M.OPEN.length,done=M.DONE.length,failed=+C.failed||0;
    var live=C.decisions!=null?+C.decisions:M.LIVE.length,gone=Math.max(0,(+C.decision||0)-live);
    return '<section class="sec ov-nums" aria-labelledby="ov-nums-h"><h2 class="sr" id="ov-nums-h">Key numbers</h2><div class="stats">'+
      UI.stat({value:UI.n(open),key:'Open problems',href:'#problems',mark:open?'open':'',
        caption:done?UI.n(done)+' resolved':M.ISS.length?'None resolved yet':'None recorded yet'})+
      UI.stat({value:UI.n(failed),key:'Things that didn\u2019t work',href:'#problems',mark:failed?'failed':'',
        caption:failed?'Claude is warned before trying them again':'None on record yet'})+
      UI.stat({value:UI.n(live),key:'Decisions in force',href:'#decisions',mark:live?'dia':'',caption:gone?UI.n(gone)+' replaced':'None replaced'})+
      '</div></section>';}

  /* ---------- a short excerpt of every section ---------- */
  function problemsBlock(M){var open=M.OPEN,all=M.ISS.length,body;
    if(open.length)body='<ul class="rows">'+open.slice(0,6).map(probRow).join('')+'</ul>'+
      (open.length>6?'<p class="ov-cont"><a class="link" href="#problems">'+E(UI.n(open.length-6)+' more open')+arrow()+'</a></p>':'');
    else if(all)body='<p class="none">'+(all===1?'No open problems. The one on record is resolved.':all===2?'No open problems. Both are resolved.':'No open problems. All '+E(UI.n(all))+' are resolved.')+'</p>'+
      '<h3 class="ov-day">Recently resolved</h3><ul class="rows">'+M.DONE.slice(0,3).map(probRow).join('')+'</ul>';
    else body='<p class="none">No problems recorded. When Claude runs into one, it shows here with everything tried.</p>';
    return block({id:'ov-h-prob',title:'Open problems',count:open.length?UI.n(open.length):'',cls:'ov-probs',body:body,
      link:all?['#problems','All '+UI.pl(all,'problem')]:null});}
  /* a plan step's parent item, so "Get the file from marketing" reads as part of "Promotions calendar" */
  function parentOf(lines,k){var m=/^(\s*)/.exec(lines[k]||''),ind=m?m[1].length:0;
    for(var i=k-1;i>=0;i--){var ln=lines[i];if(/^\s{0,3}#/.test(ln))return '';if(!ln.trim())continue;
      var p=/^(\s*)(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.+)$/.exec(ln);if(p&&p[1].length<ind)return p[2];}
    return '';}
  function planBlock(M){var P=M.plan,all=P.open+P.done,body,lines=String(M.D.plan||'').replace(/\r\n?/g,'\n').split('\n');
    var open=P.todo;
    if(!all)body='<p class="none">No steps in the plan yet. Claude keeps the plan; to add steps, ask Claude.</p>';
    else body=UI.meter(P.done,all,P.open?null:{text:'All '+UI.pl(all,'step')+' done'})+
      (open.length?'<ul class="ov-steps">'+open.slice(0,5).map(function(s){var par=String(typeof s.parent==='string'?s.parent:parentOf(lines,s.line)).replace(/\s*:\s*$/,'');
        return '<li>'+UI.mark('todo')+'<span><span class="ov-st">'+(s.html||refs(inl(s.text)))+'</span>'+(par?'<span class="ov-par">Part of '+refs(inl(par))+'</span>':'')+'</span></li>';}).join('')+'</ul>':
        '<p class="none ov-done">Nothing left to do in the plan.</p>')+
      (open.length>5?'<p class="ov-cont"><a class="link" href="#plan">'+E(UI.n(open.length-5)+' more in the plan')+arrow()+'</a></p>':'');
    return block({id:'ov-h-plan',title:'Plan',link:['#plan','Open the plan'],body:body,cls:'ov-plan'});}
  function recentBlock(M){var list=M.EV.slice(-8).reverse(),body='',day=null;
    list.forEach(function(ev){var dh=UI.dayHead(ev.ts)||'Undated';
      if(dh!==day){body+=(day!==null?'</ul>':'')+'<h3 class="ov-day">'+E(dh)+'</h3><ul class="rows">';day=dh;}
      body+=memRow(ev,{when:'time',cut:200});});
    if(day!==null)body+='</ul>';
    return block({id:'ov-h-recent',title:'Recent activity',link:['#history','Full history'],body:body||'<p class="none">Nothing recorded yet.</p>',cls:'ov-recent'});}
  function decisionsBlock(M){var list=M.LIVE.slice(0,5);
    return block({id:'ov-h-dec',title:'Latest decisions',link:M.LIVE.length?['#decisions','All decisions']:null,
      body:list.length?'<ul class="rows">'+list.map(function(ev){return memRow(ev,{noKind:true,when:'dm'});}).join('')+'</ul>':
        '<p class="none">No decisions yet. When a choice is made, it is kept here.</p><div class="btns ov-add">'+addBtn('decision')+'</div>'});}
  function notesBlock(M){var list=M.NOTES.slice(0,4);
    return block({id:'ov-h-notes',title:'Latest notes',link:M.NOTES.length?['#decisions','All notes']:null,
      body:list.length?'<ul class="rows">'+list.map(function(ev){return memRow(ev,{when:'dm',noKind:ev.type==='note'});}).join('')+'</ul>':
        '<p class="none">No notes yet. Gotchas and setup details will show here.</p><div class="btns ov-add">'+addBtn('note')+'</div>'});}
  /* how much trouble a file has been: a lot (something didn't work there), some (problems or rework), none */
  function trouble(fl){if(+fl.failed)return {k:'crit',mark:'failed',word:'A lot of trouble',x:UI.pl(+fl.failed,'thing')+' didn\u2019t work'};
    if(+fl.friction)return {k:'warn',mark:'issue',word:'Some trouble',x:''};return {k:'',mark:'',word:'No trouble',x:''};}
  function filesBlock(M){var all=(M.D.files||[]).slice().sort(function(a,b){return (+b.n||0)-(+a.n||0);}),top=all.slice(0,6),mx=top.length?Math.max(1,+top[0].n||0):1;
    var body=top.length?'<ul class="rows">'+top.map(function(fl){var t=trouble(fl),p=String(fl.path||''),dir=UI.folderOf(p),n=+fl.n||0;
        return '<li><div class="row go ov-file"><a class="row-t" href="'+E(UI.href('files',p))+'"><span class="ov-fn">'+E(UI.fileName(p)+(/[\\/]$/.test(p)?'/':''))+'</span>'+
          (dir?'<span class="ov-dir">'+E(dir)+'</span>':'')+'</a><span class="ov-fbar" aria-hidden="true"><i class="'+t.k+'" style="width:'+Math.max(4,Math.round(n/mx*100))+'%"></i></span>'+
          '<span class="ov-fc">'+E(UI.n(n))+'<span class="sr"> '+(n===1?'memory':'memories')+'</span></span>'+
          '<span class="row-m dots ov-fm"><span class="ov-tr">'+(t.mark?UI.mark(t.mark):'')+E(t.word)+'</span>'+(t.x?'<span>'+E(t.x)+'</span>':'')+'</span></div></li>';}).join('')+'</ul>':
      '<p class="none">No file is named in memory yet.</p>';
    return block({id:'ov-h-files',title:'Busiest files',link:all.length?['#files','All '+UI.pl(all.length,'file')]:null,body:body,cls:'ov-files'});}
  var PARTS=[['failed_knowledge','Things that didn\u2019t work'],['decisions','Decisions'],['fixes','Problems resolved'],
    ['file_coverage','Files with history'],['general_coverage','Notes and other memories']];
  function strengthBlock(M){var sc=M.D.score||{},parts=sc.parts||{},s=UI.strength(sc),v=Math.max(0,Math.min(100,Math.round(+sc.score||0)));
    var body='<p class="ov-sc"><span class="fs-stat">'+E(UI.n(v))+'</span><span class="ov-of">of 100</span></p>'+
      '<p class="ov-grade">'+UI.strengthMeter(sc,{short:true})+'<span class="ink3">Grade '+E(s.grade)+'</span></p>'+
      '<ul class="ov-parts">'+PARTS.map(function(pt){var x=Math.max(0,Math.min(20,+parts[pt[0]]||0)),r=Math.round(x*10)/10;
        return '<li><span class="ov-pl">'+E(pt[1])+'</span><span class="ov-pbar" aria-hidden="true"><i style="width:'+Math.round(x/20*1000)/10+'%"></i></span>'+
          '<span class="ov-pv">'+E(UI.n(r))+' of 20</span></li>';}).join('')+'</ul>'+
      '<p class="ov-note">Recording what didn\u2019t work, decisions and fixes raises it.</p>';
    return block({id:'ov-h-str',title:'Memory strength',link:['#tidy','Tidy up'],body:body,cls:'ov-str'});}
  function blocks(M){return '<div class="cols">'+problemsBlock(M)+planBlock(M)+'</div>'+
    '<div class="cols">'+decisionsBlock(M)+notesBlock(M)+'</div>'+
    '<div class="cols">'+recentBlock(M)+'<div class="ov-stack">'+filesBlock(M)+strengthBlock(M)+'</div></div>';}

  /* ---------- an empty project ---------- */
  function empty(M){return hero(M)+'<section class="sec ov-empty" aria-label="Nothing remembered yet">'+
    UI.empty({icon:'sparkles',title:'Nothing remembered yet.',text:'When you work with Claude in this project, what it learns shows up here.',
      actions:addBtn('decision')+addBtn('note'),center:true})+'</section>';}

  /* ---------- after drawing: the count-up, the bars, the late Tidy up line, the buttons ---------- */
  function wire(el,M){
    el.addEventListener('click',function(ev){var b=ev.target.closest&&ev.target.closest('[data-ov]');if(!b||!el.contains(b))return;
      var what=b.getAttribute('data-ov');
      if(what==='resolve'){ev.preventDefault();UI.resolve(b.getAttribute('data-id'));}
      else if(what==='add'){ev.preventDefault();UI.addMemory({type:b.getAttribute('data-type')});}
      else if(what==='copy'){ev.preventDefault();UI.copy(M.D.path,b);}
      else if(what==='lead'){var p=b.parentNode,on=b.getAttribute('aria-expanded')!=='true';
        p.querySelector('[data-part="short"]').hidden=on;p.querySelector('[data-part="full"]').hidden=!on;
        b.setAttribute('aria-expanded',String(on));b.textContent=on?'Show less':'Show all';}});
    var n=el.querySelector('#ov-n'),key='ov:'+(M.D.id||''),first=false;
    if(n){try{first=sessionStorage.getItem('hm-counted:'+key)!=='1';}catch(err){}
      if(first&&!UI.reduced()){
        /* the count-up must not move what sits beside the number, and the bars rise with it, once */
        n.style.minWidth=Math.ceil(n.getBoundingClientRect().width/(n.currentCSSZoom||1))+'px';  /* the page is zoomed: back to its own px */
        var ch=el.querySelector('.ov-chart');if(ch){ch.classList.add('ov-rise');
          [].forEach.call(ch.querySelectorAll('.plot .col'),function(c,i){c.style.animationDelay=(i*12)+'ms';});}}
      UI.countUp(n,key);}
    if(!M.n)return;
    var asked=null;try{asked=UI.review();}catch(err){later(err);}
    if(asked&&typeof asked.then==='function')asked.then(function(r){var k=r&&r.ok&&r.findings?r.findings.length:0,ul=el.querySelector('.ov-also');
      if(!k||!ul||!el.isConnected)return;
      ul.insertAdjacentHTML('beforeend',line(UI.ic('tidy'),'<a href="#tidy">Tidy up</a> has '+E(UI.pl(k,'suggestion'))+'.','ov-in'));ul.hidden=false;},function(){});}

  UI.section({id:'overview',label:'Overview',icon:'overview',hashes:[],
    render:function(el){var M=model(UI.D);el.innerHTML='<div class="ov-page">'+(M.n?hero(M)+stand(M)+numbers(M)+blocks(M):empty(M))+'</div>';wire(el,M);}});
})();
