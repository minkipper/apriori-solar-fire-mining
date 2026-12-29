const {chromium}=require('playwright-core');const {spawn}=require('child_process');const path=require('path');const fs=require('fs');
(async()=>{let fail=0,sv,b;const out=path.join(__dirname,'out');fs.mkdirSync(out,{recursive:true});const say=(n,ok,x='')=>{console.log(ok?'[ok]  ':'[FAIL]',n,x);if(!ok)fail++};
try{sv=spawn('python',['server_lsh.py','--no-browser','--port','8040'],{cwd:path.join(__dirname,'..','..','final'),stdio:'ignore'});
b=await chromium.launch({channel:'chrome'});
for(const [kind,o] of [['PC',{viewport:{width:1440,height:900}}],['mobile',{viewport:{width:390,height:800},isMobile:true,hasTouch:true}]]){
const c=await b.newContext({...o,timezoneId:'Asia/Seoul',locale:'ko-KR'});const p=await c.newPage();p.setDefaultTimeout(9000);const errs=[],ext=[];p.on('pageerror',e=>errs.push(e.message));p.on('console',m=>m.type()==='error'&&errs.push(m.text()+' '+m.location().url));p.on('request',r=>{if(!r.url().startsWith('http://localhost:8040/'))ext.push(r.url())});
for(let i=0;i<60;i++){try{await p.goto('http://localhost:8040/index_lsh.html');break}catch{await new Promise(r=>setTimeout(r,150))}}
const t=Date.now();await p.waitForFunction(()=>performance.getEntriesByType('resource').some(e=>e.name.includes('/tile')));await p.waitForTimeout(2500);
say(kind+' tiles',true,JSON.stringify(await p.evaluate(()=>performance.getEntriesByType('resource').filter(e=>e.name.includes('/tile')).map(e=>Math.round(e.responseEnd)))));
await p.fill('#search-input','조치원역');await p.click('#btn-search');await p.locator('.sr-item strong').first().click();await p.waitForTimeout(1500);say(kind+' card',await p.isVisible('#ic-score'),await p.innerText('#ic-score'));
await p.screenshot({path:path.join(out,kind+'_card.png')});
await p.click('[data-view=sim]');await p.waitForTimeout(1500);await p.screenshot({path:path.join(out,kind+'_sim.png')});
say(kind+' no page errors',!errs.length,errs.join(' | '));say(kind+' no outside requests',!ext.length,ext.join(' '));await c.close()}
await new Promise(r=>setTimeout(r,9000));
for(const host of ['localhost','127.0.0.1','localhost','127.0.0.1','localhost','127.0.0.1']){const q=await b.newPage({viewport:{width:1440,height:900}});const t=Date.now();await q.goto(`http://${host}:8040/index_lsh.html`);await q.waitForFunction(()=>performance.getEntriesByType('resource').filter(e=>e.name.includes('/tile')).length>=4);console.log('      first screen',host,Date.now()-t,'ms');await q.close()}
}catch(e){say('run',false,e.message)}finally{sv&&sv.kill();b&&await b.close()}process.exit(fail?1:0)})()
