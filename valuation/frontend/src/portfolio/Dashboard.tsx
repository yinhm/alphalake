import { useRead } from './useRead'
import { LineChart, Line as Curve, Tooltip, ResponsiveContainer, YAxis, XAxis } from 'recharts'
import type { Period } from './types'
import { Diagnostics } from "./Diagnostics"
import { Decisions, Fundamentals } from "./Research"
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, ArrowUpRight, ChevronDown, Search } from 'lucide-react'
import { isFund, unit, channels, sources, fmt, pct, type Api, type Line, type Run, type View } from './types'

export type Props = {view:View;pid:string;api:Api;run:Run;refresh:()=>Promise<void>}
const market:Record<string,string>={XHKG:'香港',CN_A:'A股'}
const grade:Record<string,string>={A:'已核对',B:'代理比较',C:'待核条件',D:'无主值'}
const modeNames=['发行人','证券','账户']

function Bar({name,value,code}:{name:string;value:string|null;code:string}){
  return <div className="pf-bar"><span>{name}</span><div className="pf-track"><i className={venue(code)} style={{width:(value??0)+'%'}}/></div><b>{pct(value)}</b></div>
}

function Holding({p}:{p:Line}){
  const cost=p.cost
  return <div className="pf-breakdown">
    <div><b>{p.alias} {p.name}</b> {p.symbol??p.currency} {p.channel&&(channels[p.channel]??p.channel)}
      <p>{p.issuer?fmt(p.quantity,0)+' '+unit(p.ticker):fmt(p.quantity)}
        {p.issue?'，未计价':<>
          {p.issuer&&' × '+Number(p.close)} {p.currency}
          {p.currency==='HKD'&&p.fx_cny?' × '+Number(p.fx_cny):''} = ¥{fmt(p.amount)}
        </>}
      </p>
      {p.issue&&<p className="pf-warn">{p.issue}{p.last_close?' · 最近记录 '+Number(p.last_close)+'，未使用':''}</p>}
      {cost&&<p>{cost.basis==='remaining'?'移动加权':cost.source||'券商摊薄'} · 每{unit(p.ticker)} {cost.unit_amount} {cost.currency} · 合计 {fmt(cost.amount)} {cost.currency}
        {p.cost_delta!=null&&(cost.basis==='remaining'?' · 原币未实现差额 ':' · 摊薄差额 ')+fmt(p.cost_delta)}</p>}
    </div>
    <small>{p.issuer&&<>{p.price_source?.toUpperCase()} {p.price_date??'无价格'} {p.price_status==='closed_carried'?'休市沿用':p.price_status==='last_available'?'沿用最近收盘价':''} {p.price_version?' #'+p.price_version:''}<br/></>}
      {p.currency==='HKD'?'SAFE '+(p.fx_date??'无汇率'):p.currency==='CNY'?'人民币原币':'身份待核'} · {pct(p.weight)}</small>
  </div>
}

function venue(code:string) {
  return code.startsWith('cash:')?'cash':code==='XHKG'||code.endsWith('.HK')?'hk':'cn'
}

const allocationColors:Record<string,string>={
  CN_A:'var(--teal)',XHKG:'var(--hk)','cash:CNY':'#ce8627','cash:HKD':'#795caf'
}

