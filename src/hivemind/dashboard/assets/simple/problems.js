/* Problems (SPEC D10). Each problem tells a short story in a disclosure
   card: what went wrong, what was tried (notes on the problem in their
   place), where it stands, then one line on what Claude does with it.
   Open / Resolved / All and a search sit above the cards. #problems/0003
   (and the developer view's #issues/0003) opens that card, scrolls to it
   and focuses its summary; a change of problem goes through update(), so
   nothing is drawn twice. This file also owns UI.resolve, the resolve flow
   every part calls (Overview resolves one problem, Tidy up several).
   Memory text goes through E() or UI.text(); classes start with .pr-. */
(function(){
  var D=UI.D,PID=D.id||'',KEY='hm-pr:'+PID,JUST='hm-pr-just:'+PID,STEP=60;
  var EDITABLE={decision:1,note:1,hypothesis:1};
  /* what this page shows: the tab, the search, which cards are open. It lives
     through a reload (a save, Refresh) in this tab only. */
  var S={show:'',q:'',open:dict(),seeded:false,limit:STEP},host=null,want=null,just=dict(),hays=dict(),timer=null;
  try{var kept=JSON.parse(sessionStorage.getItem(KEY)||'null');
    if(kept&&typeof kept==='object'){if(kept.show==='open'||kept.show==='done'||kept.show==='all')S.show=kept.show;
      if(typeof kept.q==='string')S.q=kept.q;S.seeded=!!kept.seeded;
      if(kept.open&&typeof kept.open==='object')Object.keys(kept.open).forEach(function(k){S.open[k]=!!kept.open[k];});}}catch(err){}
  /* the problems just resolved here, so their cards can say so once */
  try{var was=JSON.parse(sessionStorage.getItem(JUST)||'[]');sessionStorage.removeItem(JUST);
    if(was&&was.forEach)was.forEach(function(k){just[String(k)]=1;});}catch(err){}
  function save(){try{sessionStorage.setItem(KEY,JSON.stringify({show:S.show,q:S.q,seeded:S.seeded,open:S.open}));}catch(err){}}

  /* ---------- words ---------- */
  function isOpen(it){return !!it&&it.status==='open';}
  function num(it){var s=String(it&&it.id!=null?it.id:'');return /^\d+$/.test(s)?String(+s):s;}
  function called(it){return 'Problem '+num(it);}
  function ms(t){var d=UI.date(t);return d?d.getTime():0;}
  function low(s){return String(s==null?'':s).toLowerCase();}
  function flat(s){return low(s).replace(/\s+/g,' ').trim();}
  function cap(s){s=String(s||'');return s.charAt(0).toUpperCase()+s.slice(1);}
  function evsOf(it){return (it.events||[]).map(function(i){return UI.ev(+i);}).filter(Boolean);}
  function openerOf(list){for(var i=0;i<list.length;i++)if(list[i].type==='issue')return list[i];return null;}
  function triesOf(list){return list.filter(function(ev){return ev.type==='attempt';});}
  function failedOf(list){return list.filter(function(ev){return ev.outcome==='failed';}).length;}
  function markOf(ev){var o=UI.outcome(ev.outcome);return o?o.mark:'progress';}
  /* one way to say when, across the story: "Today, 2:56 pm" this week, else "8 Dec" ("8 Dec 2025" in another year) */
  function at(ts){var d=UI.date(ts);if(!d)return '';var n=UI.days(UI.T0,d);return n>=0&&n<7?UI.stamp(d):UI.dm(d);}
  /* "3 tried · 2 didn't work", "1 tried · it worked", "Nothing tried yet" */
  function chainWords(it,tries){var n=tries.length,f=0,w=0,p=0;if(!n)return isOpen(it)?'Nothing tried yet':'';
    tries.forEach(function(ev){if(ev.outcome==='failed')f++;else if(ev.outcome==='worked')w++;else if(ev.outcome==='partial')p++;});
    var s=UI.n(n)+' tried';
    if(f)return s+' \u00b7 '+UI.n(f)+' didn\u2019t work';
    if(w)return s+' \u00b7 '+(n===1?'it worked':UI.n(w)+' worked');
    if(p)return s+' \u00b7 '+(n===1?'it partly worked':UI.n(p)+' partly worked');
    return s;}
  /* "#0003" in a title says "Problem 3", without a link (the title sits in a button) */
  function refs(s){return String(s==null?'':s).replace(/(^|[^&\w#])#(\d{1,6})\b/g,function(m,pre,n){
    var id=n.length<4?('000'+n).slice(-4):n;return UI.issue(id)||n.length===4?pre+'Problem '+(+n):m;});}
  /* escaped text with the search words marked */
  function marked(s,ws){s=refs(s);if(!ws.length)return E(s);
    var re=new RegExp('('+ws.map(function(w){return w.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');}).join('|')+')','ig');
    return s.split(re).map(function(part,i){return i%2?'<mark>'+E(part)+'</mark>':E(part);}).join('');}
  /* a place: the file's name (its whole path in the tooltip), a link to it in Files when it is there */
  var FILES=dict();(D.files||[]).forEach(function(f){if(f&&f.path)FILES[f.path]=f;});
  function place(loc){var s=String(loc||''),path=s.replace(/:[^\/\\]*$/,'')||s,f=FILES[s]||FILES[path],nm=UI.fileName(path)||s;
    var tip=nm!==s?' data-tip="'+E(s)+'"':'';
    return f?'<a href="'+E(UI.href('files',f.path))+'"'+tip+'>'+E(nm)+'</a>':'<span class="pr-loc"'+tip+'>'+E(nm)+'</span>';}

  /* ---------- the lists ---------- */
  function lists(){var all=(D.issues||[]).slice(),open=all.filter(isOpen),done=all.filter(function(it){return !isOpen(it);});
    open.sort(function(a,b){return ms(b.last)-ms(a.last);});
    done.sort(function(a,b){return ms(b.closed||b.last)-ms(a.closed||a.last);});
    return {all:open.concat(done),open:open,done:done};}
  function words(q){return low(q).split(/\s+/).filter(Boolean);}
  function hay(it){if(!hays[it.id])hays[it.id]=low([it.title,it.loc,'problem '+num(it),'#'+it.id].concat(evsOf(it).map(function(ev){
    return [refs(ev.text),ev.more,ev.loc].join(' ');})).join(' '));return hays[it.id];}
  function hits(it,ws){var h=hay(it);for(var i=0;i<ws.length;i++)if(h.indexOf(ws[i])<0)return false;return true;}
  /* when the title does not hold the words: where they are, marked */
  function snippet(it,ws){var t=low(refs(it.title)),miss=ws.filter(function(w){return t.indexOf(w)<0;});if(!miss.length)return '';
    var list=evsOf(it),w=miss[0];
    for(var i=0;i<list.length;i++){var src=[list[i].text,list[i].more,list[i].loc];
      for(var j=0;j<src.length;j++){var s=refs(src[j]).replace(/\s+/g,' ').trim(),k=low(s).indexOf(w);if(k<0)continue;
        if(k>60){var st=s.lastIndexOf(' ',k-30);s='\u2026'+s.slice(st>0?st+1:k-30);}
        return '<p class="pr-snip">'+marked(UI.cut(s,150),ws)+'</p>';}}
    return '';}

  /* ---------- one card ---------- */
  function summary(it,ws){var open=isOpen(it),id=String(it.id),on=!!S.open[id],tries=triesOf(evsOf(it));
    var title=String(it.title||''),short=UI.cut(title,140),cw=chainWords(it,tries),cut=short!==title.replace(/\s+/g,' ').trim();
    var st=open?{mark:'open',word:'Open',tone:'warn'}:{mark:'resolved',word:'Resolved',tone:'good'};
    var marks=tries.length?tries.slice(0,8).map(function(ev){return UI.mark(markOf(ev));}).join('')+
      (tries.length>8?'<span class="pr-plus">+'+UI.n(tries.length-8)+'</span>':''):UI.mark('todo');
    var chain=cw?'<span class="pr-chain" id="pr-c-'+E(id)+'"><span class="pr-marks" aria-hidden="true">'+marks+'</span><span>'+E(cw)+'</span></span>':'';
    var name=cut?'<span class="pr-t1">'+marked(short,ws)+'</span><span class="pr-t2">'+marked(title,ws)+'</span>':marked(title,ws);
    return '<li class="pr-card'+(on?' on':'')+(just[id]?' pr-just':'')+'" data-pr="'+E(id)+'"><div class="pr-sum">'+
      '<span class="pr-st" aria-hidden="true">'+UI.mark(st.mark,{size:20})+'</span><div class="pr-main">'+
      '<h3 class="pr-h"><button type="button" class="pr-tg" id="pr-tg-'+E(id)+'" data-id="'+E(id)+'" aria-expanded="'+on+'" aria-controls="pr-b-'+E(id)+'"'+
        ' aria-describedby="pr-m-'+E(id)+(chain?' pr-c-'+E(id):'')+'" data-focus-key="pr:'+E(id)+'">'+name+'</button></h3>'+
      '<p class="pr-m pr-dl" id="pr-m-'+E(id)+'"><span class="sw sw-'+st.tone+'">'+st.word+'</span><span>'+E(called(it))+'</span>'+
        (UI.date(it.last)?'<span>Last activity '+UI.when(it.last)+(UI.isNew(it.last)?' '+UI.newDot():'')+'</span>':'')+'</p>'+
      snippet(it,ws)+'</div>'+chain+'<span class="pr-chev" aria-hidden="true">'+UI.ic('down')+'</span></div>'+
      '<div class="pr-b" id="pr-b-'+E(id)+'"'+(on?'':' hidden')+'>'+(on?story(it):'')+'</div></li>';}

  /* one step of the story: its mark, a line of facts, the text, extra notes, a quiet line, actions.
     The focus key (ev:<id>) goes on the step's main button when it has one, else on its text. */
  function step(o){var key=o.key?' data-focus-key="'+E(o.key)+'"':'';
    return '<li class="pr-step'+(o.cls?' '+o.cls:'')+'"><span class="pr-sm">'+UI.mark(o.mark)+'</span><div class="pr-sb">'+
      (o.head?'<p class="pr-sh pr-dl"'+(o.text?'':key)+'>'+o.head+'</p>':'')+
      (o.text?'<p class="pr-tx"'+key+'>'+o.text+'</p>':'')+
      (o.more?'<p class="pr-more">'+o.more+'</p>':'')+(o.foot?'<p class="pr-sf pr-dl">'+o.foot+'</p>':'')+
      (o.acts?'<div class="pr-acts">'+o.acts+'</div>':'')+'</div></li>';}
  /* the facts of one memory: what it is, when, where (when it is not the problem's own place), who added it */
  function facts(ev,it,word){var k=UI.kind(ev),out='<span><b>'+E(word||k.word)+'</b></span><span>'+UI.when(ev.ts,at(ev.ts))+
      (UI.isNew(ev.ts)?' '+UI.newDot():'')+'</span>';
    if(ev.loc&&ev.loc!==it.loc)out+='<span>In '+place(ev.loc)+'</span>';
    var from=ev.src?UI.source(ev.src):k.tag;if(from)out+='<span>'+E(cap(from))+'</span>';
    if(ev.commit&&(D.git||[]).length)out+='<span><a href="'+E(UI.href('code',ev.commit))+'">See the saved change</a></span>';
    return out;}
  /* a try, or a note on the problem (those can be edited and removed here too) */
  function evStep(ev,it){var k=UI.kind(ev),edit=!!EDITABLE[ev.type],key='ev:'+ev.id,acts='';
    if(edit)acts='<button type="button" class="btn quiet" data-pr-edit="'+E(ev.id)+'" data-focus-key="'+E(key)+'">'+UI.ic('edit')+'<span class="bt">Edit\u2026</span></button>'+
      '<button type="button" class="btn quiet" data-pr-remove="'+E(ev.id)+'">'+UI.ic('trash')+'<span class="bt">Remove\u2026</span></button>';
    return step({mark:ev.type==='issue'?'issue':k.mark,head:facts(ev,it,ev.type==='issue'?'Reported again':''),text:UI.text(ev.text,{br:true}),
      more:ev.more&&!ev.claude?UI.text(ev.more,{br:true}):'',acts:acts,key:edit?'':key});}
  function part(label,steps){return '<div class="pr-part"><h4 class="pr-lab">'+E(label)+'</h4><ol class="pr-steps">'+steps+'</ol></div>';}

  /* What went wrong → What was tried → Where it stands, then the closing line */
  function story(it){var all=evsOf(it),open=isOpen(it),opener=openerOf(all),fix=null,i;
    if(!open)for(i=all.length-1;i>=0;i--)if(all[i].type==='fix'){fix=all[i];break;}
    var rest=all.filter(function(ev){return ev!==opener&&ev!==fix;}),failed=failedOf(triesOf(all));
    /* what went wrong: its text when it says more than the title, when it was opened, where */
    var born=!!UI.date(it.opened),head=(born?'<span><b>Opened</b> '+UI.when(it.opened,at(it.opened).replace(/^(Today|Yesterday)/,function(w){return w.toLowerCase();}))+'</span>':'<span><b>Reported</b></span>')+
      (it.loc?'<span>In '+place(it.loc)+'</span>':'')+
      (opener&&(opener.src||opener.auto)?'<span>'+E(cap(UI.source(opener.src)||'added automatically'))+'</span>':'');
    var wrong=step({mark:'issue',head:head,text:opener&&!(flat(opener.text)===flat(it.title))?UI.text(opener.text,{br:true}):'',
      more:opener&&opener.more&&!opener.claude?UI.text(opener.more,{br:true}):'',key:opener?'ev:'+opener.id:''});
    var tried=rest.length?rest.map(function(ev){return evStep(ev,it);}).join(''):
      step({mark:'todo',cls:'t',text:'<span class="pr-none">'+(open?'Nothing tried yet.':fix?'Nothing else was tried before the fix.':'Nothing was tried before it was resolved.')+'</span>'});
    /* where it stands */
    var stand;
    if(open)stand=step({mark:'open',cls:'t',text:'<b>Not fixed yet.</b>'+(born?' <span class="pr-for">Open for '+E(UI.gap(Math.max(0,UI.T0-ms(it.opened))))+'.</span>':''),
      acts:'<button type="button" class="btn" data-pr-resolve="'+E(it.id)+'">'+UI.ic('check')+'<span class="bt">Mark as resolved\u2026</span></button>'});
    else{var on=fix&&UI.date(fix.ts)?fix.ts:it.closed,dated=!!UI.date(on),said=dated?'Resolved on '+UI.dm(on):'Resolved';
      var foot=(dated&&UI.date(it.opened)?'<span>'+E(cap(UI.dur(it.opened,on)))+' after it was opened</span>':'')+(fix&&fix.loc&&fix.loc!==it.loc?'<span>In '+place(fix.loc)+'</span>':'');
      stand=step({mark:'resolved',cls:'t',text:fix?'<b>'+E(said)+':</b> '+UI.text(fix.text,{br:true}):'<b>'+E(said)+'.</b>',
        more:fix&&fix.more&&!fix.claude?UI.text(fix.more,{br:true}):'',key:fix?'ev:'+fix.id:'',foot:foot});}
    /* the closing line, in plain words, for each case the developer view covers */
    var line,cls;
    if(failed){cls='f';line='<b>'+(failed===1?'1 approach didn\u2019t work.':UI.n(failed)+' approaches didn\u2019t work.')+'</b> Claude is warned before it tries '+(failed===1?'it':'them')+' again.';}
    else if(!open){cls='r';line='<b>The fix is in Claude\u2019s memory,</b> so the next chat starts from it.';}
    else{cls='o';line='What Claude tries next will show up here, with what worked and what didn\u2019t.';}
    return part('What went wrong',wrong)+part('What was tried',tried)+part('Where it stands',stand)+
      '<div class="pr-foot '+cls+'">'+UI.ic(cls==='f'?'shield':cls==='r'?'check':'info')+'<p>'+line+'</p></div>';}

  /* ---------- the page ---------- */
  function seg(L){return UI.segmented({name:'pr-show',label:'Show',value:S.show,options:[
    {value:'open',label:'Open',count:UI.n(L.open.length)},{value:'done',label:'Resolved',count:UI.n(L.done.length)},{value:'all',label:'All',count:UI.n(L.all.length)}]});}
  function list(items,ws,head){return (head||'')+'<ul class="pr-list">'+items.map(function(it){return summary(it,ws);}).join('')+'</ul>';}
  function empty(tone,icon,title,text,act){return '<div class="empty pr-empty"><span class="tile'+(tone?' '+tone:'')+'">'+UI.ic(icon)+'</span><p class="empty-t">'+E(title)+'</p>'+
    '<p class="empty-x">'+E(text)+'</p>'+(act?'<div class="btns">'+act+'</div>':'')+'</div>';}
  function showBtn(v,label){return '<button type="button" class="btn" data-pr-show="'+v+'">'+E(label)+'</button>';}
  /* draws the cards for the tab and the search; says how many when the person asked */
  function draw(say){var out=host&&host.querySelector('.pr-out');if(!out)return;
    var L=lists(),ws=words(S.q),q=S.q.trim(),html='',shown=0,f=function(it){return !ws.length||hits(it,ws);};
    var o=L.open.filter(f),d=L.done.filter(f),items=S.show==='open'?o:S.show==='done'?d:o.concat(d);
    if(!S.seeded&&items.length&&!ws.length){S.open[items[0].id]=true;S.seeded=true;save();}
    var cut=items.slice(0,S.limit),co=cut.filter(isOpen),cd=cut.filter(function(it){return !isOpen(it);});shown=cut.length;
    var kind=S.show==='open'?'open problem':S.show==='done'?'resolved problem':'problem',none='';
    if(!items.length){var other=o.length+d.length;
      if(ws.length)html=empty('','search',none='No '+kind+' matches \u201c'+q+'\u201d',
        'Try fewer words, or another spelling.',other&&S.show!=='all'?showBtn('all','Look in all problems'):'');
      else if(S.show==='open')html=empty('good','check',none='No open problems',
        (L.done.length===1?'The one problem recorded here is resolved. Claude keeps how it was resolved.':'All '+UI.n(L.done.length)+' problems are resolved. Claude keeps how each one was resolved.'),
        showBtn('done',L.done.length===1?'Show the resolved problem':'Show the resolved problems'));
      else html=empty('','problems',none='No resolved problems yet','When a problem is resolved, how it was resolved shows up here.');}
    else if(S.show==='all')html=(co.length?'<section class="pr-grp" aria-labelledby="pr-g-o"><div class="sec-h"><h2 id="pr-g-o">Open</h2><span class="c">'+UI.n(o.length)+'</span></div>'+list(co,ws)+'</section>':'')+
      (cd.length?'<section class="pr-grp" aria-labelledby="pr-g-d"><div class="sec-h"><h2 id="pr-g-d">Resolved</h2><span class="c">'+UI.n(d.length)+'</span></div>'+list(cd,ws)+'</section>':'');
    else html=list(cut,ws,'<h2 class="sr">'+(S.show==='open'?'Open problems':'Resolved problems')+'</h2>');
    if(items.length>cut.length)html+='<div class="pr-more-w"><button type="button" class="btn" data-pr-more>'+UI.ic('down')+'<span class="bt">Show '+
      UI.n(Math.min(STEP,items.length-cut.length))+' more</span></button><span class="pr-left">'+UI.n(items.length-cut.length)+' not shown yet</span></div>';
    out.innerHTML=html;
    if(say){var st=host.querySelector('#pr-status');if(st)st.textContent=none||UI.pl(items.length,kind)+(ws.length?(items.length===1?' matches':' match'):'');}
    return shown;}
  /* the tab, chosen here or by a button in an empty state */
  function setShow(v,focusList){S.show=v;S.limit=STEP;save();
    [].forEach.call(host.querySelectorAll('[data-seg="pr-show"] [role=radio]'),function(b){var on=b.getAttribute('data-value')===v;
      b.setAttribute('aria-checked',String(on));b.tabIndex=on?0:-1;});
    draw(true);if(focusList){var b=host.querySelector('.pr-tg');UI.focus(b||host.querySelector('[data-seg="pr-show"] [aria-checked=true]'));}}
  /* open or close a card; the address follows the open one (#problems/0003), quietly */
  function toggle(id,on,user){var card=host&&host.querySelector('[data-pr="'+UI.cssq(id)+'"]'),it=UI.issue(id);if(!card||!it)return;
    on=on==null?!S.open[id]:!!on;S.open[id]=on;save();
    var btn=card.querySelector('.pr-tg'),body=card.querySelector('.pr-b');
    if(on&&!body.firstChild)body.innerHTML=story(it);
    card.classList.toggle('on',on);btn.setAttribute('aria-expanded',String(on));body.hidden=!on;
    if(on&&user&&!UI.reduced()){body.classList.add('pr-anim');setTimeout(function(){body.classList.remove('pr-anim');},700);}
    if(on)UI.go('problems',it.id,{replace:true,quiet:true});else if(UI.route&&UI.route.arg===it.id)UI.go('problems','',{replace:true,quiet:true});}
  /* #problems/0003: that card is shown (the tab and the search make way), open, then scrolled to and focused */
  function reveal(arg,route){var it=UI.issue(arg);if(!it)return null;
    if(S.q&&!hits(it,words(S.q)))S.q='';
    if(S.show==='open'&&!isOpen(it)||S.show==='done'&&isOpen(it))S.show='all';
    var L=lists(),k=L.all.indexOf(it);if(k>=S.limit)S.limit=k+1;
    S.open[it.id]=true;S.seeded=true;save();
    if(route&&(route.via!=='problems'||route.arg!==it.id))UI.go('problems',it.id,{replace:true,quiet:true});
    return it;}
  function render(el,arg,route){host=el;var L=lists();
    if(!S.show)S.show=L.open.length?'open':'all';
    var target=arg?reveal(arg,route):null;
    var head=UI.head({title:'Problems',lead:'What went wrong, what was tried, and where each one stands.'});
    if(!L.all.length){el.innerHTML=head+UI.empty({icon:'problems',title:'No problems recorded',text:'When something goes wrong, what was tried shows up here.'});return;}
    el.innerHTML=head+'<div class="pr-wrap">'+(arg&&!target?'<div class="callout pr-gone">'+UI.ic('info')+'<p class="callout-x">There is no '+E('Problem '+(/^#?\d+$/.test(arg)?+String(arg).replace('#',''):arg))+
        ' in this project\u2019s memory. Here are the ones there are.</p></div>':'')+
      '<div class="tools pr-tools">'+seg(L)+'<span class="sp"></span>'+UI.searchField({id:'pr-q',label:'Find a problem',placeholder:'Find a problem',value:S.q})+'</div>'+
      '<p class="sr" role="status" id="pr-status"></p><div class="pr-out"></div></div>';
    wire(el);draw(false);just=dict();
    if(target){var b=el.querySelector('[data-pr="'+UI.cssq(target.id)+'"] .pr-tg');if(b){b.setAttribute('data-autofocus','');want={id:target.id,smooth:false};}}}
  function update(el,arg,route){if(!arg)return;var before=S.show+'|'+S.q+'|'+S.limit,it=reveal(arg,route);if(!it)return;
    if(before!==S.show+'|'+S.q+'|'+S.limit){var inp=el.querySelector('#pr-q');if(inp)inp.value=S.q;setShow(S.show,false);}
    else toggle(it.id,true,false);
    want={id:it.id,smooth:true};}
  function wire(el){
    el.addEventListener('click',function(ev){var t=ev.target,b;if(!t.closest)return;
      if((b=t.closest('.pr-tg'))){toggle(b.getAttribute('data-id'),null,true);return;}
      if((b=t.closest('[data-pr-resolve]'))){UI.resolve(b.getAttribute('data-pr-resolve'));return;}
      if((b=t.closest('[data-pr-show]'))){setShow(b.getAttribute('data-pr-show'),true);return;}
      if((b=t.closest('[data-pr-edit]'))){UI.editMemory(b.getAttribute('data-pr-edit'));return;}
      if((b=t.closest('[data-pr-remove]'))){UI.removeMemory(b.getAttribute('data-pr-remove'));return;}
      if((b=t.closest('[data-pr-more]'))){var had=el.querySelectorAll('.pr-tg').length;S.limit+=STEP;draw(false);
        var all=el.querySelectorAll('.pr-tg');if(all[had])UI.focus(all[had]);}});
    el.addEventListener('ui:segmented',function(ev){if(ev.detail&&ev.detail.name==='pr-show')setShow(ev.detail.value,false);});
    var inp=el.querySelector('#pr-q');
    if(inp)inp.addEventListener('input',function(){clearTimeout(timer);timer=setTimeout(function(){S.q=inp.value;S.limit=STEP;save();draw(true);},120);});}
  /* after the page has moved (and project.js has focused what it focuses), the linked card comes into view */
  UI.listen('route',function(r){if(!want||!r||r.id!=='problems')return;var w=want;want=null;
    var a=document.activeElement;if(r.first&&a&&a!==document.body&&a.id!=='main')return;  /* a save put the focus back: keep it */
    var b=host&&host.querySelector('[data-pr="'+UI.cssq(w.id)+'"] .pr-tg');if(!b)return;
    UI.focus(b,true);b.closest('.pr-card').scrollIntoView({block:'start',behavior:w.smooth&&!UI.reduced()?'smooth':'auto'});});

  UI.section({id:'problems',label:'Problems',icon:'problems',hashes:['issues'],
    /* "2 open", or the total when none are open */
    count:function(D){var open=(D.counts||{}).open||0;return open?UI.n(open)+' open':(D.issues||[]).length;},
    render:render,update:update});

  /* ---------- the resolve flow: UI.resolve('0003') or UI.resolve(['0003','0004']), from any section ---------- */
  /* the server answers in developer words ("Issue #0003 is not open any more"): say "Problem 3" */
  function say(msg){return String(msg||'That did not work. Try again.').replace(/\bIssue #?(\d+)/g,function(m,n){return 'Problem '+(+n);})
    .replace(/#(\d{1,6})\b/g,function(m,n){return 'Problem '+(+n);});}
  function toastWords(list){var n=list.map(num);
    if(n.length===1)return 'Problem '+n[0]+' marked as resolved.';
    if(n.length<=4)return 'Problems '+n.slice(0,-1).join(', ')+' and '+n[n.length-1]+' marked as resolved.';
    return UI.n(n.length)+' problems marked as resolved.';}
  /* where the focus goes after the reload: each resolved problem (shown as resolved where it stays),
     then the next and the previous problem in the same list, then the page title (not for the parts that
     draw after a load: Tidy up calls UI.refocus() once its rows are back) */
  function focusKeys(list){var mine=dict(),keys=[];list.forEach(function(it){mine['pr:'+it.id]=1;keys.push('pr:'+it.id);});
    var els=[].slice.call(document.querySelectorAll('#app [data-focus-key^="pr:"]')).filter(function(el){return el.getClientRects().length;}),at=[];
    els.forEach(function(el,k){if(mine[el.getAttribute('data-focus-key')])at.push(k);});
    if(at.length){var k,a;
      for(k=at[at.length-1]+1;k<els.length;k++){a=els[k].getAttribute('data-focus-key');if(!mine[a]){keys.push(a);break;}}
      for(k=at[0]-1;k>=0;k--){a=els[k].getAttribute('data-focus-key');if(!mine[a]&&keys.indexOf(a)<0){keys.push(a);break;}}}
    if(!(UI.route&&(UI.route.id==='tidy'||UI.route.id==='code')))keys.push('title');
    return keys;}
  UI.resolve=function(issueIds){var seen=dict(),found=[];
    [].concat(issueIds==null?[]:issueIds).forEach(function(x){var it=UI.issue(x);if(it&&!seen[it.id]){seen[it.id]=1;found.push(it);}});
    var todo=found.filter(isOpen);
    if(!todo.length){UI.toast(found.length?(found.length===1?called(found[0])+' is already resolved.':'Those problems are already resolved.'):'There is no open problem to resolve.');return null;}
    var one=todo.length===1,uid=UI.uid('pr-rs');
    var quotes=todo.map(function(it){var op=openerOf(evsOf(it));
      return (one?'':'<p class="pr-qn">'+E(called(it))+'</p>')+'<blockquote class="quote">'+E(op&&op.text||it.title)+'</blockquote>';}).join('');
    return UI.dialog({title:one?'Mark '+called(todo[0])+' as resolved?':'Mark '+UI.n(todo.length)+' problems as resolved?',icon:'check',tone:'good',
      fields:[{type:'html',html:'<div class="pr-qs" id="'+uid+'-q">'+quotes+'</div>'},
        {name:'text',label:one?'How was it resolved?':'How were they resolved?',hint:one?'What fixed it, or why it no longer matters.':'What fixed them, or why they no longer matter.',
          required:one?'Write how it was resolved first.':'Write how they were resolved first.',rows:4},
        {type:'html',html:'<ul class="cons pr-cons" id="'+uid+'-c"><li>'+UI.ic('info')+'<span>'+(one?'Claude keeps this as the fix. A resolved problem cannot be reopened here.':
          'Claude keeps this as the fix for each of them. A resolved problem cannot be reopened here.')+'</span></li>'+
          '<li class="crit">'+UI.ic('warn')+'<span><b>This cannot be undone.</b></span></li></ul>'}],
      submit:'Mark as resolved',cancel:one?'Keep it open':'Keep them open',
      onOpen:function(ctl){ctl.el.setAttribute('aria-describedby',uid+'-q '+uid+'-c');},
      onSubmit:function(v){var ids=todo.map(function(it){return it.id;}),keys=focusKeys(todo);
        return UI.send('close',{issues:ids,text:v.text}).then(function(r){
          if(!r||!r.ok)return {ok:false,error:say(r&&r.error)};
          try{sessionStorage.setItem(JUST,JSON.stringify(ids));}catch(err){}
          /* the open tab shows the next open problem, not the resolved one: drop #problems/0003 */
          if(UI.route&&UI.route.id==='problems'&&UI.route.arg)try{history.replaceState(null,'',location.pathname+location.search+'#problems');}catch(err){}
          UI.done(toastWords(todo),keys);
          return new Promise(function(){});});}});};  /* the spinner stays until the page reloads */
})();
