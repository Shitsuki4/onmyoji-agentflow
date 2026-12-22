"""Local web panel (standard library only). Binds to 127.0.0.1 by default.

Every POST must carry the per-process token in the ``X-OAF-Token`` header; the
page receives it when it is loaded, so other websites cannot drive the panel.
API keys are never shown or accepted here (use ``oaf key set``).
"""
from __future__ import annotations

import json
import ipaddress
import secrets
import socket
import threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from .log import logger

PAGE = r"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>onmyoji-agentflow</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{font-family:system-ui,"Microsoft YaHei",sans-serif;margin:0;background:#f6f6f4;color:#222}
header{background:#2d2a26;color:#fff;padding:10px 16px}main{display:grid;grid-template-columns:1fr 1fr;gap:12px;padding:12px}
section{background:#fff;border-radius:8px;padding:12px;box-shadow:0 1px 2px #0002}h2{font-size:15px;margin:0 0 8px}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{border-bottom:1px solid #eee;padding:4px;text-align:left}
button{margin:2px;padding:4px 10px}.warn{color:#b45309}.err{color:#b91c1c}.ok{color:#15803d}pre{white-space:pre-wrap;font-size:12px}
@media(max-width:900px){main{grid-template-columns:1fr}}</style></head><body>
<header>onmyoji-agentflow 本机面板 <span id=connection role=status aria-live=polite>正在连接…</span></header><main>
<section><h2>运行</h2><div><label>工作流 <select id=wf onchange="renderParams()"></select></label> <label>实例 <select id=inst></select></label></div>
<div id=params></div>
<div><button onclick="run('run')">运行</button><button onclick="run('observe')">观察模式 30 秒</button>
<button onclick="run('trial')">试跑 30 步</button><button onclick=stopRun()>停止</button></div>
<div><label>计划 <select id=plan><option value=daily>日常</option><option value=weekly>周常</option><option value=all>日常 + 周常</option></select></label>
轮数 <input id=rounds type=number min=1 value=1 style=width:70px> 时长（小时） <input id=hours type=number min=.1 step=.5 style=width:70px placeholder=不限>
<button onclick="marathon('preview')">预览计划</button><button onclick="marathon('start')">启动计划</button>
<button onclick="resumePlan()">恢复选中记录</button> <select id=resume-job aria-label="选择要恢复的计划记录"></select>
<button onclick="stopRun('after_battle')">当前战斗结束后停</button><button onclick="stopRun('immediate')">立即停输入</button></div><pre id=running></pre><pre id=plan-result></pre></section>
<section><h2>当前画面与寄养</h2><button onclick="snapshot()">刷新截图</button><img id=screen alt="点击刷新截图查看当前界面" style="width:100%;max-height:380px;object-fit:contain"><pre id=foster></pre></section>
<section><h2>今日 / 本周任务</h2><button onclick="scanTasks()">重新扫描进度</button><button onclick="showDailyReport()">本地完成报告</button><table id=tasks></table><pre id=report></pre></section>
<section><h2>游戏资源预算</h2><p>消耗按输入尝试保守计入；游戏实读余额和回执单独显示。</p><table id=resources></table><pre id=balances></pre></section>
<section><h2>界面样本与回放</h2><select id=sample onchange="selectSample()"></select><button onclick="replaySamples()">回放此工作流</button><img id=sampleimg alt="选择样本" style="width:100%"><textarea id=annotation rows=5 style="width:100%" placeholder='{"state":null,"note":"未知界面，不允许点击","allowed_actions":[]}'></textarea><button onclick="saveAnnotation()">保存标注</button><pre id=replay></pre></section>
<section><h2>账号档案</h2><p>只读面板值；改御魂后逐件记录新截图，核对最终出手顺序。</p><input id=team placeholder="队伍名"><input id=member placeholder="式神名"><input id=speed type=number step=.01 placeholder="实际面板速度"><input id=crit type=number step=.01 placeholder="暴击百分比"><input id=evidence placeholder="核对截图路径"><button onclick="recordStats()">记录已核对值</button><button onclick="checkTeam()">核对出手顺序</button><pre id=account></pre></section>
<section><h2>待确认</h2><div id=pending>无</div><h2>改动</h2><div id=changes></div></section>
<section><h2>最近运行</h2><table id=runs></table></section>
<section><h2>上游同步</h2><div><button onclick="sync('run')">立即同步</button><button onclick="sync('force')">强制重新转换</button>
<button onclick="sync('check')">只检查更新</button><button onclick="rollback()">回滚上一版转换</button>
<span id=syncsched></span></div><pre id=syncstate></pre><table id=syncs></table><pre id=syncreport></pre></section>
<section><h2>大模型用量</h2><pre id=budget></pre><h2>事件</h2><table id=events></table></section>
</main><script>
const T="__TOKEN__";const $=s=>document.querySelector(s);
let meta={},sampleRows=[];
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let refreshing=false;
async function api(p,b){const headers={'X-OAF-Token':T};if(b)headers['Content-Type']='application/json';const r=await fetch(p,b?{method:'POST',headers,body:JSON.stringify(b)}:{headers,cache:'no-store'});let data;try{data=await r.json()}catch{throw new Error('HTTP '+r.status)}if(!r.ok||data.error)throw new Error(data.error||'HTTP '+r.status);return data}
function showError(error){$('#connection').textContent='连接或操作失败：'+(error?.message||error);$('#connection').className='err'}
async function init(){try{const d=await api('/api/meta');meta=d;$('#wf').innerHTML=d.workflows.map(w=>{const a=d.workflow_details?.[w]?.activity;return `<option value="${esc(w)}" ${a?.available===false?'disabled':''}>${esc(w)}${a?.available===false?'（'+esc(a.reason||'不可运行')+'）':''}</option>`}).join('');
$('#inst').innerHTML=d.instances.map(w=>`<option>${esc(w)}</option>`).join('');renderParams();$('#connection').textContent='已连接';$('#connection').className='ok';await refresh();setInterval(refresh,5000)}catch(error){showError(error)}}
function renderParams(){const wf=$('#wf').value,specs=meta.parameters?.[wf]||{};$('#params').innerHTML=Object.entries(specs).map(([name,spec])=>{const label=esc(spec.desc||name),value=spec.default,kind=String(spec.type||typeof value).toLowerCase();let control;if(spec.choices){control=`<select data-param="${esc(name)}">${spec.choices.map(choice=>`<option value="${encodeURIComponent(JSON.stringify(choice))}" ${JSON.stringify(choice)===JSON.stringify(value)?'selected':''}>${esc(choice)}</option>`).join('')}</select>`}else if(['bool','boolean'].includes(kind)){control=`<input data-param="${esc(name)}" type=checkbox ${value?'checked':''}>`}else{const type=['int','integer','float','number'].includes(kind)?'number':'text';control=`<input data-param="${esc(name)}" type=${type} value="${esc(value)}" ${spec.min!==undefined?`min="${spec.min}"`:''} ${spec.max!==undefined?`max="${spec.max}"`:''} ${['int','integer'].includes(kind)?'step=1':''}>`}return `<label>${label} ${control}</label> `}).join('')||'<span>此工作流使用默认参数</span>'}
function readParams(){const out={};for(const el of $('#params').querySelectorAll('[data-param]')){let value;if(el.type==='checkbox')value=el.checked;else if(el.tagName==='SELECT')value=JSON.parse(decodeURIComponent(el.value));else if(el.type==='number')value=el.value==''?null:(el.step==='1'?parseInt(el.value,10):Number(el.value));else value=el.value;out[el.dataset.param]=value}return out}
async function refresh(){if(refreshing)return;refreshing=true;try{const d=await api('/api/status');$('#connection').textContent='已连接';$('#connection').className='ok';
$('#runs').innerHTML='<tr><th>#</th><th>工作流</th><th>实例</th><th>执行 / 业务</th><th>证据与原因</th></tr>'+d.runs.map(r=>{const s=JSON.parse(r.summary||'{}');return `<tr><td>${r.id}</td><td>${esc(r.workflow)}</td><td>${esc(r.instance)}</td><td class=${s.business_ok?'ok':r.status=='failed'?'err':'warn'}>${esc(r.status)} / ${esc(s.business_result||'unknown')}</td><td>${esc(r.reason)} <a href="#" onclick="openImage('/api/image?run=${r.id}');return false">截图</a></td></tr>`}).join('');
$('#pending').innerHTML=d.pending.length?d.pending.map(c=>`<div class=warn>#${c.id} ${esc(c.category)}：${esc(c.detail)} <button onclick="decide(${c.id},true)">同意</button><button onclick="decide(${c.id},false)">拒绝</button></div>`).join(''):'无';
$('#changes').innerHTML=d.changes.map(c=>`<div>#${c.id} ${esc(c.workflow)} ${esc(c.kind)} <b>${esc(c.status)}</b> ${esc(c.note)} ${c.status=='waiting_user'?`<button onclick="approve(${c.id})">批准合并</button>`:''}</div>`).join('')||'无';
$('#syncstate').textContent=d.sync.running?('正在同步…'+(d.sync.running_started||'')):(d.sync.last_check||'');
if(d.activities){for(const [name,a] of Object.entries(d.activities)){const o=[...$('#wf').options].find(x=>x.value===name);if(o){o.disabled=a.available===false;o.textContent=name+(a.available===false?'（'+(a.reason||'不可运行')+'）':'')}}}
$('#syncsched').textContent=d.sync.schedule.enabled?`定时同步：每 ${d.sync.schedule.interval_hours} 小时`:'定时同步：关（config.yaml upstream.schedule）';
$('#syncs').innerHTML='<tr><th>#</th><th>时间</th><th>结果</th><th>上游提交</th><th>说明</th></tr>'+d.sync.history.map(s=>`<tr><td>${s.id}</td><td>${new Date(s.started*1000).toLocaleString()}</td><td class=${['failed','broken'].includes(s.status)?'err':['waiting_user','repair_waiting'].includes(s.status)?'warn':'ok'}>${esc(s.status)}</td><td>${Object.entries(s.upstream||{}).filter(([k,v])=>typeof v=='object').map(([k,v])=>esc(k+' '+String(v.commit||'').slice(0,7))).join('<br>')}</td><td>${esc(s.summary)} <a href=# onclick="showReport(${s.id});return false">报告</a></td></tr>`).join('');
$('#budget').textContent=JSON.stringify(d.budget,null,1);$('#running').textContent=JSON.stringify(d.running,null,1);
if(d.marathons?.length)$('#running').textContent+='\n日常计划：'+JSON.stringify(d.marathons,null,1);
$('#running').textContent+='\n设备：'+JSON.stringify(d.devices,null,1);
$('#tasks').innerHTML='<tr><th>范围</th><th>任务</th><th>进度</th><th>状态</th><th>证据</th></tr>'+d.tasks.map(row=>`<tr><td>${esc(row.scope)}</td><td>${esc(row.evidence?.label||row.task_key)}</td><td>${row.current??'?'} / ${row.target??'?'}</td><td>${esc(row.status)} ${row.verified?'已实读':'未核对'}</td><td>${row.evidence?.screenshot?`<a href="#" onclick="openImage('/api/image?task=${row.id}');return false">截图</a>`:''}</td></tr>`).join('');
$('#resources').innerHTML='<tr><th>资源</th><th>日限额</th><th>最低保留</th><th>已用估计 / 预留</th></tr>'+Object.entries(d.game_budgets||{}).map(([key,value])=>`<tr><td>${esc(key)}</td><td>${value.daily_limit??'不限'}</td><td>${value.reserve??0}</td><td>${d.resources[key]?.used??0} / ${d.resources[key]?.reserved??0}</td></tr>`).join('');
$('#balances').textContent=JSON.stringify(d.balances,null,1);
$('#foster').textContent=d.foster.length?d.foster.map(row=>`${row.status} ${row.stars??'?'}星 ${row.card_type??'卡型未核对'} 到期：${row.due?new Date(row.due*1000).toLocaleString():'未知'}`).join('\n'):'没有已核对的有效寄养；不代表游戏中一定为空';
const selected=$('#sample').value;sampleRows=d.samples;$('#sample').innerHTML='<option value="">选择样本</option>'+sampleRows.map(row=>`<option value="${row.id}">#${row.id} ${esc(row.workflow)} ${row.annotation?'已标注':'待标注'}</option>`).join('');$('#sample').value=selected;
$('#resume-job').innerHTML=(d.marathons||[]).map(job=>`<option value="${job.id}">#${job.id} ${esc(job.status)} ${esc(job.instance)} ${esc(job.stop_reason||'')}</option>`).join('')||'<option value="">无计划记录</option>';
$('#events').innerHTML=d.events.map(e=>`<tr><td>${new Date(e.ts*1000).toLocaleTimeString()}</td><td class=${e.level=='error'?'err':e.level=='warn'?'warn':''}>${esc(e.message)}</td></tr>`).join('')}catch(error){showError(error)}finally{refreshing=false}}
async function run(mode){try{const r=await api('/api/run',{workflow:$('#wf').value,instance:$('#inst').value,mode,params:readParams()});if(r.error)throw new Error(r.error);await refresh()}catch(error){showError(error)}}
async function stopRun(mode='immediate'){try{await api('/api/stop',{instance:$('#inst').value,mode});await refresh()}catch(error){showError(error)}}
async function marathon(action){try{const rounds=+$('#rounds').value,hours=$('#hours').value;const r=await api('/api/marathon',{action,instance:$('#inst').value,plan:$('#plan').value,rounds:action=='start'?(rounds||1):undefined,hours:action=='start'&&hours?+hours:undefined});$('#plan-result').textContent=JSON.stringify(r,null,2);await refresh()}catch(error){showError(error)}}
async function resumePlan(){try{const r=await api('/api/marathon',{action:'resume',job_id:+$('#resume-job').value,rounds:+$('#rounds').value||1,hours:$('#hours').value?+$('#hours').value:undefined});$('#plan-result').textContent=JSON.stringify(r,null,2);await refresh()}catch(error){showError(error)}}
async function snapshot(){try{const r=await fetch('/api/screenshot?instance='+encodeURIComponent($('#inst').value),{headers:{'X-OAF-Token':T},cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);$('#screen').src=URL.createObjectURL(await r.blob())}catch(error){showError(error)}}
async function scanTasks(){const r=await api('/api/run',{workflow:'task_scan',instance:$('#inst').value,mode:'run',params:{}});if(r.error)alert(r.error);refresh()}
async function showDailyReport(){$('#report').textContent=JSON.stringify(await api('/api/report'),null,2)}
async function selectSample(){const row=sampleRows.find(row=>row.id==$('#sample').value);if(!row)return;try{const r=await fetch('/api/image?sample='+row.id,{headers:{'X-OAF-Token':T},cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);$('#sampleimg').src=URL.createObjectURL(await r.blob());$('#annotation').value=row.annotation||JSON.stringify({state:null,note:'',allowed_actions:[]},null,2)}catch(error){showError(error)}}
async function openImage(path){try{const r=await fetch(path,{headers:{'X-OAF-Token':T},cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);$('#screen').src=URL.createObjectURL(await r.blob());$('#screen').scrollIntoView({behavior:'smooth',block:'center'})}catch(error){showError(error)}}
async function saveAnnotation(){try{const r=await api('/api/samples/annotate',{id:+$('#sample').value,annotation:JSON.parse($('#annotation').value)});if(r.error)alert(r.error);refresh()}catch(error){alert(error.message)}}
async function replaySamples(){const row=sampleRows.find(row=>row.id==$('#sample').value);if(row)$('#replay').textContent=JSON.stringify(await api('/api/samples/replay',{workflow:row.workflow}),null,2)}
async function recordStats(){const r=await api('/api/account',{action:'record',team:$('#team').value,member:$('#member').value,speed:+$('#speed').value,crit:+$('#crit').value,evidence:{screenshot:$('#evidence').value,source:'panel_read'}});$('#account').textContent=JSON.stringify(r,null,2)}
async function checkTeam(){$('#account').textContent=JSON.stringify(await api('/api/account',{action:'check',team:$('#team').value}),null,2)}
async function decide(id,yes){await api('/api/confirm',{id,approve:yes});refresh()}
async function approve(id){const r=await api('/api/approve',{id});if(r.error)alert(r.error);refresh()}
async function sync(kind){const r=await api('/api/sync',{action:kind});if(r.error)alert(r.error);else if(r.message)alert(r.message);refresh()}
async function rollback(){if(!confirm('把上一次合并的上游同步回滚掉，回到上一版转换结果？'))return;const r=await api('/api/sync/rollback',{});alert(r.error||('已回滚，提交 '+r.commit.slice(0,8)));refresh()}
async function showReport(id){const r=await api('/api/sync/report?id='+id);$('#syncreport').textContent=r.report||r.error||''}
window.addEventListener('unhandledrejection',event=>showError(event.reason));init()</script></body></html>"""


MOBILE_CSS = r"""
:root{color-scheme:light dark;font-family:system-ui,-apple-system,"Microsoft YaHei",sans-serif;background:#111827;color:#f3f4f6}
*{box-sizing:border-box}body{margin:0;max-width:760px;margin-inline:auto;padding:16px}header{position:sticky;top:0;background:#111827ee;padding:12px 0;z-index:1}
h1{font-size:1.3rem;margin:0 0 6px}#live{font-size:.95rem;color:#93c5fd}main{display:grid;gap:14px}section{background:#1f2937;padding:16px;border-radius:14px}h2{font-size:1.05rem;margin:0 0 10px}
select,button,input{font:inherit;min-height:48px;width:100%;border:0;border-radius:10px;padding:12px;margin:5px 0}select,input{background:#374151;color:inherit}button{background:#2563eb;color:white;font-weight:650;touch-action:manipulation}button:disabled{opacity:.55}
button.stop{background:#b91c1c;position:sticky;bottom:10px;box-shadow:0 3px 16px #0008}button.secondary{background:#4b5563}pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:8px 0 0;font-size:.9rem}
details{margin-top:10px}#params{display:grid;gap:9px;margin:8px 0}#params label{display:block;font-size:.92rem}#params input,#params select{margin:4px 0 0}small,.muted{color:#cbd5e1}#mobile-error{color:#fca5a5;min-height:1.25em}
img{width:100%;max-height:65vh;object-fit:contain;background:#030712;border-radius:10px}
"""
MOBILE_JS = r"""
const token=document.querySelector('meta[name=oaf-token]').content,$=s=>document.querySelector(s);let busy=false,meta=null;
async function api(path,body){const headers={'X-OAF-Token':token};if(body)headers['Content-Type']='application/json';const r=await fetch(path,{...(body?{method:'POST',body:JSON.stringify(body)}:{}),headers,cache:'no-store'});let d;try{d=await r.json()}catch{throw Error(`服务器返回了无法读取的响应（HTTP ${r.status}）`)}if(!r.ok||d.error)throw Error(d.error||`HTTP ${r.status}`);return d}
function showError(e){$('#mobile-error').textContent='操作失败：'+(e?.message||e);$('#live').textContent='连接/操作失败：'+(e?.message||e);$('#live').style.color='#fca5a5'}
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;','\'':'&#39;'}[c]))}
function sharedLease(d,instance){const value=d.devices?.[instance];if(Array.isArray(value))return value[0]||{};return value||{}}
function renderParams(){const workflow=$('#workflow').value,specs=meta?.parameters?.[workflow]||{};$('#workflow-desc').textContent=meta?.workflow_details?.[workflow]?.desc||'';$('#params').innerHTML=Object.entries(specs).map(([name,spec])=>{const label=esc(spec.desc||name),key=esc(name),value=spec.default,kind=String(spec.type||typeof value).toLowerCase();let control;if(spec.choices){control=`<select data-param="${key}" aria-label="${label}">${spec.choices.map(choice=>`<option value="${encodeURIComponent(JSON.stringify(choice))}" ${JSON.stringify(choice)===JSON.stringify(value)?'selected':''}>${esc(choice)}</option>`).join('')}</select>`}else if(['bool','boolean'].includes(kind)){control=`<input data-param="${key}" type=checkbox ${value?'checked':''}>`}else{const type=['int','integer','float','number'].includes(kind)?'number':'text';control=`<input data-param="${key}" type="${type}" value="${esc(value??'')}" ${spec.min!==undefined?`min="${esc(spec.min)}"`:''} ${spec.max!==undefined?`max="${esc(spec.max)}"`:''} ${['int','integer'].includes(kind)?'step=1':type==='number'?'step=any':''}>`}return `<label>${label}${control}</label>`}).join('')||'<span>此工作流没有可配置参数。</span>';$('#mobile-error').textContent=''}
function readParams(){const out={};for(const el of $('#params').querySelectorAll('[data-param]')){let value;if(el.type==='checkbox')value=el.checked;else if(el.tagName==='SELECT')value=JSON.parse(decodeURIComponent(el.value));else if(el.type==='number'){if(el.value==='')throw Error(`参数 ${el.dataset.param} 不能为空`);value=el.step==='1'?Number.parseInt(el.value,10):Number(el.value);if(!Number.isFinite(value))throw Error(`参数 ${el.dataset.param} 必须是数字`)}else value=el.value;out[el.dataset.param]=value}return out}
async function refresh(){try{const d=await api('/api/mobile/status'),instance=$('#instance').value,lease=sharedLease(d,instance),local=d.running?.[instance],stop=d.stop_requests?.[instance],active=lease.status==='running';if(d.activities&&meta){for(const [name,a] of Object.entries(d.activities)){const o=[...$('#workflow').options].find(x=>x.value===name);if(o){o.disabled=a.available===false;o.textContent=(meta.workflow_details?.[name]?.title||name)+(a.available===false?'（'+esc(a.reason||'不可运行')+'）':'')}}}let message;if(stop?.state==='requested'&&active)message='已请求停止 · 设备租约仍在运行';else if(stop?.state==='confirmed')message='已确认停止 · 设备租约已释放';else if(active)message=local?.workflow?`运行中 · ${local.workflow}（${local.mode||'执行中'}）`:'设备租约运行中 · 任务由其他面板或进程启动';else if(lease.status==='interrupted')message='上次运行中断 · 设备当前空闲';else message='设备在线 · 当前空闲';$('#live').textContent=message;$('#live').style.color=active?'#fbbf24':lease.status==='interrupted'?'#fca5a5':'#93c5fd';$('#device').textContent=JSON.stringify({lease,local,stop_request:stop||null},null,2);$('#running').textContent=active?'设备租约仍在运行':stop?.state==='confirmed'?'停止已确认，设备租约已释放':'当前没有运行中的工作流';$('#recent').textContent=d.runs.map(x=>`#${x.id} ${x.workflow} · ${x.status} · ${x.reason||''}`).join('\n')||'暂无运行记录'}catch(e){showError(e)}}
async function start(mode){if(busy)return;busy=true;document.querySelectorAll('[data-mode]').forEach(x=>x.disabled=true);$('#mobile-error').textContent='';try{const params=readParams(),r=await api('/api/mobile/run',{workflow:$('#workflow').value,instance:$('#instance').value,mode,params});if(!r.ok){showError(Error(r.error||'后台未接受运行请求'));return}$('#live').textContent='已提交运行请求 · 正在确认设备租约';await new Promise(resolve=>setTimeout(resolve,200));await refresh()}catch(e){showError(e)}finally{busy=false;document.querySelectorAll('[data-mode]').forEach(x=>x.disabled=false)}}
async function stop(){if(busy)return;busy=true;$('#stop').disabled=true;try{const r=await api('/api/mobile/stop',{instance:$('#instance').value});$('#live').textContent=r.stop_requested?'已发送停止请求 · 等待设备租约释放':r.stop_confirmed?'已确认停止 · 设备当前空闲':r.already_stopped?'没有运行中的工作流 · 设备租约当前空闲':'设备租约状态尚未确认';await refresh()}catch(e){showError(e)}finally{busy=false;$('#stop').disabled=false}}
async function screenshot(){try{const r=await fetch('/api/screenshot?instance='+encodeURIComponent($('#instance').value),{headers:{'X-OAF-Token':token},cache:'no-store'});if(!r.ok)throw Error(`截图请求失败（HTTP ${r.status}）`);$('#screen').src=URL.createObjectURL(await r.blob())}catch(e){showError(e)}}
async function init(){try{meta=await api('/api/meta');$('#workflow').innerHTML=meta.workflows.map(x=>{const a=meta.workflow_details?.[x]?.activity;return `<option value="${esc(x)}" ${a?.available===false?'disabled':''}>${esc(meta.workflow_details?.[x]?.title||x)}${a?.available===false?'（'+esc(a.reason||'不可运行')+'）':''}</option>`}).join('');$('#instance').innerHTML=meta.instances.map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join('');$('#workflow').onchange=renderParams;renderParams();await refresh();setInterval(refresh,4000);if('serviceWorker'in navigator)navigator.serviceWorker.register('/static/mobile-sw.js',{scope:'/'}).catch(()=>{})}catch(e){showError(e)}}
document.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>start(b.dataset.mode));$('#stop').onclick=stop;$('#shot').onclick=screenshot;init();
"""
MOBILE_PAGE = r"""<!doctype html><html lang=zh><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name=oaf-token content="__TOKEN__"><meta name=theme-color content="#111827"><link rel=manifest href=/static/manifest.webmanifest><link rel=icon href=/static/oaf-icon.svg type=image/svg+xml><link rel=stylesheet href=/static/mobile.css><title>OAF 移动控制</title></head><body><header><h1>OAF 本机控制</h1><div id=live role=status aria-live=polite>正在连接…</div></header><main><section><h2>设备与租约</h2><label>实例<select id=instance aria-label=设备实例></select></label><pre id=device>读取中…</pre></section><section><h2>运行</h2><label>已安装工作流<select id=workflow aria-label=工作流></select></label><p id=workflow-desc class=muted></p><details open><summary>运行参数</summary><div id=params></div></details><div id=mobile-error role=alert></div><button data-mode=observe>观察 30 秒</button><button data-mode=trial>短试跑 10 步</button><button class=stop id=stop>立即停止</button><pre id=running>读取中…</pre></section><section><h2>当前画面</h2><button class=secondary id=shot>刷新截图</button><img id=screen alt="尚未加载截图"></section><section><h2>最近运行</h2><pre id=recent>读取中…</pre></section></main><script src=/static/mobile.js defer></script></body></html>"""
MOBILE_ICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192"><rect width="192" height="192" rx="42" fill="#111827"/><path d="M96 25 115 72 166 76 127 109 140 160 96 132 52 160 65 109 26 76 77 72Z" fill="#f3c969"/><circle cx="96" cy="96" r="19" fill="#c24155"/></svg>"""
MOBILE_MANIFEST = json.dumps({"name":"OAF 本机控制","short_name":"OAF","start_url":"/mobile","scope":"/","display":"standalone","background_color":"#111827","theme_color":"#111827","icons":[{"src":"/static/oaf-icon.svg","sizes":"192x192","type":"image/svg+xml","purpose":"any maskable"}]}, ensure_ascii=False)
MOBILE_SW = r"""const CACHE='oaf-mobile-shell-v2',SHELL=['/static/mobile.css','/static/mobile.js','/static/manifest.webmanifest','/static/oaf-icon.svg'];
self.addEventListener('install',e=>e.waitUntil(caches.open(CACHE).then(c=>c.addAll(SHELL)).then(()=>self.skipWaiting())));
self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith('oaf-mobile-shell-')&&k!==CACHE).map(k=>caches.delete(k)))).then(()=>self.clients.claim())));
self.addEventListener('fetch',e=>{const u=new URL(e.request.url);if(e.request.method!=='GET'||u.origin!==location.origin||u.pathname.startsWith('/api/'))return;if(SHELL.includes(u.pathname))e.respondWith(caches.match(e.request).then(x=>x||fetch(e.request))) });
"""

class Panel:
    def __init__(self, app):
        self.app = app
        self.token = secrets.token_urlsafe(24)
        self.running: dict[str, dict] = {}
        self.marathons: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.sync_started = None
        self.last_check = None
        self.mobile_stop_requests: dict[str, dict] = {}

    def meta(self):
        workflows = self.app.workflows()
        activities = self.activity_statuses()
        details = {}
        parameters = {}
        for name in workflows:
            wf = self.app.supervisor.load(name)
            details[name] = {"title": wf.title, "desc": wf.raw.get("desc", ""),
                             "activity": activities[name]}
            parameters[name] = wf.param_specs()
        return {"workflows": workflows, "workflow_details": details, "instances": self.app.instance_names(),
                "parameters": parameters,
                "plans": ["daily", "weekly", "all"]}

    def activity_statuses(self):
        from .activity import activity_status
        return {name: activity_status(self.app.supervisor.load(name).raw)
                for name in self.app.workflows()}

    def status(self):
        a = self.app
        devices = {name: a.supervisor.runtime_status(name) for name in a.instance_names()}
        with self.lock:
            for name, state in devices.items():
                request = self.mobile_stop_requests.get(name)
                if request and request.get("state") == "requested" and state.get("status") != "running":
                    self.mobile_stop_requests[name] = {**request, "state": "confirmed"}
                elif request and request.get("state") == "confirmed" and state.get("status") == "running":
                    self.mobile_stop_requests.pop(name, None)
            stop_requests = {name: dict(value) for name, value in self.mobile_stop_requests.items()}
        return {
            "runs": a.store.recent_runs(limit=20, mode=None),
            "pending": a.broker.pending(),
            "changes": a.store.query("SELECT id, workflow, kind, status, note, branch FROM changes ORDER BY id DESC LIMIT 10"),
            "events": a.store.recent_events(30),
            "budget": a.llm.budget.snapshot() if a.llm else "未配置大模型",
            "running": self.running,
            "marathons": a.plans.status()["jobs"],
            "foster": a.plans.status()["foster"],
            "samples": a.samples.list(),
            "tasks": a.ledger.snapshot(),
            "resources": a.store.resource_totals(a.ledger.account, a.ledger.periods()[0]),
            "balances": a.store.balances(a.ledger.account),
            "game_budgets": a.cfg.get("game", {}).get("budgets", {}),
            "devices": devices,
            "stop_requests": stop_requests,
            "sync": self.sync_status(),
            "activities": self.activity_statuses(),
        }

    def sync_status(self):
        a = self.app
        return {"history": a.sync.history(10), "running": a.sync.lock.locked(),
                "running_started": self.sync_started, "last_check": self.last_check,
                "schedule": (a.cfg["upstream"].get("schedule") or {"enabled": False})}

    def start_sync(self, action: str) -> dict:
        a = self.app
        if action == "check":
            from .sync import remote_head
            last = a.sync.last_processed()
            prev = (last or {}).get("upstream") or {}
            lines = []
            for name, spec in (a.cfg["upstream"].get("sources") or {}).items():
                head, _url = remote_head(spec)
                old = (prev.get(name) or {}).get("commit")
                lines.append(f"{name}：" + ("拉不到" if not head else ("没有更新" if head == old else f"有更新 {head[:7]}")))
            self.last_check = "检查结果：" + "；".join(lines)
            return {"message": self.last_check}
        if a.sync.lock.locked():
            raise ValueError("已经有一次同步在进行")
        import time as _t
        self.sync_started = _t.strftime("%H:%M:%S")

        def work():
            try:
                a.sync.sync(force=action == "force", trigger="web")
            except Exception as e:  # noqa: BLE001
                logger.exception("sync from panel failed")
                a.store.event("error", "sync", f"同步出错：{e}")
        threading.Thread(target=work, daemon=True, name="sync").start()
        return {"message": "已开始同步，拉取和转换要几分钟，完成后看下面的记录和报告"}

    def start_run(self, workflow: str, instance: str, mode: str, params: dict, action_limit: int = 30):
        if workflow not in self.app.workflows():
            return {"error": f"没有工作流 {workflow}"}
        if mode not in ("run", "observe", "trial"):
            raise ValueError("未知运行模式")
        self.app.cfg.instance(instance)
        wf = self.app.supervisor.load(workflow)
        from .activity import activity_status
        activity = activity_status(wf.raw)
        if activity.get("has_activity") and not activity.get("available") and mode != "observe":
            return {"error": activity.get("reason") or "活动当前不可运行"}
        wf_params = wf.validate_params(params)
        with self.lock:
            if instance in self.running:
                return {"error": f"实例 {instance} 正在运行 {self.running[instance]['workflow']}"}
            self.mobile_stop_requests.pop(instance, None)
            self.running[instance] = {"workflow": workflow, "mode": mode}

        def work():
            sup = self.app.supervisor
            try:
                if mode == "run":
                    out = sup.run(workflow, instance, wf_params)
                    for n in out.notes:
                        self.app.store.event("info", "panel", f"{workflow}@{instance}: {n}")
                else:
                    sup._run_once(wf, instance, wf_params, mode=mode,
                                  max_seconds=30 if mode == "observe" else None,
                                  max_actions=action_limit if mode == "trial" else None, observe=mode == "observe")
            except Exception as e:  # noqa: BLE001
                logger.exception("run failed")
                self.app.store.event("error", "panel", f"{workflow}@{instance} 出错：{e}")
            finally:
                with self.lock:
                    self.running.pop(instance, None)

        threading.Thread(target=work, daemon=True, name=f"run-{instance}").start()
        return {"ok": True}

    def start_marathon(self, instance: str, plan_path: str | None = None, rounds: int | None = None,
                       hours: float | None = None, out: str | None = None, preview: bool = False):
        if preview:
            return self.app.plans.preview(instance, plan_path)
        return self.app.plans.start(instance, plan_path, rounds or 1, hours, out)

    def stop_marathon(self, instance: str, mode="immediate"):
        before = self.app.supervisor.runtime_status(instance)
        result = self.app.plans.stop(instance, mode)
        requested = before.get("status") == "running"
        with self.lock:
            if requested:
                self.mobile_stop_requests[instance] = {"state": "requested", "mode": mode}
            else:
                self.mobile_stop_requests.pop(instance, None)
        after = self.app.supervisor.runtime_status(instance)
        result["stop_requested"] = requested
        result["stop_confirmed"] = requested and after.get("status") != "running"
        result["already_stopped"] = not requested and after.get("status") != "running"
        result["lease_status"] = after.get("status")
        return result


def make_handler(panel: Panel):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            logger.debug("web: " + fmt, *args)

        def _send(self, code, body, ctype="application/json; charset=utf-8", cache="no-store", headers=None):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; img-src 'self' blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.send_header("Cache-Control", cache)
            self.end_headers()
            self.wfile.write(data)

        def _local_host_only(self):
            host_header = self.headers.get("Host", "")
            try:
                host = urlparse("//" + host_header).hostname
                if not host:
                    return False
                return host.lower() == "localhost" or ipaddress.ip_address(host).is_loopback
            except ValueError:
                return False

        def do_GET(self):
            if not self._local_host_only():
                self._send(403, {"error": "本机面板只接受 localhost 或 loopback 地址"})
                return
            path = urlparse(self.path).path
            if path.startswith("/api/") and not secrets.compare_digest(
                    self.headers.get("X-OAF-Token", ""), panel.token):
                self._send(403, {"error": "forbidden"})
                return
            if path == "/":
                self._send(200, PAGE.replace("__TOKEN__", panel.token).encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/mobile":
                self._send(200, MOBILE_PAGE.replace("__TOKEN__", panel.token).encode("utf-8"), "text/html; charset=utf-8")
            elif path.startswith("/static/"):
                assets = {"/static/mobile.css": (MOBILE_CSS, "text/css; charset=utf-8"),
                          "/static/mobile.js": (MOBILE_JS, "text/javascript; charset=utf-8"),
                          "/static/manifest.webmanifest": (MOBILE_MANIFEST, "application/manifest+json; charset=utf-8"),
                          "/static/oaf-icon.svg": (MOBILE_ICON, "image/svg+xml; charset=utf-8"),
                          "/static/mobile-sw.js": (MOBILE_SW, "text/javascript; charset=utf-8")}
                if path not in assets:
                    self._send(404, {"error": "not found"})
                    return
                content, ctype = assets[path]
                extra = {"Service-Worker-Allowed": "/"} if path == "/static/mobile-sw.js" else None
                self._send(200, content.encode("utf-8"), ctype, cache="public, max-age=3600", headers=extra)
            elif path == "/api/mobile/status":
                status = panel.status()
                self._send(200, {"devices": status["devices"], "running": status["running"],
                                 "stop_requests": status["stop_requests"], "runs": status["runs"],
                                 "activities": status["activities"]})
            elif path == "/api/meta":
                self._send(200, panel.meta())
            elif path == "/api/status":
                self._send(200, panel.status())
            elif path == "/api/report":
                from .report import daily_report
                self._send(200, daily_report(panel.app))
            elif path in ("/api/screenshot", "/api/image"):
                query = parse_qs(urlparse(self.path).query)
                try:
                    if path == "/api/screenshot":
                        import cv2
                        instance = (query.get("instance") or panel.app.instance_names())[0]
                        panel.app.cfg.instance(instance)
                        image = panel.app.controller(instance, observe=True).screenshot()
                        data = cv2.imencode(".png", image)[1].tobytes()
                    else:
                        if query.get("sample"):
                            image_path = panel.app.samples.get(int(query["sample"][0]))["path"]
                        elif query.get("task"):
                            rows = panel.app.store.query("SELECT evidence FROM task_ledger WHERE id=? AND account=?",
                                (int(query["task"][0]), panel.app.ledger.account))
                            image_path = json.loads(rows[0]["evidence"])["screenshot"]
                        else:
                            rows = panel.app.store.query("SELECT summary FROM runs WHERE id=?", (int(query["run"][0]),))
                            image_path = json.loads(rows[0]["summary"])["evidence"]["screenshot"]
                        resolved = Path(image_path).resolve()
                        if not resolved.is_relative_to(panel.app.cfg.runs_dir.resolve()):
                            raise ValueError("只提供 oaf 运行目录内的证据图片")
                        data = resolved.read_bytes()
                    self._send(200, data, "image/png")
                except Exception as error:
                    self._send(400, {"error": str(error)})
            elif path == "/api/sync/report":
                try:
                    sid = int((parse_qs(urlparse(self.path).query).get("id") or ["0"])[0])
                except ValueError:
                    sid = 0
                s = panel.app.sync.get(sid)
                if s and s.get("report_path") and Path(s["report_path"]).is_file():
                    self._send(200, {"report": Path(s["report_path"]).read_text(encoding="utf-8")})
                else:
                    self._send(404, {"error": "没有这次同步的报告"})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._local_host_only():
                self._send(403, {"error": "本机面板只接受 localhost 或 loopback 地址"})
                return
            if not secrets.compare_digest(self.headers.get("X-OAF-Token", ""), panel.token):
                self._send(403, {"error": "forbidden"})
                return
            try:
                length = min(int(self.headers.get("Content-Length", 0)), 65536)
                body = json.loads(self.rfile.read(length) or b"{}")
            except (ValueError, json.JSONDecodeError):
                self._send(400, {"error": "bad json"})
                return
            path = urlparse(self.path).path
            app = panel.app
            try:
                if path == "/api/run":
                    mode = body.get("mode", "run")
                    if mode not in ("run", "observe", "trial"):
                        raise ValueError("bad mode")
                    self._send(200, panel.start_run(str(body["workflow"]), str(body["instance"]), mode,
                                                    dict(body.get("params") or {})))
                elif path == "/api/mobile/run":
                    mode = body.get("mode")
                    if mode not in ("observe", "trial"):
                        raise ValueError("移动端只允许观察模式或短试跑")
                    result = panel.start_run(str(body["workflow"]), str(body["instance"]),
                                             mode, dict(body.get("params") or {}), action_limit=10)
                    self._send(409 if result.get("error") else 200, result)
                elif path == "/api/mobile/stop":
                    self._send(200, panel.stop_marathon(str(body["instance"]), "immediate"))
                elif path == "/api/stop":
                    self._send(200, panel.stop_marathon(str(body["instance"]), body.get("mode", "immediate")))
                elif path == "/api/marathon":
                    action = str(body.get("action", "status"))
                    if action == "start":
                        self._send(200, panel.start_marathon(str(body["instance"]), body.get("plan"),
                                                             body.get("rounds"), body.get("hours"), body.get("out"),
                                                             bool(body.get("preview"))))
                    elif action == "stop":
                        self._send(200, panel.stop_marathon(str(body["instance"]), body.get("mode", "immediate")))
                    elif action == "preview":
                        self._send(200, app.plans.preview(body.get("instance"), body.get("plan")))
                    elif action == "status":
                        self._send(200, app.plans.status())
                    elif action == "resume":
                        self._send(200, app.plans.resume(int(body["job_id"]), rounds=body.get("rounds"),
                                                         hours=body.get("hours")))
                    else:
                        raise ValueError("未知计划动作")
                elif path == "/api/samples/annotate":
                    self._send(200, app.samples.annotate(int(body["id"]), body["annotation"]))
                elif path == "/api/samples/replay":
                    self._send(200, app.samples.replay(app.supervisor.load(body["workflow"])))
                elif path == "/api/account":
                    from .account import record, check_team, compare
                    if body.get("action") == "record":
                        self._send(200, {"id": record(app, body.get("team"), body.get("member"), body.get("speed"),
                            body.get("crit"), body.get("order"), body.get("values"), body.get("evidence"))})
                    elif body.get("action") == "compare":
                        self._send(200, compare(app, body.get("team"), body.get("member")))
                    else:
                        self._send(200, check_team(app, body.get("team")))
                elif path == "/api/confirm":
                    self._send(200, {"ok": app.broker.decide(int(body["id"]), bool(body["approve"]))})
                elif path == "/api/sync":
                    action = str(body.get("action", "run"))
                    if action not in ("run", "force", "check"):
                        raise ValueError("bad action")
                    self._send(200, panel.start_sync(action))
                elif path == "/api/sync/rollback":
                    self._send(200, {"ok": True, "commit": app.sync.rollback(body.get("id"))})
                elif path == "/api/approve":
                    self._send(200, {"ok": True, "commit": app.supervisor.approve_change(int(body["id"]))})
                else:
                    self._send(404, {"error": "not found"})
            except Exception as e:  # noqa: BLE001
                self._send(400, {"error": str(e)})

    return Handler


def serve(app, host: str = "127.0.0.1", port: int = 8765):
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host.lower() == "localhost"
    if not loopback:
        raise ValueError("网页面板只允许绑定本机地址（127.0.0.1、localhost 或 ::1），避免暴露运行状态和控制令牌")
    panel = Panel(app)
    class LocalThreadingHTTPServer(ThreadingHTTPServer):
        address_family = socket.AF_INET6 if ":" in host else socket.AF_INET

    httpd = LocalThreadingHTTPServer((host, port), make_handler(panel))
    stop = threading.Event()
    schedule_thread = None
    if (app.cfg["upstream"].get("schedule") or {}).get("enabled"):
        from .sync import schedule_loop
        schedule_thread = threading.Thread(target=schedule_loop, args=(app.sync, stop),
                                           daemon=True, name="sync-schedule")
        schedule_thread.start()
    display_host = f"[{host}]" if ":" in host else host
    print(f"面板已启动：http://{display_host}:{port}/  （Ctrl+C 退出）")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if schedule_thread is not None:
            schedule_thread.join(timeout=5)
        httpd.server_close()
