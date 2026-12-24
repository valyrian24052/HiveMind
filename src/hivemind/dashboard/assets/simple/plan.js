/* Plan (SPEC D11): plan.md as Claude keeps it, read-only (the plan has no
   write API). First the progress, "4 of 10 steps done" over a segmented
   meter (never a percentage), then the lanes Now, Next, Done and Not
   planned by the developer view's lane logic (project.js laneOf and
   planLanes): each `##` section goes to a lane by its heading; a heading
   that names none stays in the lane of the section before it, and the
   first goes to Now; when the headings fill fewer than two of its columns
   (now; next; done with not planned) the plan reads as one flow.
   UI.plan(text) gives the counts, the steps and the lanes to the sidebar,
   Overview and this section. Steps count only by the server's rule
   (UI.STEP and UI.stepWords, issue #0009), so every view shows the same
   numbers. Markdown goes through md() and inl(), which escape first.
   Classes start with .pl-. */
(function(){
  /* the developer view's lane words, read in this order so "Not planned" is not taken for "planned" */
  var LANE_WORDS=[
    ['dropped',/\b(not planned|won'?t do|will not|dropped|out of scope|rejected|cancell?ed|parked|abandoned|declined)\b/],
    ['done',/\b(shipped|done|completed?|finished|released|delivered|history|changelog|archived?)\b/],
    ['now',/\b(now|current(ly)?|in progress|doing|active|this (week|sprint|month)|today|wip|focus)\b/],
    ['next',/\b(next|later|soon|backlog|to ?do|planned|upcoming|ideas?|future|roadmap|someday|maybe|queue|proposals?)\b/]];
  function laneOf(title){
    var t=String(title).toLowerCase().replace(/[`*_]/g,'');
    for(var i=0;i<LANE_WORDS.length;i++)if(LANE_WORDS[i][1].test(t))return LANE_WORDS[i][0];
    return '';}
  var KEYS=['now','next','done','dropped'],NAME={now:'Now',next:'Next',done:'Done',dropped:'Not planned'};
  /* a section heading that only names its lane adds nothing under the lane's own name ("Shipped" is Done) */
  var SAME={now:['now'],next:['next','next steps','up next'],done:['done','shipped'],dropped:['not planned']};
  /* each lane's mark: in progress, not started, done; Not planned has its own (a struck circle) */
  var MARK={now:'progress',next:'new',done:'resolved'};
  var DROPPED='<svg class="st" viewBox="0 0 16 16" aria-hidden="true" focusable="false"><circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--ink-3)" stroke-width="1.5"/>'+
    '<path d="M5.3 8h5.4" stroke="var(--ink-3)" stroke-width="1.6" stroke-linecap="round"/></svg>';

  /* HiveMind's own template (storage.initial_plan): a fresh plan's placeholder lines and its note to
     the AI. They are not anyone's plan, so a plan made only of them shows as "No plan yet". */
  var HOLLOW=['loose thoughts, not yet committed to.','what we\'re working toward now. use - [ ] / - [x] checklists.',
    'queued, but not started.','move completed plans here so the top stays about the future.'];
  var TEMPLATE_NOTE=/^\s*>\s*Editable \*\*intent\*\* file/;
  var FENCE=/^\s*(```|~~~)/;
  function placeholder(l){var m=/^\s*([_*])(.+)\1\s*$/.exec(l);if(!m)return false;
    return HOLLOW.indexOf(m[2].replace(/`/g,'').replace(/[\u2018\u2019]/g,'\'').replace(/\s+/g,' ').trim().toLowerCase())>=0;}
  /* a block's lines without the template's lines; before the first section also without the
     document's own name ("# Quarterly Sales Forecast — plan": the page says Plan) */
  function clean(lines,top){var out=[],fence=false,quote=false,first=true;
    lines.forEach(function(l){
      if(FENCE.test(l)){fence=!fence;first=false;out.push(l);return;}
      if(fence){out.push(l);return;}
      if(top&&first&&l.trim()){first=false;var h=/^\s{0,3}#\s+(.*?)\s*#*\s*$/.exec(l);if(h&&/\bplan\b/i.test(h[1].replace(/[`*_]/g,'')))return;}
      if(quote){if(/^\s*>/.test(l))return;quote=false;}
      if(top&&TEMPLATE_NOTE.test(l)){quote=true;return;}
      if(!placeholder(l))out.push(l);});
    return out;}

  /* "#0003" in the plan reads "Problem 3", a link when the problem is known (as UI.text does); not in code */
  function refs(h){return h.split(/(<code>[\s\S]*?<\/code>|<pre>[\s\S]*?<\/pre>)/).map(function(part,i){
    return i%2?part:part.replace(/(^|[^&\w#])#(\d{1,6})\b/g,function(m,pre,num){
      var id=num.length<4?('000'+num).slice(-4):num,word='Problem '+(+num);
      if(UI.issue(id))return pre+'<a href="#problems/'+id+'" data-ref="'+id+'">'+word+'</a>';
      return num.length===4?pre+word:m;});}).join('');}
  /* md(), then: problem references in words, each checkbox as a status mark (read-only: a mark, never
     a control; a done step's open check is quieter than an open step), and headings one level under
     the lane's (or under the page's h1) */
  var HS={1:3,3:4,4:5};
  function prose(src,inLane){if(!String(src).trim())return '';
    var h=refs(md(src))
      .replace(/<span class="box" aria-hidden="true">\u2713<\/span>/g,'<span class="box" aria-hidden="true">'+UI.mark('worked')+'</span>')
      .replace(/<span class="box" aria-hidden="true"><\/span>/g,'<span class="box" aria-hidden="true">'+UI.mark('todo')+'</span>');
    return inLane?h.replace(/<(\/?)h([134])>/g,function(_,sl,n){return '<'+sl+'h'+HS[n]+'>';}):h.replace(/<(\/?)h1>/g,'<$1h2>');}
  function count(o,d){return [o?UI.n(o)+' open':'',d?UI.n(d)+' done':''].filter(Boolean).join(' \u00b7 ');}
  function bare(t){return String(t).replace(/[`*_]/g,'').replace(/\s+/g,' ').trim().replace(/[:.]+$/,'').toLowerCase();}
  function cap(t){return t.charAt(0).toUpperCase()+t.slice(1);}
  /* how a section is named inside its lane: nothing when its heading is the lane's name; the rest of
     "Now (code in dev/)" or a lone section's own heading as the lane's note; else a heading of its own */
  function label(key,sec,first,n){var same=SAME[key];
    if(same.indexOf(bare(sec.title))>=0)return first?{}:{h3:true};
    if(first){var m=new RegExp('^[\\s*_]*(?:'+same.join('|')+')[\\s*_]*([(:,|\\u2014\\u2013\\u00b7-])\\s*(.+)$','i').exec(sec.title);
      if(m){var rest=(m[1]==='('?m[2].replace(/\)\s*$/,''):m[2]).trim();if(rest)return {note:inl(cap(rest))};}
      if(n===1)return {note:inl(sec.title)};}
    return {h3:true};}

  function build(text){
    var lines=text.replace(/\r\n?/g,'\n').split('\n'),pre={lines:[],open:0,done:0},secs=[],cur=pre,fence=false,steps=[],open=0,done=0,stack=[];
    lines.forEach(function(l,k){
      if(FENCE.test(l))fence=!fence;
      var hd=!fence&&/^\s{0,3}##\s+(.*?)\s*#*\s*$/.exec(l);
      if(hd){cur={title:hd[1],lines:[],open:0,done:0};secs.push(cur);stack=[];return;}
      cur.lines.push(l);
      /* the list item a step sits under ("Board pack" for "Draft with the finance team") */
      var li=!fence&&/^(\s*)(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.*)$/.exec(l),parent='';
      if(li){var w=li[1].replace(/\t/g,'    ').length;while(stack.length&&stack[stack.length-1].w>=w)stack.pop();
        parent=stack.length?stack[stack.length-1].t:'';stack.push({w:w,t:li[2]});}
      else if(!fence&&l.trim()&&!/^\s/.test(l))stack=[];
      /* a step, by the server's rule: '- [ ]', '* [ ]', '+ [ ]', '1. [ ]' or '1) [ ]' (or [x]), at any depth */
      var m=UI.STEP.exec(l);if(!m||!UI.stepWords(m[2]))return;
      var dn=m[1]!==' ';if(dn){done++;cur.done++;}else{open++;cur.open++;}
      steps.push({text:m[2],done:dn,line:k,parent:parent,sec:cur});});
    var prev='now',cols={now:0,next:0,done:0};
    secs.forEach(function(sc){sc.lane=laneOf(sc.title)||prev;prev=sc.lane;cols[sc.lane==='dropped'?'done':sc.lane]=1;});
    var lanesOn=cols.now+cols.next+cols.done>=2;
    var out={lanes:[],open:open,done:done,intro:'',flow:'',empty:false,
      steps:steps.map(function(st){return {text:st.text,done:st.done,line:st.line,lane:lanesOn&&st.sec!==pre?st.sec.lane:'',parent:st.parent,html:''};})};
    try{
      out.steps.forEach(function(st){st.html=refs(inl(st.text));});
      var top=clean(pre.lines,true);
      secs.forEach(function(sc){sc.body=clean(sc.lines,false);sc.hollow=!sc.body.join('').trim();});
      if(lanesOn){
        out.intro=prose(top.join('\n'),false);
        KEYS.forEach(function(key){
          var all=secs.filter(function(sc){return sc.lane===key;}),list=all.filter(function(sc){return !sc.hollow;});if(!list.length)return;
          var o=0,d=0,note='',html='',counted=list.filter(function(sc){return sc.open+sc.done;}).length;
          all.forEach(function(sc){o+=sc.open;d+=sc.done;});
          list.forEach(function(sc,i){var lb=label(key,sc,i===0,list.length);if(lb.note)note=lb.note;
            if(lb.h3)html+='<h3 class="pl-sh">'+inl(sc.title)+(counted>1&&sc.open+sc.done?'<span class="pl-c">'+count(sc.open,sc.done)+'</span>':'')+'</h3>';
            html+=prose(sc.body.join('\n'),true);});
          out.lanes.push({key:key,title:NAME[key],open:o,done:d,html:html,note:note,href:UI.href('plan',key)});});
      }else{
        var flow=top.slice();secs.forEach(function(sc){if(!sc.hollow)flow=flow.concat(['','## '+sc.title],sc.body);});
        out.flow=prose(flow.join('\n'),false);}
      out.empty=!out.lanes.length&&!out.intro&&!out.flow;
    }catch(err){setTimeout(function(){throw err;});
      /* never lose the plan: show it as plain text */
      out.lanes=[];out.intro='';out.flow=text.trim()?'<pre>'+E(text)+'</pre>':'';out.empty=!out.flow;}
    return out;}

  /* UI.plan(text) -> {lanes:[{key, title, open, done, html, note, href}], steps:[{text, done, line,
     lane, parent, html}], open, done, next, intro, flow, empty}. `next` is the step to name as the
     next one (Overview's "next plan step"): the first open step in Now, else in Next, else the first
     open one that is not under Not planned; null when there is none. `lanes` is empty when the plan
     reads as one flow. Read once per text; each call gets its own copy, so a caller may change it. */
  var memo={text:null,val:null},RANK={now:0,next:1};
  function copy(o){var c={};for(var k in o)if(Object.prototype.hasOwnProperty.call(o,k))c[k]=o[k];return c;}
  function nextOf(steps){var best=null,rank=2;
    steps.forEach(function(st){if(st.done||st.lane==='dropped')return;
      var r=RANK.hasOwnProperty(st.lane)?RANK[st.lane]:2;if(!best||r<rank){best=st;rank=r;}});
    return best;}
  UI.plan=function(text){text=String(text==null?'':text);
    if(memo.text!==text){memo.val=build(text);memo.text=text;}var v=memo.val,steps=v.steps.map(copy);
    return {lanes:v.lanes.map(copy),steps:steps,open:v.open,done:v.done,next:nextOf(steps),intro:v.intro,flow:v.flow,empty:v.empty};};

  /* ---------- the section ---------- */
  function sum(d,t){if(d>=t)return t===1?'<b>1 of 1</b> step done':'<b>All '+UI.n(t)+'</b> steps done';
    return '<b>'+UI.n(d)+' of '+UI.n(t)+'</b> '+(t===1?'step':'steps')+' done';}
  function lane(ln){var id='pl-h-'+ln.key;
    return '<section class="sec pl-lane pl-'+ln.key+'" aria-labelledby="'+id+'"><div class="sec-h">'+
      '<span class="pl-mk">'+(ln.key==='dropped'?DROPPED:UI.mark(MARK[ln.key]))+'</span><h2 id="'+id+'">'+E(ln.title)+'</h2>'+
      (ln.open+ln.done?'<span class="c">'+count(ln.open,ln.done)+'</span>':'')+'</div>'+
      (ln.note?'<p class="sec-sub pl-ln">'+ln.note+'</p>':'')+'<div class="prose pl-body">'+ln.html+'</div></section>';}
  /* the meter fills in once a session (never under reduced motion) */
  function reveal(el){var top=el.querySelector('.pl-top');if(!top||UI.reduced())return;
    var key='hm-pl-shown:'+(UI.D.id||'');try{if(sessionStorage.getItem(key))return;sessionStorage.setItem(key,'1');}catch(err){return;}
    var on=top.querySelectorAll('.meter i.on'),step=Math.min(70,520/Math.max(1,on.length));
    [].forEach.call(on,function(seg,i){seg.style.animationDelay=Math.round(i*step)+'ms';});top.classList.add('pl-in');}

  UI.section({id:'plan',label:'Plan',icon:'plan',hashes:[],
    /* "6 to do": every unchecked step, written '- [ ]', '* [ ]', '+ [ ]', '1. [ ]' or '1) [ ]' */
    count:function(D){var p=UI.plan(D.plan);return p.open?UI.n(p.open)+' to do':(p.done?'All done':'');},
    /* #plan, or #plan/now (next, done, dropped) to open at a lane */
    render:function(el,arg,route){
      var p=UI.plan(UI.D.plan),total=p.open+p.done,h=UI.head({title:'Plan',lead:'Claude keeps the plan. To change it, ask Claude.'});
      if(p.empty){el.innerHTML=h+UI.empty({icon:'plan',title:'No plan yet.',text:'Ask Claude to write one for this project.'});return;}
      var body=total?'<div class="pl-top'+(p.done>=total?' full':'')+'"><p class="sentence pl-sum">'+sum(p.done,total)+'</p>'+UI.meter(p.done,total,{noText:true})+'</div>':'';
      if(p.intro)body+='<div class="prose pl-intro">'+p.intro+'</div>';
      if(p.lanes.length){
        var main=p.lanes.filter(function(ln){return ln.key==='now'||ln.key==='next';}),side=p.lanes.filter(function(ln){return ln.key==='done'||ln.key==='dropped';});
        body+='<div class="pl-lanes'+(main.length&&side.length?' two':'')+'">'+(main.length?'<div class="pl-main">'+main.map(lane).join('')+'</div>':'')+
          (side.length?'<div class="pl-side">'+side.map(lane).join('')+'</div>':'')+'</div>';}
      else body+='<div class="prose pl-flow">'+p.flow+'</div>';
      el.innerHTML=h+'<div class="pl">'+body+'</div>';
      reveal(el);
      var at=String(arg||'').toLowerCase().replace(/^not-planned$/,'dropped'),go=KEYS.indexOf(at)>=0&&el.querySelector('#pl-h-'+at);
      if(go){go.setAttribute('data-autofocus','');setTimeout(function(){if(!document.contains(go))return;UI.focus(go,true);go.scrollIntoView({block:'start'});},0);}}});
})();