function Exposure({v}:{v:View}){
  const mix=[...v.markets,...v.cash].map(g=>({...g,color:allocationColors[g.key]??'var(--cash)'}))
  const slices=mix.filter(g=>Number(g.amount)>0)
  const sum=slices.reduce((n,g)=>n+Number(g.amount),0)
  const largest=slices.reduce<typeof mix[number]|undefined>((a,g)=>!a||Number(g.amount)>Number(a.amount)?g:a,undefined)
  const label=(g:typeof mix[number])=>market[g.key]??(g.key==='未核'?'上市地待核':g.name)
  let end=0
  const stops=slices.map(g=>{
    const start=end
    end+=Number(g.amount)/sum*100
    return g.color+' '+start+'% '+end+'%'
  })
  return <aside className="pf-rail">
    <section className="pf-panel">
      <h2>市场与现金</h2>
      <div className="pf-allocation">
        {v.total!==null&&largest&&<div className="pf-donut" aria-hidden="true"
          style={{background:'conic-gradient('+stops.join(',')+')'}}>
          <div><small>{label(largest)}</small><b>{pct(largest.weight)}</b></div>
        </div>}
        <div>{mix.map(g=><div className="pf-stat" key={g.key}>
          <span><i style={{background:g.color}}/>{label(g)}</span><b>{g.issue&&g.amount!==null?'已知 ':''}{fmt(g.amount)}</b><span>{pct(g.weight)}</span>
        </div>)}</div>
      </div>
      <small>A股含沪深场内基金。金额均折算为人民币。</small>
    </section>
  </aside>
}

