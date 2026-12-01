/* UX05: the agent panels' open / collapsed choice, applied before first paint (no layout shift). A collapsed panel opens
   again by itself only for something new: a new operation, or a new stalled / failed one. */
window.__agentPrefs=function(scope){var K='studio.agent.prefs',p={};try{p=JSON.parse(localStorage.getItem(K)||'{}')}catch(e){}
(scope||document).querySelectorAll('details[data-pref]').forEach(function(d){var pr=p[d.dataset.pref],open=d.dataset.default==='open';
if(pr){var now=(d.dataset.ids||'').split(',').filter(Boolean),seen=(pr.ids||'').split(',').filter(Boolean);
var fresh=now.some(function(x){return seen.indexOf(x)<0});open=pr.state==='open'?true:(fresh?open:false)}
d.open=open;
var sm=d.querySelector(':scope > summary');if(sm&&!sm._bound){sm._bound=true;sm.addEventListener('click',function(){var st=d.open?'closed':'open';
try{var q=JSON.parse(localStorage.getItem(K)||'{}');q[d.dataset.pref]={state:st,ids:d.dataset.ids||''};localStorage.setItem(K,JSON.stringify(q))}catch(e){}})}})};
