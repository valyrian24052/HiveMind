/* The developer view's page furniture, shared by its two pages: the theme
   button, the live stamp and the tooltip. The helpers are in util.js. */
/* theme */
function setTheme(t){root.setAttribute('data-theme',t);try{localStorage.setItem('hm-theme',t);}catch(e){}}
document.getElementById('theme').onclick=function(){setTheme(root.getAttribute('data-theme')==='dark'?'light':'dark');};

/* the simple view: the same memory in plain words. The choice is kept in a
   cookie, so the server sends that view next time (server.view_of). */
function setView(v){document.cookie='hm-view='+v+';path=/;max-age=31536000;samesite=strict';location.reload();}
document.getElementById('to-simple').onclick=function(){setView('simple');};

/* always live: served from 127.0.0.1, re-read on every load */
function stamp(){document.getElementById('gen').textContent='rendered '+ago(DATA.generated);}
document.getElementById('status').classList.add('live');
document.getElementById('refresh').onclick=function(){location.reload();};
stamp();setInterval(stamp,30000);

/* one tooltip for every [data-tip] */
var tip=document.getElementById('tip');
document.addEventListener('mousemove',function(e){
  var t=e.target.closest?e.target.closest('[data-tip]'):null;
  if(!t){tip.style.opacity=0;return;}
  tip.textContent=t.getAttribute('data-tip');tip.style.opacity=1;
  var x=e.clientX+14,y=e.clientY+16;
  if(x+tip.offsetWidth>innerWidth-8)x=e.clientX-tip.offsetWidth-14;
  if(y+tip.offsetHeight>innerHeight-8)y=e.clientY-tip.offsetHeight-12;
  tip.style.transform='translate('+x+'px,'+y+'px)';});
document.addEventListener('scroll',function(){tip.style.opacity=0;},true);