function Holdings({v,visit}:{v:View;visit:Visit}){
  const [mode,setMode]=useState(1)
  const [sort,order]=useState(()=>localStorage.getItem('pf-sort')||'default')
  const [search,setSearch]=useState('')
  const accounts=v.accounts.map(a=>({key:a.id,name:a.alias,amount:a.total,weight:null,issue:a.total==null?'未完整计价':null,fund:false,codes:[a.date??'无确认']}))
  const groups=mode===2?accounts:[...(mode===0?v.issuers:v.securities),...v.cash]
  const rows=new Map<string,Line[]>()
  for(const p of v.lines) {
    const key=mode===2?p.account_id:mode===0&&p.issuer?p.issuer:p.ticker
    if(!rows.has(key)) rows.set(key,[])
    rows.get(key)!.push(p)
  }
  const query=search.trim().toLowerCase()
  const matches=groups.filter(g=>{
    const lines=rows.get(g.key)??[]
    const codes=mode===2?lines.map(p=>p.ticker):g.codes
    if(/^\d{5,6}$/.test(query)) return codes.some(code=>code.startsWith(query+'.'))
    return [g.name,...codes,...lines.flatMap(p=>[p.name,p.symbol,p.alias])].join(' ').toLowerCase().includes(query)
  })
  const score=(g:typeof groups[number])=>Number((sort==='move'?rows.get(g.key)?.[0]?.change:sort==='gain'?v.daily?.contribution[g.key]:g.amount)??-Infinity)
  if(mode===1&&sort!=='default')matches.sort((a,b)=>score(b)-score(a))
  return <div className="pf-book">
    <section className="pf-panel pf-table" data-quotes={mode!==2}>
      <div className="pf-row pf-tools">
        <div className="pf-tabs" role="group" aria-label="持仓分组">
          {modeNames.map((name,i)=><button key={name} aria-pressed={i===mode} onClick={()=>setMode(i)}>{name}</button>)}
        </div>
        {mode===1&&<select aria-label="持仓排序" value={sort} onChange={e=>{order(e.target.value);localStorage.setItem('pf-sort',e.target.value)}}>
          <option value="default">默认顺序</option><option value="amount">市值 ↓</option><option value="move">日涨幅 ↓</option><option value="gain">当日贡献 ↓</option></select>}
        <label className="pf-search"><Search size={14}/><input type="search" aria-label="筛选持仓" placeholder="名称、代码或账户" value={search} onChange={e=>setSearch(e.target.value)}/></label>
      </div>
      <div className="pf-line pf-caption">
        <span>{modeNames[mode]}{query?'（'+matches.length+'）':''}</span>
        <span className="pf-extra">{mode===2?'证券数':'数量'}</span>
        <span className="pf-extra">{mode===2?'持仓日期':'收盘价（原币）'}</span>
        {mode!==2&&<span className="pf-move">日涨幅</span>}
        <span>金额（元）</span><span>{mode===2?'持仓依据':'占总资产'}</span>
      </div>
      {matches.map(g=>{
        const lines=rows.get(g.key)??[]
        const first=lines[0]
        const cash=g.key.startsWith('cash:')
        const merged=mode===0&&g.codes.length>1
        const account=mode===2?v.accounts.find(a=>a.id===g.key):null
        const limit=v.limits.find(l=>l.subject===g.key)
        const target=v.targets?.[g.key]
        const split=merged&&lines.length>0&&lines.every(l=>l.weight!=null)
        const parts=split?lines.map(p=>({code:p.ticker,value:p.weight})).sort((a,b)=>venue(a.code).localeCompare(venue(b.code))):[{code:g.codes[0],value:g.weight}]
        const price=lines.find(l=>!l.issue&&l.close)
        const move=merged||cash?null:price?.change
        const count=account?new Set(lines.filter(l=>l.issuer).map(l=>l.ticker)).size:null
        const quantity=lines.reduce((n,l)=>n+Number(l.quantity),0)
        return <details key={mode+g.key} open={g.issue?true:undefined}>
          <summary className="pf-line">
            <span className="pf-identity"><ChevronDown size={14}/><span>
              <b>{!cash&&mode===1?<button className="pf-ticker" onClick={e=>{e.preventDefault();visit('holdings',g.key)}}>{g.name}</button>:g.name}</b>
              {mode===0&&g.fund&&<em>基金未穿透</em>}
              {g.issue&&<em>{g.issue}</em>}
              {limit?.over&&<em>超限</em>}
              <small>{account?null:cash?first?.currency:g.codes.join(' / ')}
                {mode===1&&!cash&&lines.length>0&&<span className="pf-compact-qty"> · {fmt(quantity,0)}</span>}
              </small>
            </span></span>
            <span className="pf-extra">{account?(account.date?count:'—'):merged||cash?'—':lines.length?fmt(quantity,0):'—'}</span>
            <span className="pf-extra" title={account||merged||cash?undefined:price?.price_date}>{account?g.codes[0]:merged?'分股类计价':cash||!price?'—':Number(price.close)+' '+price.currency}</span>
            {mode!==2&&<span className="pf-move" data-direction={Math.sign(Number(move??0))}>{Number(move)>0?'+':''}{pct(move)}</span>}
            <b>{g.issue&&g.amount!==null&&<small>已知</small>}{fmt(g.amount)}</b>
            {account?<span>{sources[account.source]}</span>:<span className="pf-weight">
              {g.weight!=null&&<span className="pf-track" aria-hidden="true">
                {parts.map(({code,value},i)=><i key={i} className={venue(code)} style={{width:value+'%'}}/>)}
                {limit&&<span style={{left:limit.max_bp/100+'%'}}/>}
              </span>}
              {pct(g.weight)}
            </span>}
          </summary>
          {(target!=null||(mode===1&&v.daily?.contribution[g.key]!=null))&&<div className="pf-breakdown">
              {mode===1&&v.daily?.contribution[g.key]!=null&&<small>贡献 {v.daily.contribution[g.key]}pp</small>}
              {target!=null&&<small>目标 {pct(target/100)} {g.weight!=null&&"· 偏离 "+fmt(Number(g.weight)-target/100)+"pp"}</small>}
          </div>}
          {lines.map(p=><Holding key={p.account_id+p.ticker} p={p}/>)}
          {!lines.length&&<p className="pf-breakdown">该日暂无可展示的持仓行。</p>}
        </details>
      })}
      {!matches.length&&<p className="pf-empty">{query?'未找到匹配项，请更换名称、代码或账户。':'暂无持仓记录，请核对账户和业务日期。'}</p>}
      <footer className="pf-row"><span>全部证券小计 <b>¥{fmt(v.stock_total)}</b></span>
        {mode!==2&&<div className="pf-legend"><span>沪深</span><span>香港</span><span>现金</span>{v.limits.length>0&&<span>观察线</span>}</div>}
      </footer>
      <small>展开查看单笔计价依据。基金按单只列示，不穿透底层持仓。</small>
    </section>
    <Exposure v={v}/>
  </div>
}

