import React,{useState as use, useEffect} from 'react'
import {createRoot} from 'react-dom/client'
import {BalanceDemo} from './BalanceDemo'
import {ChartNoAxesCombined,LayoutDashboard,Wallet,KeyRound,SlidersHorizontal,Plus,ArrowUpRight,ShieldCheck,Trash2,X,ChevronRight,CalendarDays,Clock3,Pencil,Check} from 'lucide-react'
import {policies,brokers,Account,Key,Data,initial,fmt,today,left,state,sum,group,valid} from './policy'
const storage='kr-stock-lab-1', tabs=['통합 현황','계좌 관리','비율 설정','API 만료 관리'], icons=[LayoutDashboard,Wallet,SlidersHorizontal,KeyRound]
let raw:string|null=null, bad=false, start=initial
function readable(data:Data){
 const row=(r:Account|Key)=>r && typeof r.id==='string' && typeof r.name==='string' &&
   typeof r.mode==='string' && Number.isInteger(r.b) && brokers[r.b]!==undefined
 return data && Number.isFinite(data.capital) && Number.isFinite(data.days) &&
   Array.isArray(data.ratios) && data.ratios.length===initial.ratios.length &&
   data.ratios.every((r,i)=>Array.isArray(r) && r.length===initial.ratios[i].length && valid(r,i)) &&
   Array.isArray(data.accounts) && data.accounts.every(a=>row(a) && Number.isFinite(a.amount) && typeof a.key==='string') &&
   Array.isArray(data.keys) && data.keys.every(k=>row(k) && typeof k.date==='string' &&
     Array.isArray(k.history) && k.history.every((entry:unknown)=>typeof entry==='string'))
}
try{
 raw=localStorage.getItem(storage)
 if(raw!==null){
   const data=JSON.parse(raw)
   if(!readable(data))throw Error()
   start=data
 }
}catch{bad=true;start=initial}
function App(){
const [d,set]=use(start),[page,nav]=use(0),[filter,F]=use(-1),[dialog,D]=use(0),[msg,M]=use(''),[error,E]=use(''),[_,tick]=use(0)
const [row,R]=use<Account&Key>({} as Account&Key),[draft,T]=use(d)
useEffect(()=>{const t=setInterval(()=>tick(Date.now()),30000);return()=>clearInterval(t)},[])
useEffect(()=>{if(msg){const t=setTimeout(()=>M(''),2600);return()=>clearTimeout(t)}},[msg])
useEffect(()=>{if(dialog){const el=document.querySelector('dialog')!;el.showModal();el.scrollTop=0}},[dialog])
function go(i:number,b=-1){nav(i);F(b);window.scrollTo(0,0)}
function open(i:number,obj?:Account|Key){E('');D(i);T(structuredClone(d));R({id:'',b:filter<0?0:filter,name:'',amount:0,key:'',mode:'실전',date:'',history:[],...obj})}
function save(next:Data){
try{if(bad||localStorage.getItem(storage)!==raw)throw Error()
const s=JSON.stringify(next);localStorage.setItem(storage,s);raw=s;set(next);D(0);M('이 브라우저에 저장했어요.')}
catch{E('저장 실패. 다른 탭의 변경 또는 브라우저 저장 권한을 확인하고 새로고침하세요.')}}
const link=(a:Account)=>d.keys.find(k=>k.id===a.key)
const connected=d.accounts.filter(a=>a.key===row.id&&row.id)
function submit(){
const id=row.id||crypto.randomUUID(),{b,mode,date,key,amount}=row,name=row.name.trim()
if(dialog===2){if(!draft.ratios.every(valid))return E('비율과 합계를 확인하세요.');return save(draft)}
if(!name||/[0-9]{5}|[a-zA-Z0-9_-]{16}/.test(name))return E('번호나 키 대신 짧은 별칭을 입력하세요.')
if((dialog===1?d.accounts:d.keys).some(a=>a.id!==id&&a.name===name&&a.b===b&&a.mode===mode))return E('같은 증권사와 환경에 이미 사용 중인 별칭입니다.')
if(dialog===1){
const a={id,b,name,mode,key,amount}
save({...d,accounts:row.id?d.accounts.map(x=>x.id===id?a:x):[...d.accounts,a]})
}else{
const old=d.keys.find(x=>x.id===id)
const k={id,b,name,mode,date,history:old&&old.date!==date?[today()+' 변경 · '+(old.date||'미확인')+' → '+(date||'미확인'),...old.history]:row.history}
save({...d,keys:row.id?d.keys.map(x=>x.id===id?k:x):[...d.keys,k]})
}}
const total=(b=-1,m='실전')=>sum(d.accounts.filter(a=>a.mode===m&&(b<0||a.b===b)).map(a=>a.amount))
const diff=d.capital-total(), sorted=[...d.keys].sort((x,y)=>left(x)-left(y)), warn=sorted.filter(k=>!k.date||left(k)<=d.days).length
const [bal,res]=d.ratios[0], bn=Math.round(d.capital*bal/100)
const title=(label:string,i:number)=><header><h2>{label}</h2><button className="link" onClick={()=>go(i)}>관리 <ArrowUpRight/></button></header>
const badge=(k?:Key)=><span className={'tag '+(!k||!k.date?'':left(k)<=d.days?'red':'green')}>{k?state(k,d.days):'미연결'}</span>
const mark=(i:number)=><b className={'mark c'+i}>{['한투','NH','KB','신한'][i]}</b>
const empty=(i:number)=><div className="empty">{i===1?'등록된 계좌가 없어요.':'등록된 만료 일정이 없어요.'}<button className="link" onClick={()=>open(i)}><Plus/>{i===1?'계좌 추가':'일정 추가'}</button></div>
const keyline=(k:Key)=><button key={k.id} className="line" onClick={()=>open(3,k)}>{mark(k.b)}<div className="grow">{k.name}<small>{brokers[k.b]} · {k.mode} · {k.date||'날짜 미확인'} {page===3?' · 연결 계좌 '+d.accounts.filter(a=>a.key===k.id).length+'개':''}</small></div>{badge(k)}<ChevronRight/></button>
const list=(page===1?d.accounts:sorted).filter(a=>filter<0||a.b===filter)
return <><aside><strong><ChartNoAxesCombined/>주식 연구실</strong><nav>{tabs.map((t,i)=>{const Icon=icons[i];return <button key={t} className={i===page?'on':''} onClick={()=>go(i)}><Icon/>{t}{i===3&&warn>0?<em>{warn}</em>:null}</button>})}</nav><footer><ShieldCheck/> 로컬 계획 모드<small>증권사 미연결 · 주문 불가</small></footer></aside>
<main><header className="top"><div><small>국내 주식 &nbsp; / &nbsp; 관리 센터</small><h1>{tabs[page]}</h1></div><button className="primary" onClick={()=>open(page||1)}>{page===2?<SlidersHorizontal/>:<Plus/>}{['계좌 추가','계좌 추가','비율 편집','만료 일정 추가'][page]}</button></header>
{bad&&<p role="alert">저장소를 읽을 수 없어 초기값을 표시합니다. 저장이 차단되었습니다.</p>}
{page===0?<><section className="stats">{['실전 운용 예정액','등록 계좌','API 확인 필요'].map((t,i)=><article key={t}><small>{t}</small><h2>{[fmt(total()),d.accounts.length+'개',warn+'건'][i]}</h2><small>{['목표 대비 '+fmt(Math.abs(diff))+(diff<0?' 초과':diff?' 미배정':' 차이'),new Set(d.accounts.map(a=>a.b)).size+'개 증권사 · 모의 포함',d.days+'일 이내 만료 · 만료됨 · 미확인'][i]}</small></article>)}</section>
<section className="pair"><article>{title('목표 자금 배분',2)}<div className="alloc"><div className="ring" style={{background:'conic-gradient(#087f72 '+bal+'%, #6580d8 0)'}}><div><small>목표 원금</small><b>{fmt(d.capital)}</b></div></div><div className="grow">{['균형형','연구형'].map((t,i)=><div className="legend" key={t}><i className={i?'blue':''}/>{t} <b>{[bal,res][i]}%</b><small>{fmt(i?d.capital-bn:bn)}</small></div>)}</div></div></article>
<article>{title('API 만료 일정',3)}{sorted.length?sorted.slice(0,3).map(keyline):empty(3)}</article></section>
<BalanceDemo/>
<article>{title('증권사별 계좌',1)}{brokers.map((b,i)=><button className="line" key={b} onClick={()=>go(1,i)}>{mark(i)}<div className="grow">{b}<small>계좌 {d.accounts.filter(a=>a.b===i).length}개</small></div><div className="right">{fmt(total(i))}<small>실전 예정액</small></div><ChevronRight/></button>)}</article></>:page===2?<><article className="banner"><b>목표 원금 {fmt(d.capital)}</b><p>균형형 {fmt(bn)} · 연구형 {fmt(d.capital-bn)}</p>비율은 계획값이며 계좌 간 이체 또는 주문이 실행되지 않습니다.</article>{policies.map(([t,labels],i)=><article key={t}><header><h2>{t}</h2><small>{group(i)?'합계 100%':'독립 한도'}</small></header><div className="fields">{labels.split(' ').map((l,j)=><div key={l}><small>{l}</small><b>{d.ratios[i][j]}%</b></div>)}</div></article>)}</>:<>
<article className="banner">{page===1?<><b>실전 예정 {fmt(total(filter))} · 모의 {fmt(total(filter,'모의'))}</b><p>별칭과 예정액만 입력하세요. 모의 자금은 실전 합계에서 제외됩니다.</p></>:<><b>만료 {d.days}일 전부터 표시</b><p>발급처에서 확인한 만료일을 입력하세요. 알림은 이 화면에서만 표시하며 키를 자동 갱신하지 않습니다.</p><button className="link" onClick={()=>open(2)}>알림 기준 변경 <Pencil/></button></>}</article>
<div className="filters">{['전체',...brokers].map((b,i)=><button key={b} onClick={()=>F(i-1)} className={filter===i-1?'chosen':''}>{b}</button>)}</div>
<article>{!list.length?empty(page):page===3?(list as Key[]).map(keyline):(list as Account[]).map(a=><button key={a.id} className="line" onClick={()=>open(1,a)}>{mark(a.b)}<div className="grow">{a.name}<small>{brokers[a.b]} · {a.mode} · {link(a)?.name||'API 미지정'}</small></div><div className="right">{fmt(a.amount)}<div>{badge(link(a))}</div></div><ChevronRight/></button>)}</article></>}
<p className="note"><ShieldCheck/> 이 브라우저에만 저장됩니다. 계좌번호·API 키 원문은 입력하지 마세요.</p></main>
{msg&&<output><Check/>{msg}</output>}
{dialog>0&&<dialog onCancel={()=>D(0)}><form onSubmit={e=>{e.preventDefault();submit()}}>
<header><h2>{dialog===2?'비율과 알림 기준':(dialog===1?'계좌 ':'만료 일정 ')+(row.id?'수정':'추가')}</h2><button type="button" aria-label="닫기" onClick={()=>D(0)}><X/></button></header>
{dialog===2?<><label>목표 원금 (원)<input required type="number" min="1" max="1000000000000" value={draft.capital||''} onChange={e=>T({...draft,capital:+e.target.value})}/></label>
<label>API 만료 사전 표시 (일)<input required type="number" min="1" max="365" value={draft.days||''} onChange={e=>T({...draft,days:+e.target.value})}/></label>
{policies.map(([t,ls],i)=><div className="block" key={t}><header><b>{t} (%)</b><small className={!valid(draft.ratios[i],i)?'error':''}>{group(i)?'합계 '+Number(sum(draft.ratios[i]).toFixed(2))+' / 100%':i===4?'양수로 입력':'독립 한도'}</small></header><div className="fields">{ls.split(' ').map((l,j)=><label key={l}>{l}<input aria-label={t+' '+l} type="number" min={i===4?0.01:0} max="100" step=".01" required value={Number.isNaN(draft.ratios[i][j])?'':draft.ratios[i][j]} onChange={e=>{const ratios=structuredClone(draft.ratios);ratios[i][j]=e.target.valueAsNumber;T({...draft,ratios})}}/></label>)}</div></div>)}</>:<>
<p>계좌번호와 인증정보는 입력하지 마세요.</p>
<label>증권사<select disabled={!!connected.length&&dialog===3} value={row.b} onChange={e=>R({...row,b:+e.target.value,key:''})}>{brokers.map((b,i)=><option key={b} value={i}>{b}</option>)}</select></label>
<label>환경<select disabled={!!connected.length&&dialog===3} value={row.mode} onChange={e=>R({...row,mode:e.target.value,key:''})}><option>실전</option><option>모의</option></select></label>
<label>별칭<input required maxLength={24} placeholder={dialog===1?'예) 장기 투자':'예) 국내 시세용'} value={row.name} onChange={e=>R({...row,name:e.target.value})}/></label>
{dialog===1?<><label>운용 예정액 (원)<input required type="number" min="0" max="1000000000000" value={Number.isNaN(row.amount)?'':row.amount} onChange={e=>R({...row,amount:e.target.valueAsNumber})}/></label>
<label>API 만료 일정 연결<select value={row.key} onChange={e=>R({...row,key:e.target.value})}><option value="">미연결</option>{d.keys.filter(k=>k.b===row.b&&k.mode===row.mode).map(k=><option key={k.id} value={k.id}>{k.name} · {state(k,d.days)}</option>)}</select></label><p>같은 증권사와 환경의 일정만 선택할 수 있습니다.</p></>:<>
<label>만료일 (한국 날짜)<input type="date" min="2000-01-01" max="2199-12-31" value={row.date} onChange={e=>R({...row,date:e.target.value})}/></label><p>날짜를 비워 두면 미확인으로 분류합니다.</p>
{connected.length>0&&<p>연결 계좌 · {connected.map(a=>a.name).join(', ')}<br/>증권사 변경 또는 삭제 전에 연결을 해제하세요.</p>}
{row.history.map((h,i)=><small key={i}>{h}</small>)}</>}</>}
<div className="actions">{error&&<p role="alert">{error}</p>}<header>{row.id&&dialog!==2?<button type="button" className="error" disabled={dialog===3&&!!connected.length} onClick={()=>{if(confirm('등록 내역을 삭제할까요?'))save(dialog===1?{...d,accounts:d.accounts.filter(a=>a.id!==row.id)}:{...d,keys:d.keys.filter(k=>k.id!==row.id)})}}><Trash2/>삭제</button>:<span/>}<button className="primary">저장</button></header></div>
</form></dialog>}</>}
createRoot(document.getElementById('root')!).render(<App/>)
