(function(){
'use strict';
var root=document.documentElement;
// theme
document.getElementById('theme').addEventListener('click',function(){
  var t=root.dataset.theme==='light'?'dark':'light';root.dataset.theme=t;
  try{localStorage.setItem('bb-theme',t);}catch(e){}
});
// mobile menu
var navEl=document.querySelector('.nav'),menuBtn=document.getElementById('menu');
if(menuBtn){
  menuBtn.addEventListener('click',function(){var o=navEl.classList.toggle('open');menuBtn.setAttribute('aria-expanded',o?'true':'false');});
  document.querySelectorAll('.links a').forEach(function(a){a.addEventListener('click',function(){navEl.classList.remove('open');menuBtn.setAttribute('aria-expanded','false');});});
}
// GitHub link placeholder: set once, in one place
var GITHUB='https://github.com/osimodev/boxbrowse';
document.querySelectorAll('[data-github]').forEach(function(a){a.href=GITHUB;});
document.querySelectorAll('[data-github-path]').forEach(function(a){a.href=GITHUB+'/'+a.dataset.githubPath;});
// copy buttons
document.addEventListener('click',function(e){
  var b=e.target.closest('.copy');if(!b)return;
  var host=b.closest('[data-copy]')||b.parentElement.querySelector('[data-copy]');
  if(!host)return;
  var txt=host.getAttribute('data-copy');
  var done=function(){var o=b.textContent;b.textContent='Copied';setTimeout(function(){b.textContent=o;},1200);};
  if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(txt).then(done,done);}else{done();}
});
// install tabs
document.querySelectorAll('[data-tabs]').forEach(function(box){
  box.querySelectorAll('[data-tab]').forEach(function(btn){
    btn.addEventListener('click',function(){
      box.querySelectorAll('[data-tab]').forEach(function(x){x.setAttribute('aria-selected',x===btn?'true':'false');});
      box.querySelectorAll('[data-pane]').forEach(function(p){p.hidden=p.dataset.pane!==btn.dataset.tab;});
    });
  });
});
// bars animate when visible
var bars=document.querySelector('.bars');
if(bars){
  if('IntersectionObserver' in window){
    new IntersectionObserver(function(en,ob){en.forEach(function(x){if(x.isIntersecting){bars.classList.add('on');ob.disconnect();}});},{threshold:.3}).observe(bars);
  }else bars.classList.add('on');
}
// terminal demos. Each line: [kind, text]. kind 'c' = typed command, 'o' = output (instant), 'p' = pause
var DEMOS=[
 [['c','boxbrowse open https://example-shop.test/orders'],
  ['o','URL: https://example-shop.test/orders\nTitle: Orders\n<span class="t-s">★ [4]</span> link "#1000000001"\n  [5] link "#1000000002"\n  [6] textbox "Search your orders"\n  [7] button "Filter"\n  [9] link "Settings"'],
  ['c','boxbrowse click "@#1000000001"'],
  ['o','clicked [4] link "#1000000001"\n<span class="t-g">+ [21]</span> button "Reply"\n<span class="t-g">+ [22]</span> button "Get postage labels"\n<span class="t-d">▣ dialog: Order details</span>'],
  ['c','boxbrowse read --fields'],
  ['o','order_number: 1000000001\nbuyer: Jane Example\npersonalisation: Alex &amp; Sam'],
  ['c','boxbrowse click "@Reply"'],
  ['o','clicked [21] button "Reply"\n<span class="t-g">+ [30]</span> textbox "Type your reply"\n<span class="t-d">done in 0.4 s, no screenshots</span>']],
 [['c','boxbrowse snap --mode learned'],
  ['o','URL: https://example-shop.test/orders  <span class="t-d">(learned view)</span>\n<span class="t-s">★ [4]</span> link "#1000000001"\n<span class="t-s">★ [21]</span> button "Reply"\n<span class="t-s">★ [22]</span> button "Get postage labels"\n  [31] button "Pay now"   <span class="t-d">(hard stop, never hidden)</span>\n<span class="t-d">187 other elements hidden (snap --all to see them)</span>'],
  ['c','boxbrowse habits'],
  ['o','#1  x7  avg 3.1 s   open /orders?order_id=$num1 → click "Reply" → type "Type your reply" $msg\n#2  x4  avg 1.9 s   open /orders → find "$num1"'],
  ['c','boxbrowse macro save reply --from-habit 1'],
  ['o','wrote flows/reply.txt and flows/reply.py <span class="t-d">(hard stops kept, no --confirm)</span>'],
  ['c','boxbrowse run reply num1=1000000002 msg="Hi Jane, thanks!"'],
  ['o','1/3 open ... 1.5 s\n2/3 click "Reply" ... 0.5 s\n3/3 type ... 0.3 s\n<span class="t-g">done in 2.3 s</span>']],
 [['c','boxbrowse click "Pay now"'],
  ['o','<span class="t-r">HARD STOP</span> target matches "pay" in [31] button "Pay now".\nRe-run with --confirm only if the owner approved this exact step.\n<span class="t-d">exit code 3</span>'],
  ['c','boxbrowse type 40 "hello" --enter'],
  ['o','typed "hello" into [40] "Message"\n<span class="t-r">HARD STOP</span> Enter would submit a form containing "Send message".'],
  ['c','boxbrowse run checkout-flow'],
  ['o','1/5 open ... ok\n2/5 click "Add to basket" ... ok\n<span class="t-r">3/5 HARD STOP</span> click "Place order"\n<span class="t-d">stopped. A flow never carries --confirm.</span>']]
];
var body=document.getElementById('term-body'),tabs=document.querySelectorAll('[data-demo]');
var reduce=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
var token=0,cur=0,timer=null;
function sleep(ms,t){return new Promise(function(r){timer=setTimeout(function(){r(t===token);},ms);});}
function esc(s){return s;}
function renderStatic(i){body.innerHTML=DEMOS[i].map(function(l){return l[0]==='c'?'<span class="t-p">$</span> '+l[1].replace(/&/g,'&amp;').replace(/</g,'&lt;'):l[1];}).join('\n')+'\n<span class="t-p">$</span> ';}
async function play(i){
  var t=++token;clearTimeout(timer);cur=i;body.innerHTML='';
  if(reduce){renderStatic(i);return;}
  var html='';
  for(var k=0;k<DEMOS[i].length;k++){
    var ln=DEMOS[i][k];
    if(ln[0]==='c'){
      var txt=ln[1],shown='';
      for(var c=0;c<txt.length;c++){
        shown+=txt[c];
        body.innerHTML=html+'<span class="t-p">$</span> '+shown.replace(/&/g,'&amp;').replace(/</g,'&lt;')+'<span class="cursor"></span>';
        if(!await sleep(16+Math.random()*22,t))return;
      }
      html+='<span class="t-p">$</span> '+txt.replace(/&/g,'&amp;').replace(/</g,'&lt;')+'\n';
      body.innerHTML=html;
      if(!await sleep(260,t))return;
    }else{
      html+=ln[1]+'\n';body.innerHTML=html;
      if(!await sleep(900,t))return;
    }
  }
  body.innerHTML=html+'<span class="t-p">$</span> <span class="cursor"></span>';
  if(!await sleep(4200,t))return;
  var n=(i+1)%DEMOS.length;select(n);
}
function select(i){tabs.forEach(function(b,j){b.setAttribute('aria-selected',j===i?'true':'false');});play(i);}
tabs.forEach(function(b){b.addEventListener('click',function(){select(+b.dataset.demo);});});
// start when visible
if('IntersectionObserver' in window){
  var started=false;
  new IntersectionObserver(function(en){en.forEach(function(x){
    if(x.isIntersecting&&!started){started=true;play(0);}
    else if(!x.isIntersecting&&started){token++;clearTimeout(timer);}
    else if(x.isIntersecting&&started){play(cur);}
  });},{threshold:.2}).observe(document.getElementById('term'));
}else play(0);
})();
