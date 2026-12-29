import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, ArrowUpRight, ChevronDown } from 'lucide-react'
import { channels, fmt, pct, type Api, type Group, type Line, type Run, type View } from './types'

type Props = {view:View;pid:string;api:Api;run:Run;refresh:()=>Promise<void>}
const market:Record<string,string>={XHKG:'香港',XSHG:'上海',XSHE:'深圳'}
const grade:Record<string,string>={A:'已核对',B:'代理比较',C:'待核条件',D:'无主值'}
const modeNames=['发行人','证券','账户']

function Bar({name,value}:{name:string;value:string|null}){
  return <div className="pf-bar"><span>{name}</span><div><i style={{width:(value??0)+'%'}}/></div><b>{pct(value)}</b></div>
}

function Holding({p}:{p:Line}){
  const cost=p.cost
  return <div className="pf-breakdown">
    <div><b>{p.alias} {p.name}</b> {p.symbol??p.currency} {channels[p.channel??'']}
      <p>{p.issuer?fmt(p.quantity,0)+' 股 × '+(p.close?Number(p.close):'—'):fmt(p.quantity)} {p.currency} × {p.fx_cny?Number(p.fx_cny):'—'} = ¥{fmt(p.amount)}</p>
      {p.issue&&<p className="pf-warn">{p.issue}{p.last_close?' · 最近记录 '+Number(p.last_close)+'，未使用':''}</p>}
      {cost&&<p>{cost.basis==='remaining'?'剩余仓位总成本':'券商摊薄总成本'} {fmt(cost.amount)} {cost.currency} · {cost.fees?'含费':'不含费'} · {cost.source}
        {p.cost_delta!=null&&' · 原币未实现差额 '+fmt(p.cost_delta)}</p>}
    </div>
    <small>{p.issuer&&<>{p.price_source?.toUpperCase()} {p.price_date??'无价格'} {p.price_status==='closed_carried'?'休市沿用':''} {p.price_version?' #'+p.price_version:''}<br/></>}
      {p.currency==='HKD'?'SAFE '+(p.fx_date??'无汇率'):p.currency==='CNY'?'人民币原币':'身份待核'} · {pct(p.weight)}</small>
  </div>
}

