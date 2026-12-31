import ReadingTable from '../components/ReadingTable';
import { useRead } from './useRead'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { fmt,pct,symbol,type Detail,type View,type Activity } from './types'
import type { Props } from './Dashboard'

const labels={pe:'PE',pb:'PB',roe:'ROE',roic:'ROIC 代理',dividend:'已记录股息率',fcf:'经营净现减购建 / 市值',
  growth:'收入同比',profit:'营业利润同比',cash:'经营现金流同比',capex:'购建支出同比',margin:'营业利润率',prior_margin:'同期利润率',netDebt:'净债务 / 市值'}
type Key=keyof typeof labels
export type Snapshot={lookthrough?:{label:string;value:string;coverage:number;prior:string;matched:number;change:string;growth:number;drivers:{symbol:string;amount:string}[]}[];rows:({code:string;name:string;date:string;price:number|null;weight:string|null;period?:string;balance_period?:string;cashflow_period?:string;shares_date?:string;earnings?:number|null;currency?:string;gap?:string;mainland?:boolean;
  capex_period?:string;fixed_only?:boolean;purchases?:number;roic_period?:string;debt_period?:string;roic_gap?:string;nopat?:number;invested?:number;net_debt_amount?:number;comparison?:Partial<Record<Key,(number|null)[]>>}&Partial<Record<Key,number|null>>)[]
  summary:Partial<Record<Key| 'matched_margin',{value:number|null;coverage:number|null}>>;warning:string|null}