function Risk({view:v,pid,api,run,refresh}:Props){
  const [issuer,setIssuer]=useState(v.issuers[0]?.key??'')
  const [price,setPrice]=useState('0')
  const [fx,setFx]=useState('0')
  const [shock,setShock]=useState<{change:string;after:string;impact:string}>()
  const subjects=[...v.issuers,...v.securities,...v.cash]
  const [subject,setSubject]=useState(subjects[0]?.key??'')
  const [report,setReport]=useState('')
  const codes=subjects.find(s=>s.key===subject)?.codes??[]
  const path='/'+pid
  return <>
    <div className="pf-grid">
      <section className="pf-panel">
        <h2>发行人集中度</h2>
        {v.issuers.filter(g=>!g.fund&&!g.issue).slice(0,5).map(g=><Bar key={g.key} name={g.name} value={g.weight} code={g.key}/>)}
        <p>前五大合计 {pct(v.top5)} · 未穿透基金 {pct(v.fund_weight)}</p>
        <small>已关联的 A/H 股合并，其他股票按证券分别统计。基金和现金只计入总资产。</small>
        <h3>市场与现金</h3>
        {v.markets.map(g=><Bar key={g.key} name={market[g.key]??g.key} value={g.weight} code={g.key}/>)}
        {v.cash.map(g=><Bar key={g.key} name={g.name} value={g.weight} code={g.key}/>)}
      </section>
      <section className="pf-panel">
        <h2>联合压力试算</h2>
        <p>对同一发行人的各股类同时施加价格变化，再换汇。港元现金只受汇率影响。</p>
        {v.total===null?<p className="pf-note">完整计价后可试算。</p>:<form onSubmit={e=>{e.preventDefault();run(async()=>{
          setShock(await api('/'+pid+'/stress',{day:v.pricing_date,digest:v.digest,issuer,price_bp:Math.round(Number(price)*100),hkd_bp:Math.round(Number(fx)*100)}))
        })}}>
          <label>冲击对象<select value={issuer} onChange={e=>{setIssuer(e.target.value);setShock(undefined)}}>
            {!v.issuers.length&&<option value="">仅现金</option>}
            {v.issuers.map(g=><option key={g.key} value={g.key}>{g.name} · {g.codes.join(' / ')}</option>)}
          </select></label>
          <div className="pf-inline">
            <label>股价变化 (%)<input required type="number" min="-100" max="1000" step="0.01" disabled={!issuer} value={price} onChange={e=>{setPrice(e.target.value);setShock(undefined)}}/></label>
            <label>港元兑人民币 (%)<input required type="number" min="-100" max="1000" step="0.01" value={fx} onChange={e=>{setFx(e.target.value);setShock(undefined)}}/></label>
            <button className="pf-primary">试算影响</button>
          </div>
          {shock&&<output className="pf-note pf-row"><span>金额变动 <b>¥{fmt(shock.change)}</b>（{pct(shock.impact)}）</span><span>试算后 <b>¥{fmt(shock.after)}</b></span></output>}
        </form>}
      </section>
    </div>
    <section className="pf-panel">
      <h2>仓位观察线</h2>
      {v.limits.map(l=><div className="pf-preview" key={l.id}>
        <b>{l.name} · {l.subject.startsWith('cash:')?'现金':l.subject.startsWith('company:')||l.subject.startsWith('single:')?'发行人':l.subject} 上限 {pct(l.max_bp/100)}</b> 当前 {pct(l.weight)}
        {l.points!=null&&<span className={l.over?'pf-warn':''}> {l.over?'超过':'距上限'} {fmt(Math.abs(Number(l.points)))} 个百分点 · ¥{fmt(Math.abs(Number(l.delta)))}</span>}
        <p>{l.effective_from} 起 · {l.reason} {l.report_id&&<Link to={'/research/'+l.report_id}>原研究</Link>} {l.changed?'研究依据已变化或不可用，请复核':''}</p>
      </div>)}
      <small>按含现金的完整总额计算，差额仅说明规模。按所选日期生效，调整后自动更新。</small>
      {!!subjects.length&&<form className="pf-inline" onSubmit={e=>{
        e.preventDefault()
        const data=new FormData(e.currentTarget)
        const limit=String(data.get('limit'))
        run(async()=>{
          await api(path+'/limits',{day:v.pricing_date,digest:v.digest,subject,max_bp:limit===''?null:Math.round(Number(limit)*100),reason:data.get('reason'),report_id:report||null})
          await refresh()
        })
      }}>
        <label>观察对象<select value={subject} onChange={e=>{setSubject(e.target.value);setReport('')}}>
          {subjects.map(g=><option value={g.key} key={g.key}>{g.name} · {v.issuers.includes(g)?'发行人':g.key}</option>)}</select></label>
        <label>上限 (%)<input type="number" min="0" max="100" step="0.01" name="limit" required={!v.limits.some(l=>l.subject===subject)} placeholder="留空撤销"/></label>
        <label>依据<input required maxLength={200} name="reason"/></label>
        <label>关联研究<select value={report} onChange={e=>setReport(e.target.value)}><option value="">不关联</option>
          {codes.filter(c=>v.research[c]).map(c=><option key={c} value={v.research[c].report_id}>{c} · {v.research[c].date}</option>)}</select></label>
        <button className="pf-primary">保存观察线</button>
      </form>}
    </section>
  </>
}