function Holdings({v}:{v:View}){
  const [mode,setMode]=useState(0)
  const accounts=v.accounts.map(a=>({key:a.id,name:a.alias,amount:a.total,weight:null,issue:a.total==null?'未完整计价':null,unlinked:false,codes:[a.date??'无确认']}))
  const groups=mode===2?accounts:[...(mode===0?v.issuers:v.securities),...v.cash]
  function belongs(g:Group,p:Line){return mode===2?p.account_id===g.key:mode===0&&p.issuer?p.issuer===g.key:p.ticker===g.key}
  return <section className="pf-panel">
    <div className="pf-row"><h2>持仓明细</h2><div className="pf-tabs">
      {modeNames.map((name,i)=><button key={name} aria-pressed={i===mode} onClick={()=>setMode(i)}>{name}</button>)}
    </div></div>
    <div className="pf-line pf-caption"><span>{modeNames[mode]} · 展开查看价格依据</span><span>人民币金额</span><span>{mode===2?'确认日':'占总资产'}</span></div>
    {groups.map(g=><details key={mode+g.key} open={g.issue?true:undefined}>
      <summary className="pf-line"><span><ChevronDown size={14}/>{g.name}
        {mode===0&&g.unlinked&&!g.key.startsWith('cash:')&&<em>关联待核</em>}
        {g.issue&&<em>{g.issue}</em>}
        {mode!==2&&!g.key.startsWith('cash:')&&<small>{g.codes.join(' · ')}</small>}</span>
        <b>{g.issue&&g.amount!==null?'已知 ':''}{fmt(g.amount)}</b><span>{mode===2?g.codes[0]:pct(g.weight)}</span>
      </summary>
      {v.lines.filter(p=>belongs(g,p)).map(p=><Holding key={p.account_id+p.ticker} p={p}/>)}
    </details>)}
    <p>证券小计 ¥{fmt(v.stock_total)} · 未核实发行人关联的持仓逐只列示。报价币种不代表企业经营币种。</p>
  </section>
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
        <h2>集中度</h2>
        {v.issuers.slice(0,5).map(g=><Bar key={g.key} name={g.name} value={g.weight}/>)}
        <p>已识别发行人前五合计 {pct(v.top5)} · 关联待核 {pct(v.unlinked)}</p>
        <h3>上市地与现金</h3>
        {v.markets.map(g=><Bar key={g.key} name={market[g.key]??g.key} value={g.weight}/>)}
        {v.cash.map(g=><Bar key={g.key} name={g.name} value={g.weight}/>)}
      </section>
      <section className="pf-panel">
        <h2>联合压力试算</h2>
        <p>对同一发行人的各股类同时施加价格变化，再换汇。港元现金只受汇率影响。</p>
        {v.total===null?<p className="pf-note">完整计价后可试算。</p>:<form onSubmit={e=>{e.preventDefault();run(async()=>{
          setShock(await api('/'+pid+'/views/'+v.version+'/stress',{issuer,price_bp:Math.round(Number(price)*100),hkd_bp:Math.round(Number(fx)*100)}))
        })}}>
          <label>冲击对象<select value={issuer} onChange={e=>{setIssuer(e.target.value);setShock(undefined)}}>
            {!v.issuers.length&&<option value="">仅现金</option>}
            {v.issuers.map(g=><option key={g.key} value={g.key}>{g.name} · {g.codes.join(' / ')}</option>)}
          </select></label>
          <div className="pf-inline">
            <label>股价变化 (%)<input required type="number" min="-100" max="1000" step="0.01" disabled={!issuer} value={price} onChange={e=>{setPrice(e.target.value);setShock(undefined)}}/></label>
            <label>港元兑人民币 (%)<input required type="number" min="-100" max="1000" step="0.01" value={fx} onChange={e=>{setFx(e.target.value);setShock(undefined)}}/></label>
            <button>试算影响</button>
          </div>
          {shock&&<output className="pf-note">变动 ¥{fmt(shock.change)} · {pct(shock.impact)} 试算后 ¥{fmt(shock.after)}</output>}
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
      <small>按含现金的完整总额计算，差额仅说明规模。新设或修订会重新计价，旧版保留。</small>
      {!!subjects.length&&<form className="pf-inline" onSubmit={e=>{
        e.preventDefault()
        const data=new FormData(e.currentTarget)
        const limit=String(data.get('limit'))
        run(async()=>{
          await api(path+'/limits',{day:v.pricing_date,version:v.version,subject,max_bp:limit===''?null:Math.round(Number(limit)*100),reason:data.get('reason'),report_id:report||null})
          await refresh()
        })
      }}>
        <label>观察对象<select value={subject} onChange={e=>{setSubject(e.target.value);setReport('')}}>
          {subjects.map(g=><option value={g.key} key={g.key}>{g.name} · {v.issuers.includes(g)?'发行人':g.key}</option>)}</select></label>
        <label>上限 (%)<input type="number" min="0" max="100" step="0.01" name="limit" required={!v.limits.some(l=>l.subject===subject)} placeholder="留空撤销"/></label>
        <label>依据<input required maxLength={200} name="reason"/></label>
        <label>关联研究<select value={report} onChange={e=>setReport(e.target.value)}><option value="">不关联</option>
          {codes.filter(c=>v.research[c]).map(c=><option key={c} value={v.research[c].report_id}>{c} · {v.research[c].date}</option>)}</select></label>
        <button>保存观察线</button>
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
          g.key.startsWith('HKEX:')?'港股仅跟踪行情和事件':'暂无匹配研究'}</div>
        <div>{r&&<Link to={'/research/'+r.report_id}>报告 <ArrowUpRight size={13}/></Link>}
          {!g.key.startsWith('HKEX:')&&<Link to={'/stock/'+g.key}>财务 <ArrowUpRight size={13}/></Link>}</div>
      </div>
    })}
  </section>
}

