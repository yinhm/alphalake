export type Region = 'mainland'|'hongkong'
export type Cost = { unit_amount:string; amount?:string; basis?:'remaining'|'diluted'; source?:string; currency:string }
export type Position = {symbol:string; shares:string; channel:string|null; cost:Cost|null}
export type Account = {id:string; alias:string;region:Region|null}
export type Balance = {id:string; positions:Position[]; cash:Record<string,string>}
export type Member = Account & { start_date:string; end_date:string|null; snapshot:(Omit<Balance,"id"> & {id:number;as_of:string; revision:number; reason:string; confirmed_at:string}) | null }
export type Catalog = { portfolios:{id:string;name:string}[]; today:string }
export type Detail = { accounts:Member[]; ledger:Journal }
export const sources = {ledger:'交易流水',confirmed:'当日确认',carried:'沿用持仓',missing:'无记录'}
export type Group = {key:string;name:string;amount:string|null;weight:string|null;fund:boolean;issue:string|null;codes:string[]}
export type Line = {account_id:string;alias:string;issuer:string|null;ticker:string;name:string;quantity:string;symbol:string;currency:string;
  exchange_mic:string;change?:string;price_date:string;price_source:string;price_status:string;price_version:number;last_close:string;close:string;
  fx_cny:string;fx_date:string;weight:string|null;issue:string|null;amount:string|null;channel:string|null;cost:Cost|null;cost_delta?:string}
export type View = {pricing_date:string;digest:string;total:string|null;known:string|null;stock_total:string|null;missing:string[];issues:number;hkd:string|null;
  exited:{symbol:string;name:string}[];decisions:Decision[];targets:Record<string,number>;daily:{profit:string;change:string;contribution:Record<string,string>}|null;top5:string|null;fund_weight:string|null;linked:string|null;comparable:string|null;
  accounts:(Account & {opening?:string;source:keyof typeof sources;date:string|null;total:string|null;reason:string|null;confirmed_at:string|null})[];
  fx:{fixing_date:string;value:string;age_days:number;release_id:number};lines:Line[];issuers:Group[];securities:Group[];cash:Group[];markets:Group[];
  events:{symbol:string;action_date:string;action_type:string;description:string;check_shares:boolean;source:string;cash_dividend_per_10:string;
    special_dividend_per_10:string;distribution_currency:string;payable_date:string}[];
  benchmarks:{symbol:string;name:string;price_date:string;close:string}[];
  difference:{day:string;net:string;price?:string;fx?:string;balance?:string}|null;
  batch:{id?:string;built_at?:string;error?:string}|null;
  research:Record<string,{report_id:string;historical:boolean;grade:string;condition:number|null;assumptions:Record<string,number|null>;date:string;difference:number|null;reason:string;status:string;share_date:string}>;
  limits:{id:number;subject:string;name:string;max_bp:number;weight:string|null;points:string;delta:string;over:boolean;
    effective_from:string;reason:string;report_id:string|null;changed:boolean}[]}
export type Run = (task:()=>Promise<void>)=>void
export type Api = <T>(path:string, data?:unknown)=>Promise<T>

export function fmt(n?:string|number|null, digits=2) {
  return n == null ? '—' : Number(n).toLocaleString('zh-CN',{minimumFractionDigits:digits,maximumFractionDigits:digits})
}
export const pct = (n?:string|number|null)=> n == null ? '—' : fmt(n)+'%'
export const regions={mainland:'内地',hongkong:'香港'}
export const channels:Record<string,string> = {mainland:'境内',southbound:'港股通',hongkong:'香港本地',sh_connect:'沪股通',sz_connect:'深股通'}
export function route(region:Region|null,code:string){
  const s=symbol(code)
  if(!region) return '待确认开户地区'
  if(/^0\d{4}\.HK$/.test(s)) return region==='mainland'?'港股通':'香港本地'
  if(validSymbol(s)) return region==='mainland'?'境内':s.endsWith('.SH')?'沪股通':'深股通'
  return '随代码匹配'
}
export function symbol(text:string) {
  const s=text.normalize('NFKC').trim().toUpperCase()
  if(/^\d{5}$/.test(s)) return s+'.HK'
  if(/^[01536]\d{5}$/.test(s)) return s+('56'.includes(s[0])?'.SH':'.SZ')
  return s
}