function Review({v}:{v:View}){
  return <section className="pf-panel">
    <h2>研究复核</h2>
    <p>按证券市值排序，缺价优先。含港股的证券市值中，有研究链接 {pct(v.linked)}，同版可比较 {pct(v.comparable)}。</p>
    <small>{v.batch?.id?'Screen · '+v.batch.id:v.batch?.error??'无该日可用的正式研究批次。后来的报告不回填历史。'}</small>
    {v.securities.map(g=>{
      const r=v.research[g.key]
      return <div key={g.key} className="pf-review">
        <div><b>{g.name}</b><small>{g.key} · {pct(g.weight)}</small></div>
        <div>{g.issue&&<em>{g.issue}</em>}
        {r?<><b>{r.historical?'历史研究 · 报价或版本待核':r.grade+' · '+(grade[r.grade]??r.status)+' '+r.status}</b><p>{r.reason}</p>
          <small>研究 {r.date} · 股本 {r.share_date??'待核'}{r.difference!=null?' · 同批价差 '+pct(r.difference):' · 不显示价差'}</small></>:
          isFund(g.key)?'场内基金 · 仅跟踪行情和事件':g.key.endsWith('.HK')?'港股仅跟踪行情和事件':'暂无匹配研究'}</div>
        <div>{r&&<Link to={'/research/'+r.report_id}>报告 <ArrowUpRight size={13}/></Link>}
          {!isFund(g.key)&&!g.key.endsWith('.HK')&&<Link to={'/stock/'+g.key}>财务 <ArrowUpRight size={13}/></Link>}</div>
      </div>
    })}
  </section>
}