const show=(key:Key,x?:number|null)=>key==='pe'||key==='pb'?x==null?'—':fmt(x)+'×':pct(x)
const rate=(x:number|null)=>x==null?'—':pct(x*100)
export function Fundamentals({view:v,pid,api}:Props){
  const [mode,setMode]=useState(0)
  const [details,setDetails]=useState(false)
  const shortDate=(date?:string)=>date?.startsWith(v.pricing_date.slice(0,4)+'-')?date.slice(5):date??'—'
  const keys:Key[]=mode===0?['pe','pb','roe','roic','dividend','fcf']:['growth','profit','margin','prior_margin','cash','capex','netDebt']
  const url='/'+pid+'/fundamentals?day='+v.pricing_date
  const {data,error,reload}=useRead(url,()=>api<Snapshot>(url))
  return <section className="pf-panel">
    {error?<p role="alert">{error}</p>:!data&&<small>读取中…</small>}
    <div className="pf-row"><div className="pf-tabs">
      {['基本面','经营变化','研究估值','穿透经营'].map((x,i)=><button key={x} aria-pressed={i===mode} onClick={()=>setMode(i)}>{x}</button>)}
    </div>
    {mode!==2&&<button className="pf-primary" onClick={reload}>{data?'更新分析':'读取持仓财务'}</button>}</div>
    {mode===2?<><div className="pf-scroll"><ReadingTable>
      <thead><tr>{['证券','仓位','报告日','条件价值 / 元','口径','同版价差','首年增长','首年利润率','WACC','永续增长'].map(k=><th key={k}>{k}</th>)}</tr></thead>
      <tbody>{v.securities.map(g=>{
        const r=v.research[g.key],a=r?.assumptions??{}
        return <tr key={g.key}><td>{g.name}<small>{g.key}</small></td><td>{pct(g.weight)}</td>
          {r?<><td><Link to={'/research/'+r.report_id} title={r.date}>{shortDate(r.date)}</Link></td>
            <td>{fmt(r.condition)}</td><td>{r.historical?'历史研究':r.grade==='C'?'条件待核':r.grade==='B'?'代理口径':r.status}</td>
            <td>{pct(r.difference)}</td>{['first_year_growth_rate','first_year_adjusted_margin_rate','initial_wacc_rate','terminal_growth_rate'].map(k=><td key={k}>{rate(a[k])}</td>)}</>:<td colSpan={8}>无对应股类的估值</td>}</tr>
      })}</tbody></ReadingTable></div><small>条件价值沿用对应报告。同版可比占证券市值 {pct(v.comparable)}，港股不套用 A 股结果。</small></>:
    !data?<p>按 {v.pricing_date} 持仓与价格读取可用财报，展示组合指标及各自覆盖的证券市值比例。</p>:<>
      {data.warning&&<p className="pf-alert">{data.warning}</p>}
      {mode===3?<><h3>当前持仓对应的经营规模 · 人民币元</h3>
        <small>各公司最近可用 TTM × 当前持股比例 × 当日换算汇率。同比按同一组公司、当前股本与汇率重算，报告期可能不同。反映经营来源，不能当作账户收益。</small>
        <div className="pf-scroll"><ReadingTable><thead><tr>{['指标','当期','市值覆盖','可比上期','可比增量','同比','可比覆盖','主要来源'].map(x=><th key={x}>{x}</th>)}</tr></thead>
          <tbody>{data.lookthrough?.map(x=><tr key={x.label}><td>{x.label}</td><td>{fmt(x.value)}</td><td>{pct(x.coverage)}</td><td>{fmt(x.prior)}</td><td>{fmt(x.change)}</td><td>{pct(x.growth)}</td><td>{pct(x.matched)}</td>
            <td>{x.drivers.length?<details><summary>{x.drivers[0].symbol} · {fmt(x.drivers[0].amount)}</summary>{x.drivers.map(r=><p key={r.symbol}>{r.symbol} · {fmt(r.amount)}</p>)}</details>:'—'}</td></tr>)}</tbody></ReadingTable></div>
        {!data.lookthrough?.length&&<p>暂无可穿透的财报及股本。</p>}</>:<><div className="pf-metrics pf-facts">{keys.map(k=>{
        const s=data.summary[mode===1&&k==='margin'?'matched_margin':k]
        return <div key={k}><small>{labels[k]}</small><strong>{show(k,s?.value)}</strong><small>覆盖 {pct(s?.coverage)}</small></div>
      })}</div>
      <label className="pf-inline"><input type="checkbox" checked={details} onChange={e=>setDetails(e.target.checked)}/>显示明细</label>
      <div className="pf-scroll"><ReadingTable className={details?'pf-expanded':'pf-compact'}><thead><tr><th>持仓 · 不含基金</th><th>仓位</th><th>原币价</th><th>报告期</th>
        {mode===0&&<th>归母净利 · 亿</th>}{keys.map(k=><th key={k}>{labels[k]}</th>)}</tr></thead>
        <tbody>{data.rows.map(r=><tr key={r.code}><td>{r.period&&!r.code.endsWith('.HK')?<Link to={'/stock/'+r.code}>{r.name}</Link>:r.name}<small className="pf-code">{r.code}</small></td>
          <td>{pct(r.weight)}</td><td title={r.date}>{fmt(r.price)}<small>{r.date}</small></td><td title={r.period}>{shortDate(r.period)}
            {r.currency&&<small>{r.mainland?'境内合并表':'富途'} · {r.currency}</small>}
            {r.gap&&<small>{r.gap}</small>}
            {(r.gap||r.fixed_only)&&!details&&<sup title={r.gap||'仅固定资产'}> *</sup>}
            {mode===0&&r.shares_date&&<small>股本 {r.shares_date}</small>}</td>
          {mode===0&&<td>{fmt(r.earnings??null,3)} {r.currency??'CNY'}</td>}
          {keys.map(k=><td key={k}>{show(k,r[k])}
            {k==='roic'&&<small>{r.roic_gap??(r.invested!=null?`${fmt(r.nopat??null,2)} / ${fmt(r.invested,2)} 亿`:'')}</small>}
            {k==='roic'&&r.roic_period&&r.roic_period!==r.period&&<small>{r.roic_period}</small>}
            {k==='netDebt'&&r.net_debt_amount!=null&&<small>{fmt(r.net_debt_amount,2)} 亿 {r.debt_period&&r.debt_period!==r.period?r.debt_period:''}</small>}
            {(k==='fcf'||k==='capex')&&r.capex_period&&<small>{r.fixed_only?'仅固定资产':'固定＋无形'} {r.capex_period}</small>}
            {k==='capex'&&!r.comparison?.capex&&r.purchases!=null&&<small>{fmt(r.purchases,3)} 亿</small>}
            {k==='pb'&&r.balance_period&&r.balance_period!==r.period&&<small>权益 {r.balance_period}</small>}
            {k==='cash'&&r.cashflow_period&&r.cashflow_period!==r.period&&<small>现金流 {r.cashflow_period}</small>}
            {mode===1&&r.comparison?.[k]&&<small>{r.comparison[k].map(n=>fmt(n,3)).join(' → ')}</small>}</td>)}</tr>)}</tbody></ReadingTable></div>
      {!details&&data.rows.some(r=>r.gap||r.fixed_only)&&<small>* 存在缺项或购建仅含固定资产，勾选「显示明细」查看口径。</small>}
      {details&&mode===1&&<small>同比下方为公司 TTM 金额（亿报表币，沪深为 CNY），上年同期 → 本期。小基数下优先看金额与正负变化。</small>}
      <small>最近可用 TTM，按持股比例和所选日汇率折成人民币后汇总分子、分母。覆盖率按证券市值计。持股比例固定，变化对照上年同期，组合利润率限两期可比样本。缺项或分母非正留空。</small>
      {details&&mode===0&&<small>ROIC 下方为税后经营利润 / 期初投入资本（亿报表币）。港股净债务仅计单列融资项，购建明细不足时标明「仅固定资产」，组合合计含这些代理。</small>}
      <details><summary>指标口径与适用范围</summary><p>沪深取 Stock 非金融企业报表，港股取富途普通报表。PE 用归母净利润，PB 用期末归母权益，ROE 用期初期末平均归母权益。负利润参与组合合计。沪深用报告期股本，港股用所选日及以前最近的总发行股数和港元股价，反映该股类价格口径。ROE 要求利润与权益同一报告期。</p>
        <p>富途按财年和报表准则计算滚动十二个月，仅使用已取得的版本。历史可能重列。若归母净利无法拼接，同一发行人可整套采用同期境内合并表，明细中注明来源。港股未接入 DCF。</p>
        <p>沪深及境内合并表 ROIC 为同报告期估值快照的 EBIT 按有效税率税后化，除以一年前股东权益、少数股权与债务之和减现金类资产。未作研发资本化。港股富途口径用 TTM 营业利润乘以（1 − 所得税费用 / 税前利润），除以上年同期总权益加单列债务减现金及等价物。净债务取单列借款、透支、租赁及债券减现金及等价物，未含另列定存、短期投资，可能漏计合并列报的融资项。</p>
        <p>港股购建按最近可用的固定资产及可核无形资产购置现金流计算，现金流减购建使用同一期间。经营现金净额减购建支出未调整融资影响，不能代替估值 FCFF。</p>
        <p>股息率只计近 365 日可核同币现金分派条款，含特别股息，按原币收盘价折算。没有记录不填零，不代表账户实收或未来派息。</p></details>
    </>}
    </>}
  </section>
}

