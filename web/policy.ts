export const policies:[string,string,number[]][]=[
 ['운용 자금','균형형 연구형',[60,40]],
 ['균형형 내부','중기스윙 중장기',[50,50]],
 ['연구형 내부','데이트레이딩 단기스윙 신규실험',[30,40,30]],
 ['실현 순수익','재투자 운영비 예비금',[80,10,10]],
 ['최대 낙폭 한도','균형형 연구형',[6,12]],
 ['종목당 최대 비중','균형형 연구형 전체',[15,20,12]],
 ['업종당 최대 비중','균형형 연구형 전체',[30,40,30]],
 ['최소 현금 비중','균형형 연구형 전체',[10,10,10]],
 ['중기 스윙 평가','재무 성장 가치 추세 수급 위험',[15,15,10,25,20,15]],
 ['중장기 평가','재무 성장 가치 추세 수급 위험',[20,25,25,10,10,10]],
 ['연구 성과 평가','순수익 낙폭 위험대비 일관성 기대손익 적응력 미학습',[20,20,20,10,10,10,10]]
]
export const brokers=['한국투자증권','NH투자증권','KB증권','신한투자증권']
export type Account={id:string,b:number,name:string,amount:number,key:string,mode:string}
export type Key={id:string,b:number,name:string,date:string,mode:string,history:string[]}
export type Data={accounts:Account[],keys:Key[],ratios:number[][],capital:number,days:number}
export const initial:Data={accounts:[],keys:[],ratios:policies.map(p=>p[2]),capital:5000000,days:30}
export const fmt=(v:number)=>v.toLocaleString('ko-KR')+'원'
export const today=()=>new Date(Date.now()+32400000).toISOString().slice(0,10)
export const left=(k:Key)=>k.date?(Date.parse(k.date)-Date.parse(today()))/86400000:Infinity
export const state=(k:Key,days:number)=>{const n=left(k);return !k.date?'미확인':n<0?'만료':n===0?'오늘 만료':n<=days?'임박 D-'+n:'D-'+n}
export const sum=(a:number[])=>a.reduce((x,y)=>x+y,0)
export const group=(i:number)=>i<4||i>=8
export const valid=(a:number[],i:number)=>a.every(n=>Number.isFinite(n)&&n>=0&&n<=100&&(i!==4||n>0))&&(!group(i)||Math.abs(sum(a)-100)<1e-7)