function Changes({v}:{v:View}){
  const d=v.difference
  return <section className="pf-panel">
    <h2>金额变化与公司行动</h2>
    {d?<><p>与前一日 {d.day} 相比，资产变化 ¥{fmt(d.net)}。</p>
      {d.price!=null?<div className="pf-inline"><b>价格 ¥{fmt(d.price)}</b><b>汇率 ¥{fmt(d.fx)}</b><b>数量与现金 ¥{fmt(d.balance)}</b></div>:
        <p>证券范围、身份或期间行动影响可比性，仅列净变化。</p>}</>:<p>所选日和前一日需有相同的账户范围与完整计价，才能比较资产变化。</p>}
    <small>金额变化包含资金进出。请到“收益分析”查看扣除外部资金后的收益。分项分别取整，尾差以合计为准。</small>
    {v.events.map((e,i)=><p className="pf-note" key={i}>{e.action_date} · {e.symbol} · {e.source} {e.description||e.action_type}
      {Number(e.cash_dividend_per_10)>0&&' · 每'+unit(e.symbol)+'现金 '+Number(e.cash_dividend_per_10)/10+' '+(e.distribution_currency??'')}
      {Number(e.special_dividend_per_10)>0&&' · 每股特别股息 '+Number(e.special_dividend_per_10)/10}
      {e.payable_date&&' · 支付日 '+e.payable_date} {e.check_shares?' · 核对数量':' · 不自动入账'}</p>)}
    <h3>市场背景 · 价格指数</h3>
    <div className="pf-inline">{v.benchmarks.map(q=><span key={q.symbol}>{q.name||q.symbol} <b>{fmt(q.close)}</b> · {q.price_date??'缺价'}</span>)}</div>
    <h3>账户证据</h3>
    {v.accounts.map(a=><p key={a.id}>{a.alias} · {sources[a.source]} {a.date} {a.confirmed_at&&' · 记录于 '+a.confirmed_at} {a.reason}</p>)}
    <small>按所选日的未复权收盘价和人民币中间价折算。补录、撤销和行情更正会影响回看结果。</small>
  </section>
}

function Overview({view:v,pid,api}:Props){
  const day=v.pricing_date
  const [days,setDays]=useState(30)
  const floor=new Date(Date.parse(day)-days*86400000).toISOString().slice(0,10)
  const start=[floor,...v.accounts.map(a=>a.opening??day)].sort().at(-1)!
  const {data,error}=useRead(start<day?pid+start+day:'',()=>api<Period>('/'+pid+'/performance',{start,day}))
  const end=data?.points.at(-1)
  const drivers=Object.entries(v.daily?.contribution??{}).sort((a,b)=>Math.abs(Number(b[1]))-Math.abs(Number(a[1]))).slice(0,4)
  const alerts=v.events.filter(e=>e.action_date===day||e.payable_date===day)
  return <>
    {(!!drivers.length||!!alerts.length)&&<div className="pf-inline pf-note">
      {drivers.map(([k,x])=><span key={k}>{v.securities.find(r=>r.key===k)?.name??k} <b>{fmt(x,3)} pp</b></span>)}
      {alerts.map((x,i)=><span key={i}>{x.symbol} · {x.payable_date===day?'派付日':x.description||x.action_type}</span>)}
    </div>}
    {start<day&&<section className="pf-panel"><div className="pf-row">
      <div className="pf-inline"><b>累计收益 · {start} 起</b>
        <span style={{color:'#087d83'}}>实盘 {pct(end?.twr)}</span><span style={{color:'#4565c4'}}>沪深300全收益 {pct(end?.H00300)}</span>
        <span style={{color:'#b46d1b'}}>恒指总股息累计 {pct(end?.HSIGTR)}</span></div>
      <div className="pf-tabs">{[30,90,365].map(n=><button key={n} aria-pressed={days===n} onClick={()=>setDays(n)}>近{n}日</button>)}</div>
    </div>
    {error?<small>{error}</small>:!data?<small>核对区间收益…</small>:data.points.some(r=>r.session&&r.twr!=null&&r.day>start)?
      <ResponsiveContainer width="100%" height={148} minWidth={0}><LineChart data={data.points.map(r=>({day:r.day,...Object.fromEntries(['twr','H00300','HSIGTR'].map(k=>[k,r[k as keyof typeof r]==null?null:Number(r[k as keyof typeof r])]))}))}>
        <XAxis dataKey="day" minTickGap={40} tickFormatter={x=>x.slice(5)}/><YAxis width={68} tickFormatter={pct} domain={['auto','auto']}/><Tooltip formatter={x=>pct(Number(x))}/>
        {['twr','H00300','HSIGTR'].map((k,i)=><Curve key={k} name={['实盘','沪深300全收益','恒指总股息累计'][i]} dataKey={k} stroke={['#087d83','#4565c4','#b46d1b'][i]} dot={false} isAnimationActive={false}/>)}
      </LineChart></ResponsiveContainer>:<small>暂无第二个完整交易日，持仓仍按可用行情展示。</small>}
      {data&&end?.twr==null&&<small>净值中断，详见收益分析。</small>}
    </section>}
  </>
}

