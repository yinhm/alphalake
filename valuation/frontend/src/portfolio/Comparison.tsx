import ReadingTable from '../components/ReadingTable';
import type { Snapshot } from './Research'
import { useRead } from './useRead'
import { useNavigate } from 'react-router-dom'
import { useState } from 'react'
import { CartesianGrid, Line, LineChart, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import {fmt,pct,type Api,type Period,type Detail,type Scenario,type View} from './types'

export function Policy({detail}:{detail:Detail}){
  const [mode,setMode]=useState('')
  const symbols=[...new Set([...Object.values(detail.ledger.balances).flatMap(b=>b.positions.map(x=>x.symbol)),
    ...detail.ledger.entries.flatMap(e=>e.symbol&&!e.voided_at?[e.symbol]:[])])].sort()
  return <details><summary>目标模拟{mode?' · 已启用':''}</summary>
    <div className="pf-inline">
      <label>再平衡<select aria-label="再平衡" name="mode" value={mode} onChange={e=>setMode(e.target.value)}>
        <option value="">仅比较实盘与不操作</option><option value="once">目标生效后持有</option>
        <option value="month">每月</option><option value="quarter">每季</option><option value="year">每年</option>
        <option value="band">偏离阈值</option></select></label>
      {mode&&<><label>单边综合费率 (bp)<input type="number" name="cost" required min="0" max="1000" placeholder="1 bp = 0.01%"/></label>
        {mode==='band'&&<label>偏离 (百分点)<input type="number" name="band" required step=".01" min=".01" max="100"/></label>}</>}
    </div>
    {mode&&<><p>填写有证券目标的每手股数。只用当时已登记的目标，按收盘信号在下个可交易日收盘模拟，未设目标的证券保持数量。</p>
      <div className="pf-inline">{symbols.map(s=><label key={s}>{s}<input name={'lot:'+s} type="number" min="1" max="1000000" placeholder="股 / 手"/></label>)}</div>
      <small>限期初唯一持有账户，不跨账户调资或自动换汇。费率为情景假设，成交受同币现金、整手和交易日限制，不会下单。</small></>}
  </details>
}

export function Comparison({period:p}:{period:Period}){
  const h=p.hold,t=p.target,last=p.points.at(-1)!
  const actual:Scenario={total:last.total??undefined,profit:p.profit??undefined,twr:p.twr??undefined,drawdown:p.stats?.drawdown,net:p.net??undefined}
  const valid=p.twr!=null&&!h.gap
  const columns=[['实盘',actual],['不操作',h],...t?[['目标模拟',t] as const]:[]] as const
  const data=p.points.map((r,i)=>({day:r.day,实盘:r.nav==null?null:Number(r.nav),不操作:h.points?.[i]?Number(h.points[i].nav):null,
    目标模拟:t?.points?.[i]?Number(t.points[i].nav):null}))
  const parts=['价差','分红','税费','汇兑','换汇']
  const metrics=[['total','期末资产'],['net','净投入'],['profit','净损益'],['twr','时间加权收益'],['drawdown','最大回撤']] as const
  return <>
    <div className="pf-row"><h3>实盘与期初持仓对照</h3><span>期初 ¥{fmt(p.points[0].total)} · {data[0].day} — {last.day}</span></div>
    {columns.map(([name,r])=>r.gap&&<p className="pf-alert" key={name}>{name}中断 · {r.gap}</p>)}
    <div className="pf-grid pf-comparison">
      <div className="pf-scroll"><ReadingTable><thead><tr><th>人民币</th>{columns.map(([k],i)=><th key={k} style={{color:['#087d83','#4565c4','#a05a0d'][i]}}>{k}</th>)}<th>实盘 − 不操作</th></tr></thead>
        <tbody>{metrics.map(([k,label])=>{
          const ratio=k==='twr'||k==='drawdown'
          const delta=valid&&actual[k]!=null&&h[k]!=null?Number(actual[k])-Number(h[k]):null
          return <tr key={k}><td>{label}</td>{columns.map(([name,r])=><td key={name}>{ratio?pct(r[k]):fmt(r[k])}</td>)}
            <td className="pf-move" data-direction={Math.sign(delta??0)}><b>{delta!=null&&delta>0?'+':''}{fmt(delta)}{delta!=null&&ratio?' pp':''}</b></td></tr>
        })}</tbody></ReadingTable></div>
      <ResponsiveContainer width="100%" height={227} minWidth={0}>
        <LineChart data={data} margin={{top:16,right:18,bottom:0,left:0}}>
          <CartesianGrid vertical={false} stroke="#e4eaf0"/><XAxis dataKey="day" minTickGap={40} tickFormatter={d=>d.slice(5)} tick={{fontSize:11}}/>
          <YAxis domain={['auto','auto']} width={65} tickFormatter={v=>fmt(v,4)} tick={{fontSize:11}}/><ReferenceLine y={1} stroke="#aab8c5"/>
          <Tooltip formatter={v=>fmt(Number(v),6)}/>
          {columns.map(([name],i)=><Line key={name} dataKey={name} stroke={['#087d83','#4565c4','#a05a0d'][i]} strokeWidth={i?2:3} strokeDasharray={i===1?'5 4':undefined} dot={false} isAnimationActive={false}/>)}
        </LineChart>
      </ResponsiveContainer>
    </div>
    <small>净值从 1 起。对照保留期初股数及相同外部资金流，股息留现金。差额包含交易、费用和换汇影响，pp 为百分点。缺口后的路径不外推。</small>
    {!!h.unpaid?.length&&<p className="pf-note">{h.unpaid.length} 项分派尚未核对到账，除息至到账期间净值和回撤受影响。</p>}
    {t&&!t.gap&&<details open><summary>目标执行 · {t.first_signal} 起 · {t.fills?.length} 笔模拟记录</summary>
      <div className="pf-inline">{t.drift?.map(r=><span key={r.symbol}>{r.symbol} 期末 {pct(r.weight)} / 目标 {pct(r.target)}</span>)}</div>
      {!!t.pending?.length&&<p>等待交易日 · {t.pending.join('、')}</p>}
      <div className="pf-scroll"><ReadingTable><thead><tr>{['证券','信号日','执行日','计划数量','模拟数量','原币价','费用'].map(k=><th key={k}>{k}</th>)}</tr></thead>
        <tbody>{t.fills?.map(r=><tr key={r.day+r.symbol}><td>{r.symbol}</td><td>{r.signal}</td><td>{r.day}</td><td>{r.requested}</td><td>{r.shares}</td><td>{r.price}</td><td>{r.fee}</td></tr>)}</tbody></ReadingTable></div>
      <small>正数买入，负数卖出。数量不足时仅执行可负担的整手，未完成部分不借款补足。</small></details>}
    <h3>差额来自哪里 · 实盘减不操作</h3>
    {!p.difference?<p>两条路径尚未完整对账，暂不分摊。</p>:!p.difference.length?<p>两条路径均无损益贡献。</p>:
      <div className="pf-scroll"><ReadingTable><thead><tr>{['证券 / 现金',...parts,'合计（元）','贡献差（pp）'].map(k=><th key={k}>{k}</th>)}</tr></thead>
        <tbody>{p.difference.map(r=><tr key={r.ticker}><td>{r.name}</td>{parts.map(k=><td key={k}>{fmt(r.parts[k]??0)}</td>)}<td><b>{fmt(r.amount)}</b></td><td>{fmt(r.points,3)}</td></tr>)}</tbody></ReadingTable></div>}
  </>
}

export function Windows({period:p}:{period:Period}){
  const stats=p.intervals
  if(!stats)return <p>净值有缺口，无法核对完整区间。</p>
  return <>
    <h3>回撤事件 · 按跌幅排序</h3>
    {!stats.episodes.length?<p>区间内未发生回撤。</p>:<div className="pf-scroll"><ReadingTable><thead><tr>{['前高','低点','恢复','跌幅','下跌天数','修复天数','水下天数','前高至低点贡献（pp）'].map(k=><th key={k}>{k}</th>)}</tr></thead>
      <tbody>{stats.episodes.map(r=><tr key={r.start}><td>{r.start}</td><td>{r.bottom}</td><td>{r.recovery??'尚未恢复'}</td><td>{pct(r.drop)}</td><td>{r.fall}</td><td>{r.recovery?r.duration-r.fall:'—'}</td><td>{r.duration}</td><td>{r.drivers.length?<details><summary>{r.drivers[0].symbol} {fmt(r.drivers[0].points)}</summary>
        {r.drivers.slice(1).map(d=><div key={d.symbol}>{d.symbol} {fmt(d.points)}</div>)}</details>:'—'}</td></tr>)}</tbody></ReadingTable></div>}
    <h3>滚动持有表现</h3>
    {!stats.windows.length?<p>不足 21 个完整交易日，暂无滚动窗口。</p>:<>
      <div className="pf-scroll"><ReadingTable><thead><tr>{['交易日','窗口数','最差','中位','最好','正收益占比'].map(k=><th key={k}>{k}</th>)}</tr></thead>
        <tbody>{stats.windows.map(r=><tr key={r.width}><td>{r.width}</td><td>{r.count}</td><td>{pct(r.worst)}</td><td>{pct(r.median)}</td><td>{pct(r.best)}</td><td>{pct(r.positive)}</td></tr>)}</tbody></ReadingTable></div>
      <small>每个窗口显示累计收益，窗口重叠。正收益占比是历史频率，不代表未来概率。</small>
      {stats.windows.some(w=>w.width===63&&w.count>1)&&<>
        <h3>滚动 63 个交易日 · 收益与年化波动</h3>
        <ResponsiveContainer width="100%" height={240} minWidth={0}><LineChart data={p.points.filter(x=>x.rolling!=null)}>
          <CartesianGrid vertical={false}/><XAxis dataKey="day" minTickGap={32}/><YAxis tickFormatter={pct} width={75}/><Tooltip formatter={v=>pct(Number(v))}/>
          <Line name="累计收益" dataKey="rolling" stroke="#087d83" dot={false} isAnimationActive={false}/>
          <Line name="年化波动" dataKey="rolling_vol" stroke="#4565c4" dot={false} isAnimationActive={false}/>
        </LineChart></ResponsiveContainer></>}
    </>}
  </>
}

export function Archive({period,detail,view,ticker,income,pid,api}:{pid?:string;api?:Api;ticker?:string;income?:boolean;period?:Period;detail:Detail;view?:View}){
  const navigate=useNavigate()
  const [selection,choose]=useState('')
  const [filter,setFilter]=useState('')
  const [scope,setScope]=useState('全部')
  const start=period?.points[0].day
  const entries=detail.ledger.entries.filter(e=>!e.voided_at&&e.symbol&&(!start||e.day>start))
  const balances=Object.values(detail.ledger.balances)
  const current=new Map<string,number>()
  for(const book of balances)for(const pos of book.positions)current.set(pos.symbol,(current.get(pos.symbol)??0)+Number(pos.shares))
  const names=new Map(entries.map(e=>[e.symbol!,e.name||e.symbol!]))
  for(const item of view?.securities??[])names.set(item.key,item.name)
  const rows=period?.archive??[...new Set([...current.keys(),...names.keys()])].sort().map(symbol=>({symbol,name:names.get(symbol)??symbol,initial:null,final:current.get(symbol)??0}))
  const list=rows.filter(r=>(scope==='全部'||(scope==='在仓')===(r.final>0))&&(r.symbol+r.name).toLowerCase().includes(filter.trim().toLowerCase()))
  const selected=list.find(r=>r.symbol===(ticker||selection))??(ticker&&!filter&&scope==='全部'?undefined:list[0])
  const currentRow=view?.securities.find(x=>x.key===selected?.symbol)
  const facts=useRead(!income&&api&&pid&&view?pid+view.pricing_date:'',()=>api!<Snapshot>('/'+pid+'/fundamentals?day='+view?.pricing_date))
  const financial=facts.data?.rows.find(x=>x.code===selected?.symbol)
  const research=selected&&view?.research[selected.symbol]
  const trace=period?.archive.find(r=>r.symbol===selected?.symbol)
  const operations=entries.filter(e=>e.symbol===selected?.symbol)
  const labels:Record<string,string>={buy:'买入',sell:'卖出',dividend:'分红',transfer:'转仓',adjust:'调整股数'}
  const payouts=entries.filter(e=>e.kind==='dividend')
  const actions=(period?.actions??view?.events??[]).filter(e=>e.action_type==='distribution')
  const gains=new Map<string,number>()
  for(const x of period?.attribution?.rows??[])gains.set(x.ticker,(gains.get(x.ticker)??0)+x.amount)
  return <>
    {!income&&<>
    <div className="pf-row"><h3>持仓档案 · {list.length} 项</h3><div className="pf-tabs">{['全部','在仓','已清仓'].map(k=><button key={k} aria-pressed={scope===k} onClick={()=>setScope(k)}>{k}</button>)}</div>
      <input type="search" placeholder="证券名称或代码" aria-label="查找持仓档案" value={filter} onChange={e=>setFilter(e.target.value)}/></div>
    {!period&&<small>截至所选日的账户记录。计算收益后可按区间核对期初、期末与已清仓证券的贡献。</small>}
    {!selected?<p>无匹配证券。</p>:<div className="pf-grid pf-archive">
      <div className="pf-scroll"><ReadingTable><thead><tr><th>证券</th>{period&&<th>期初</th>}<th>期末</th>{period&&<th>损益 · 元</th>}</tr></thead>
        <tbody>{list.map(r=><tr key={r.symbol}><td><button aria-pressed={selected===r} onClick={()=>{choose(r.symbol);if(location.pathname.startsWith('/portfolio/holdings'))navigate('/portfolio/holdings/'+r.symbol)}}>{r.name}{r.name!==r.symbol&&' '+r.symbol}</button></td>
          {period&&<td>{fmt(r.initial,0)}</td>}<td>{r.final?fmt(r.final,0):'已清仓'}</td>{period&&<td>{fmt(period.attribution?gains.get(r.symbol)??0:null)}</td>}</tr>)}</tbody></ReadingTable></div>
      <div><h3>{selected.name} · 账户与交易</h3>
        <p>{selected.symbol} · 市值 ¥{fmt(currentRow?.amount)} · 仓位 {pct(currentRow?.weight)}</p>
        {facts.error&&<small>{facts.error}</small>}
        {financial&&<><h3>经营与估值 · {financial.period??'缺报告期'}</h3>
          <div className="pf-metrics pf-facts">{[['收入同比',pct(financial.growth)],['营业利润同比',pct(financial.profit)],['利润率',pct(financial.margin)],['上年同期',pct(financial.prior_margin)],['ROE',pct(financial.roe)],['PE',fmt(financial.pe)]].map(([k,x])=><div key={k}><small>{k}</small><strong>{x}</strong></div>)}</div>
          {financial.gap&&<small>{financial.gap}</small>}</>}
        {research&&<p><a href={'/research/'+research.report_id}>研究报告 · {research.date}</a> · 条件价值 {fmt(research.condition)} · {research.historical?'历史研究':research.status}</p>}
        {period?.difference?.filter(x=>x.ticker===selected.symbol).map(x=><p key={x.ticker}>相对期初不操作 · ¥{fmt(x.amount)} · {fmt(x.points)} pp</p>)}
        {period?.attribution?.rows.filter(x=>x.ticker===selected.symbol).map((x,i)=><small key={i}>{x.account} · {x.kind} ¥{fmt(x.amount)} · 贡献 {fmt(x.points)} pp</small>)}
        {detail.accounts.map(a=>{
          const pos=detail.ledger.balances[a.id]?.positions.find(x=>x.symbol===selected.symbol)
          return pos&&<p key={a.id}>{a.alias} · {fmt(pos.shares,0)} 股 / 份 · {pos.cost?.basis==='diluted'?'摊薄':'单位'}成本 {fmt(pos.cost?.unit_amount,4)} {pos.cost?.currency}</p>
        })}
        {trace&&trace.prices.length>1&&<>
          <small>原币收盘价 · 买入蓝点 / 卖出橙点</small>
          <ResponsiveContainer width="100%" height={185} minWidth={0}><LineChart data={trace.prices}>
            <CartesianGrid vertical={false}/><XAxis dataKey="day" minTickGap={32} tickFormatter={v=>v.slice(5)}/><YAxis width={58} domain={['auto','auto']}/><Tooltip/>
            <Line name="收盘价" dataKey="close" stroke="#087d83" dot={false} isAnimationActive={false}/>
            {operations.filter(e=>e.price).map(e=><ReferenceDot key={e.id} x={e.day} y={Number(e.price)} r={4} fill={e.kind==='buy'?'#4565c4':'#b46d1b'} ifOverflow="extendDomain"/>)}
          </LineChart></ResponsiveContainer>
        </>}
        {!period&&view?.decisions?.filter(d=>d.subject===selected.symbol||d.entries.some(e=>!e.voided_at&&e.symbol===selected.symbol)).map(d=><p key={d.id}>{d.day} · {d.action} · {d.reason}</p>)}
        {trace?.decisions.map((d,i)=><p key={i}>{d.day} · {d.action} · {d.reason} {d.report_id&&<a href={'/research/'+d.report_id}>查看研究</a>}</p>)}
        {!operations.length?<small>暂无区间内成交或分派流水。</small>:<div className="pf-scroll"><ReadingTable><thead><tr><th>日期</th><th>账户</th><th>类型</th><th>数量</th><th>单价</th><th>现金变动</th></tr></thead>
          <tbody>{operations.map(e=><tr key={e.id}><td>{e.day}</td><td>{detail.accounts.find(a=>a.id===e.account_id)?.alias}</td><td>{labels[e.kind]}</td><td>{fmt(e.shares,0)}</td><td>{e.price??'—'}</td><td>{fmt(e.cash_delta)} {e.currency??(selected.symbol.endsWith('.HK')?'HKD':'CNY')}</td></tr>)}</tbody></ReadingTable></div>}
      </div>
    </div>}
    </>}
    {(!ticker||income)&&<>
    <h3>应收核对 · 除息前持股</h3>
    {!period?.receivables?.length?<small>暂无可核对的区间权益。</small>:<div className="pf-scroll"><ReadingTable><thead><tr>{['除息','账户','证券','股数','币种','税前应收','派付日','到账匹配','税费','实收'].map(x=><th key={x}>{x}</th>)}</tr></thead>
      <tbody>{period.receivables.map((r,i)=><tr key={i}><td>{r.day}</td><td>{r.account}</td><td>{r.symbol}</td><td>{fmt(r.shares,0)}</td><td>{r.currency??'—'}</td><td>{fmt(r.gross)}</td><td>{r.due??'—'}</td>
        <td>{r.received??(r.due&&r.due>period.points.at(-1)!.day?'待派付':'待核对')}</td><td>{r.received?fmt(Number(r.tax)+Number(r.fee)):'—'}</td><td>{fmt(r.net)}</td></tr>)}</tbody></ReadingTable></div>}
    <small>仅按账户、证券、币种、税前金额与派付时间唯一匹配。跨币种、跨区间或拆笔实收请对照流水。应收不计入现金。</small>
    <h3>股息与派付 · 全组合</h3>
    {!payouts.length?<small>没有已登记的分红流水。</small>:<div className="pf-scroll"><ReadingTable><thead><tr>{['到账日','证券','账户','币种','税前','税额','费用','实收'].map(k=><th key={k}>{k}</th>)}</tr></thead>
      <tbody>{payouts.map(e=><tr key={e.id}><td>{e.day}</td><td>{e.symbol}</td><td>{detail.accounts.find(a=>a.id===e.account_id)?.alias}</td><td>{e.currency}</td><td>{fmt(e.amount)}</td><td>{fmt(e.tax)}</td><td>{fmt(e.fee)}</td><td>{fmt(e.cash_delta)}</td></tr>)}</tbody></ReadingTable></div>}
    {!!actions.length&&<><h3>分派日历 · 公告不计入现金</h3><div className="pf-scroll"><ReadingTable><thead><tr>{['除权日','证券','派付日','每十股','特别股息','币种'].map(k=><th key={k}>{k}</th>)}</tr></thead>
      <tbody>{actions.map((e,i)=><tr key={i}><td>{e.action_date}</td><td>{e.symbol}</td><td>{e.payable_date??'未披露'}</td><td>{fmt(e.cash_dividend_per_10,4)}</td><td>{fmt(e.special_dividend_per_10,4)}</td><td>{e.distribution_currency??'—'}</td></tr>)}</tbody></ReadingTable></div></>}
    </>}
  </>
}