export function isFund(code:string) {
  return /^(?:(?:5[012368]\d{4}|551\d{3})\.SH|1[56]\d{4}\.SZ)$/.test(symbol(code))
}
export function validSymbol(code:string) {
  return /^(?:6\d{5}\.SH|[03]\d{5}\.SZ|0\d{4}\.HK)$/.test(symbol(code))||isFund(code)
}
export const unit=(code:string)=>isFund(code)?'份':'股'

export type LedgerBalance = {traded:boolean;snapshot_id:number|null;opening:string; cash:Record<string,string>; positions:Position[]; sha256:string;
  reconciliation?:{day:string;revision:number;differences:{key:string;actual:string;expected:string}[]}}
export type Activity = {id:number;day:string;kind:string;source:string;external_id:string;account_id:string;target_id?:string;symbol?:string;name?:string;
  channel?:string;target_channel?:string;tax?:string;shares?:number;price?:string;currency?:string;amount?:string;fee:string;received?:string;cash_delta?:string;realized?:string|null;
  voided_at?:string;void_reason?:string;note?:string;snapshot_id?:number}
export type Journal = {balances:Record<string,LedgerBalance & {
  results:Record<string,{realized:string|null;dividends:string}>}>; entries:Activity[]}
export type Projection = {digest:string; changes:{id:string;before:LedgerBalance|null;after:LedgerBalance|null}[];entries:Activity[]}
export type Scenario = {
  gap?:string;total?:string;net?:string;profit?:string;twr?:string;drawdown?:number
  points?:{day:string;nav:string;total:string}[]
  unpaid?:{symbol:string;day:string;due?:string;shares:number}[]
  drift?:{symbol:string;weight:number;target:number}[]
  fills?:{symbol:string;signal:string;day:string;price:string;requested:number;shares:number;fee:string}[]
  pending?:string[];first_signal?:string
}
export type Point = {session:boolean;H00300?:string|null;HSIGTR?:string|null;rolling?:number;rolling_vol?:number;blend?:number;drawdown?:number;day:string;nav:string|null;twr:string|null;sh000300:string|null;hkHSI:string|null;
  total:string|null;incoming:string|null;outgoing:string|null;issues:string[];fx_date:string|null}
export type Period = {
  reviews?:{id:number;effective:string;amount:string|null;symbols:string[]}[]
  hold:Scenario;target?:Scenario
  difference?:{ticker:string;name:string;amount:number;points:number;parts:Record<string,number>}[]
  archive:{symbol:string;name:string;initial:number;final:number;prices:{day:string;close:number|null}[];decisions:Pick<Decision,'day'|'action'|'reason'|'report_id'>[]}[]
  actions:View['events']
  receivables?:{symbol:string;account:string;day:string;due?:string;currency:string;shares:number;gross?:string;received?:string;net?:string;tax?:string;fee?:string}[]
  intervals?:{episodes:{drivers:{symbol:string;points:number}[];start:string;bottom:string;recovery:string|null;drop:number;fall:number;duration:number}[]
    windows:{width:number;count:number;worst:number;best:number;median:number;positive:number}[]}
  stats:Stats|null;attribution:{rows:Contribution[];curve:Record<string,string|number>[]} | null; points:Point[];net:string|null;profit:string|null;xirr:string|null;twr:string|null}

export type Decision = {current_weight:string|null;id:number;subject:string;name:string;day:string;weight:string|null;target_bp:number|null;
  action:string;reason:string;invalidation:string;report_id:string|null;entries:(Activity&{alias:string})[]}
export type Contribution = {account:string;ticker:string;issuer:string;name:string;market:string;kind:string;amount:number;points:number}
export type Stats = {sessions:number;drawdown:number;current:number;duration:number;volatility:number|null;downside:number|null;sharpe:number|null;
  turnover:string|null;monthly:Record<string,number>;stages:{label:string;start:string;value:string|null}[]}