function Changes({v}:{v:View}){
  const d=v.difference
  return <section className="pf-panel">
    <h2>金额变化与公司行动</h2>
    {d?<><p>与 {d.day} 同账户范围的确认版本 v{d.version} 相比，资产变化 ¥{fmt(d.net)}。</p>
      {d.price!=null?<div className="pf-inline"><b>价格 ¥{fmt(d.price)}</b><b>汇率 ¥{fmt(d.fx)}</b><b>数量与现金 ¥{fmt(d.balance)}</b></div>:
        <p>证券范围、身份或期间行动影响可比性，仅列净变化。</p>}</>:<p>需要两个同范围且完整的确认点才能解释金额变化。试算不参与比较。</p>}
    <small>未接入外部现金流，金额变化不能作为投资收益。分项分别取整，尾差以合计为准。</small>
    {v.events.map((e,i)=><p className="pf-note" key={i}>{e.action_date} · {e.symbol} · {e.source} {e.description||e.action_type}
      {Number(e.cash_dividend_per_10)>0&&' · 每股现金 '+Number(e.cash_dividend_per_10)/10+' '+(e.distribution_currency??'')}
      {Number(e.special_dividend_per_10)>0&&' · 每股特别股息 '+Number(e.special_dividend_per_10)/10}
      {e.payable_date&&' · 支付日 '+e.payable_date} {e.check_shares?' · 核对股数':' · 不自动入账'}</p>)}
    <h3>市场背景 · 价格指数</h3>
    <div className="pf-inline">{v.benchmarks.map(q=><span key={q.symbol}>{q.name||q.symbol} <b>{fmt(q.close)}</b> · {q.price_date??'缺价'}</span>)}</div>
    <h3>账户证据</h3>
    {v.accounts.map(a=><p key={a.id}>{a.alias} · {a.date?'最近确认 '+a.date+' v'+a.revision+' · '+a.confirmed_at:'未确认'} {a.reason}</p>)}
    <small>保存时间 {v.created_at} · {v.policy} · 港元汇率发布号 {v.fx.release_id??'缺失'}</small>
  </section>
}

export default function Dashboard(props:Props){
  const v=props.view
  const [tab,setTab]=useState(0)
  const main=v.issuers.find(g=>!g.unlinked&&!g.issue)
  const alert=v.limits.filter(l=>l.over)
  const review=v.securities.find(g=>['C','D'].includes(v.research[g.key]?.grade))
  const statuses=v.accounts.map(a=>a.alias+' '+(a.date??'未确认')).join('、')
  return <>
    <section className="pf-summary">
      <div><span>{v.total===null?'已定价部分':v.mode==='estimate'?'试算总额':'确认资产'} · CNY</span>
        <strong>¥{fmt(v.total??v.known)}</strong><small>{v.lines.length-v.issues} / {v.lines.length} 行已计价 · 含现金</small></div>
      <div><span>最大已识别发行人</span><b>{main?.name??'—'}</b><small>{pct(main?.weight)}</small></div>
      <div><span>港元计价占比</span><b>{pct(v.hkd)}</b><small>含港元现金</small></div>
      <div><span>港元中间价</span><b>{v.fx.value?Number(v.fx.value):'—'}</b><small>{v.fx.fixing_date??'缺汇率'} {v.fx.age_days>0?'· 沿用 '+v.fx.age_days+' 天':''}</small></div>
    </section>
    <p>账户确认 · {statuses}</p>
    {v.total===null&&<div className="pf-alert"><AlertTriangle size={16}/> {v.missing.join('、')} {v.issues>0&&v.issues+' 行无法计价。'} 完整资产、权重和压力结果留空。</div>}
    {review&&<button onClick={()=>setTab(3)}>优先复核 · {review.name} {pct(review.weight)} · {grade[v.research[review.key].grade]}</button>}
    {alert.map(l=><button key={l.id} className="pf-warn" onClick={()=>setTab(1)}>{l.name} 高于观察线 {l.points} 个百分点</button>)}
    <nav className="pf-nav" aria-label="组合分析">{['持仓总览','风险与试算','变化与事件','研究复核'].map((name,i)=>
      <button key={name} aria-pressed={tab===i} onClick={()=>setTab(i)}>{name}</button>)}</nav>
    {tab===0?<Holdings v={v}/>:tab===1?<Risk {...props}/>:tab===2?<Changes v={v}/>:<Review v={v}/>}
  </>
}