function subjects(v:View){
  const options=[...v.issuers,...v.securities,...v.cash].map(g=>({...g,label:g.name+' · '+(v.issuers.includes(g)?'发行人':g.key)}))
  for(const x of v.exited??[]){
    const key=x.symbol
    options.push({key,name:x.name??key,label:(x.name??key)+' · 已清仓',weight:v.total==null?null:'0',amount:'0',issue:null,fund:false,codes:[key]})
  }
  for(const d of v.decisions??[]) if(!options.some(g=>g.key===d.subject))
    options.push({key:d.subject,label:d.name+' · 已离仓',name:d.name,weight:v.total==null?null:'0',amount:'0',issue:null,fund:false,codes:[d.subject]})
  return options
}

export function Decisions({view:v,api,run,pid,refresh}:Props){
  const options=subjects(v)
  const [selected,select]=useState(options[0]?.key)
  const [action,choose]=useState('设置目标')
  const [entries,setEntries]=useState<Activity[]>()
  const [filter,setFilter]=useState('')
  const item=options.find(g=>g.key===selected)
  const path='/'+pid
  const goals=options.filter(g=>v.targets?.[g.key]!=null)
  return <section className="pf-panel">
    <h2>目标与调仓</h2>
    <p>目标按证券或发行人独立设置，偏离为当前仓位减目标。目标不改变观察上限，也不产生交易。</p>
    {!!goals.length&&<div className="pf-scroll"><ReadingTable><thead><tr><th>对象</th><th>当前</th><th>目标</th><th>偏离（百分点）</th></tr></thead>
      <tbody>{goals.map(g=><tr key={g.key}><td>{g.label}</td><td>{pct(g.weight)}</td><td>{pct(v.targets[g.key]/100)}</td>
        <td>{g.weight==null?'—':fmt(Number(g.weight)-v.targets[g.key]/100)}</td></tr>)}</tbody></ReadingTable></div>}
    {item&&<form className="pf-decision" onSubmit={e=>{
      e.preventDefault()
      const form=e.currentTarget,d=new FormData(form),t=d.get('target')
      run(async()=>{
        await api(path+'/decisions',{day:v.pricing_date,digest:v.digest,subject:selected,action,target_bp:t?Math.round(Number(t)*100):null,
          reason:d.get('why'),invalidation:d.get('when'),report_id:d.get('report')||null,entries:d.getAll('entries').map(Number)})
        form.reset();select(options[0]?.key);choose('设置目标')
        await refresh()
      })
    }}>
      <div className="pf-inline">
        <label>决策对象<select value={selected} onChange={e=>select(e.target.value)}>{options.map(g=><option key={g.key} value={g.key}>{g.label}</option>)}</select></label>
        <label>决策<select value={action} onChange={e=>choose(e.target.value)}>{['设置目标','撤销目标','建仓','增持','减持','清仓','持有','复盘'].map(x=><option key={x}>{x}</option>)}</select></label>
        {action!=='撤销目标'&&<label>目标仓位 (%)<input name="target" type="number" min="0" max="100" step=".01" required={action==='设置目标'} placeholder="留空不调整"/></label>}
        <label>研究依据<select name="report" key={selected}><option value="">不关联</option>{item.codes.map(c=>v.research[c]&&<option key={c} value={v.research[c].report_id}>{c} · {v.research[c].date}</option>)}</select></label>
      </div>
      <div className="pf-grid"><label>决策理由<textarea name="why" maxLength={1000} required/></label><label>复核条件或反证<textarea name="when" maxLength={500}/></label></div>
      {!entries?<button type="button" onClick={()=>run(async()=>setEntries((await api<Detail>(path+'?day='+v.pricing_date)).ledger.entries))}>关联已有成交</button>:
        <div key={selected}>{entries.filter(e=>!e.voided_at&&e.symbol&&['buy','sell'].includes(e.kind)&&item.codes.some(c=>symbol(c)===e.symbol)).map(e=>
          <label className="pf-inline" key={e.id}><input type="checkbox" name="entries" value={e.id}/>{e.day} {v.accounts.find(a=>a.id===e.account_id)?.alias} {e.symbol} {e.kind==='buy'?'买入':'卖出'} {e.shares} × {e.price}</label>)}<small>仅列该对象截至当日的有效买卖，可跨账户选择。</small></div>}
      <button className="pf-primary">保存决策</button>
    </form>}
    <div className="pf-row"><h3>决策档案</h3><input type="search" aria-label="搜索决策" placeholder="证券、理由或复核条件" value={filter} onChange={e=>setFilter(e.target.value)}/></div>
    {(v.decisions??[]).filter(d=>[d.name,d.subject,d.reason,d.invalidation,d.action].join(' ').includes(filter)).map(d=>
      <article key={d.id} className="pf-preview"><b>{d.day} {d.name} · {d.action}</b> 决策日 {pct(d.weight)} · 当前 {pct(d.current_weight)} {d.target_bp!=null&&' → 目标 '+pct(d.target_bp/100)}
        <p>{d.reason}</p>{d.invalidation&&<p>复核条件 {d.invalidation}</p>}{d.report_id&&<Link to={'/research/'+d.report_id}>当时的研究</Link>}
        {d.entries.map(e=><small key={e.id}>{e.day} {e.alias} {e.symbol} {e.kind==='buy'?'买入':'卖出'} {e.shares} × {e.price} {e.voided_at?'已撤销':''}</small>)}</article>)}
    {!v.decisions?.length&&<p>暂无决策记录。</p>}
  </section>
}