type Visit=(key:'risk'|'holdings',ticker?:string)=>void
export default function Dashboard(props:Props & {page:string;visit:Visit}){
  const v=props.view
  const tab=['overview','risk','income','review','fundamentals','decisions'].indexOf(props.page)
  const main=v.total===null?undefined:v.issuers.find(g=>!g.fund&&!g.issue)
  const alert=v.limits.filter(l=>l.over)
  const priorPrices=v.lines.filter(l=>!l.issue&&l.price_status==='last_available')
  const carried=v.accounts.filter(a=>a.source==='carried')
  return <>
    <section className="pf-summary">
      <div><span>{v.total===null?'已定价部分':carried.length||priorPrices.length?'估算总资产':'总资产'} · CNY</span>
        <strong>{v.total==null&&v.known==null?'—':'¥'+fmt(v.total??v.known)}</strong>
        <small>{v.pricing_date} · {v.accounts.length} 个账户</small></div>
      <div><span>当日盈亏（元）</span><b>{fmt(v.daily?.profit)}</b><small>{v.daily?pct(v.daily.change):"缺可比期初或行情"}</small></div>
      <div><span>最大发行人仓位</span><b>{pct(main?.weight)}</b><small>{main?.name??(v.total===null?'待完整计价':'暂无股票持仓')}</small></div>
      <div><span>港元计价占比</span><b>{pct(v.hkd)}</b><small>含港元现金</small></div>
      <div><span>港元兑人民币</span><b>{v.fx.value?Number(v.fx.value):'—'}</b><small>{v.fx.fixing_date??'缺汇率'} {v.fx.age_days>0?'沿用 '+v.fx.age_days+' 天':''}</small></div>
    </section>
    {!!priorPrices.length&&<p className="pf-note">{new Set(priorPrices.map(l=>l.ticker)).size} 只证券沿用最近有效收盘价 · {[...new Set(priorPrices.map(l=>l.price_date))].sort().join('、')}。展开持仓查看各自报价日期。</p>}
    {!!carried.length&&<p className="pf-note">按最近确认的持仓数量和现金估算 · {carried.map(a=>a.alias+'（'+a.date+'）').join('、')}。如有变动，请核对持仓或登记交易。</p>}
    {v.total===null&&<div className="pf-alert"><AlertTriangle size={16}/> {v.missing.join('、')} {v.issues>0&&v.issues+' 行无法计价。'} 完整资产、权重和压力结果留空。</div>}
    {alert.length>0&&<div className="pf-signals">
      {alert.map(l=><button key={l.id} onClick={()=>props.visit('risk')}><AlertTriangle size={14}/>{l.name} 高于观察线 {l.points} 个百分点</button>)}
    </div>}
    {tab===0&&<Overview {...props}/>}
    {tab===1&&<Diagnostics {...props}/>}
    {tab===0?<Holdings v={v} visit={props.visit}/>:tab===1?<Risk {...props}/>:tab===2?<Changes v={v}/>:tab===3?<Review v={v}/>:tab===4?<Fundamentals {...props}/>:<Decisions {...props}/>}
  </>
}
