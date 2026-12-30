import { Archive, Comparison, Policy, Windows } from './Comparison'
import { Attribution, Statistics } from './Diagnostics'
import { useState } from 'react'
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { fmt, pct, type Api, type Detail, type Period, type Run, type View } from './types'

const baseLines=[['twr','组合','#087d83'],['sh000300','沪深300','#4565c4'],['hkHSI','恒生指数','#b46d1b']] as const

export default function Performance({pid,day,detail,api,run,view}:{view?:View;pid:string;day:string;detail:Detail;api:Api;run:Run}){
  const balances=detail.ledger.balances
  const ready=detail.accounts.length>0&&detail.accounts.every(a=>balances[a.id])
  const earliest=detail.accounts.flatMap(a=>[a.start_date,balances[a.id]?.opening??'']).sort().at(-1)
  const [start,setStart]=useState(earliest??'')
  const [period,setPeriod]=useState<Period>()
  const [tab,setTab]=useState(4)
  const nav=tab===1
  const [blend,setBlend]=useState(false)
  const lines=blend?[...baseLines,['blend','自定组合','#8257ab'] as const]:baseLines
  if(!ready) return <section className="pf-panel"><h2>收益分析</h2><p>请为每个账户保存期初余额，或从零余额开始，并登记区间内的资金进出和成交。</p></section>
  const end=period?.points.at(-1)
  const numeric=period?.points.map(r=>({day:r.day,nav:r.nav===null?null:Number(r.nav),
    drawdown:r.drawdown,...Object.fromEntries(lines.map(([key])=>[key,r[key]==null?null:Number(r[key])]))}))
  const gaps=period?.points.filter(r=>r.issues.length)??[]
  const conflicts=Object.values(balances).filter(b=>b.reconciliation?.differences.length)
  return <section className="pf-panel pf-returns">
    <div className="pf-row">
      <h2>收益分析</h2>
      <form className="pf-config" onChange={()=>setPeriod(undefined)} onSubmit={e=>{
        e.preventDefault()
        const f=new FormData(e.currentTarget)
        const bp=(key:string)=>f.get(key)?Math.round(Number(f.get(key))*100):undefined
        const mode=f.get('mode')
        const lots=Object.fromEntries(Array.from(f.entries()).filter(([k,v])=>k.startsWith('lot:')&&v).map(([k,v])=>[k.slice(4),Number(v)]))
        const policy=mode?{mode,lots,fee_bp:Number(f.get('cost')),band_bp:bp('band')??1}:undefined
        setPeriod(undefined)
        setBlend(bp('cn')!=null)
        run(async()=>setPeriod(await api<Period>('/'+pid+'/performance',{day,start,policy,cn_bp:bp('cn'),hk_bp:bp('hk'),rf_bp:bp('rf')})))
      }}>
        <label>起始收盘日<input type="date" min={earliest} max={day} value={start} required onChange={e=>{setStart(e.target.value);setPeriod(undefined)}}/></label>
        <Policy detail={detail}/>
        <details><summary>基准与利率</summary>
          <div className="pf-inline">
          <label>沪深300 (%)<input type="number" min="0" max="100" step=".01" name="cn"/></label>
          <label>恒指 (%)<input type="number" min="0" max="100" step=".01" name="hk"/></label>
          <label>年无风险 (%)<input type="number" min="-100" max="1000" step=".01" name="rf"/></label>
          </div><small>自定基准填两项期初占比，余量为零息人民币现金，区间内不再平衡。全部留空只对照原指数。</small>
        </details>
        <button className="pf-primary" disabled={!start||start>=day}>计算至 {day}</button>
      </form>
    </div>
    {start>=day?<p className="pf-alert">需至少两个收盘日，请将上方业务日期调至期初之后。</p>:
      <p>期初按当日收盘后的资产计入。收益按已登记流水计算，请先核对资金、交易和分红。</p>}
    {conflicts.length>0&&<p className="pf-alert">{conflicts.length} 个账户与最近快照不一致，以下结果仅反映流水。</p>}
    {!period&&<Archive detail={detail} view={view}/>}
    {period&&end&&<>
      <div className="pf-metrics">
        {[['期末资产',fmt(end.total)],['净投入',fmt(period.net)],['区间盈亏',fmt(period.profit)],
          ['时间加权 TWR',pct(period.twr)],['资金加权 XIRR · 年化',period.stats&&period.stats.sessions>=60?pct(period.xirr):"—"]].map(([k,v])=>
            <div key={k}><small>{k}</small><strong>{v}</strong></div>)}
      </div>
      {!!gaps.length&&<details className="pf-alert"><summary>{gaps.length} 日存在计价缺口，累计净值在首个缺口处中断。查看原因</summary>
        {gaps.map(r=><p key={r.day}>{r.day} · {r.issues.join('、')}</p>)}</details>}
      <div className="pf-row">
        <div className="pf-tabs">{['累计收益','单位净值','回撤','收益归因','组合对照','回撤与滚动','持仓档案'].map((title,i)=>
          <button key={title} aria-pressed={tab===i} onClick={()=>setTab(i)}>{title}</button>)}</div>
        {tab<3&&<div className="pf-inline">{nav?<b>净值 {fmt(end.nav,4)}</b>:lines.map(([key,name,color])=>
          <span key={key} style={{color}}>{name} <b>{pct(end[key])}</b></span>)}</div>}
      </div>
      {tab===4?<Comparison period={period}/>:tab===5?<Windows period={period}/>:tab===6?<Archive period={period} detail={detail}/>:tab===3?<Attribution period={period}/>:<ResponsiveContainer width="100%" height={300} minWidth={0}>
        <LineChart data={numeric} margin={{top:18,right:22,left:0,bottom:2}}>
          <CartesianGrid vertical={false} stroke="#e4eaf0"/>
          <XAxis dataKey="day" minTickGap={35} tick={{fontSize:11}} tickFormatter={v=>String(v).slice(5)} tickLine={false} axisLine={false}/>
          <YAxis tick={{fontSize:11}} width={64} tickFormatter={v=>nav?fmt(v,4):fmt(v)+'%'} domain={['auto','auto']} tickLine={false} axisLine={false}/>
          <ReferenceLine y={nav?1:0} stroke="#8599ae" strokeDasharray="4 3"/>
          <Tooltip formatter={v=>nav?fmt(Number(v),6):pct(Number(v))}/>
          {tab===2?<Line dataKey="drawdown" name="回撤" stroke="#b84858" dot={false} isAnimationActive={false}/>:nav?<Line dataKey="nav" name="单位净值" stroke="#087d83" strokeWidth={2.6} dot={false} isAnimationActive={false}/>:
            lines.map(([key,name,color])=><Line key={key} dataKey={key} name={name} stroke={color} strokeWidth={key==='twr'?2.6:1.6} dot={false} isAnimationActive={false}/>)}
        </LineChart>
      </ResponsiveContainer>}
      {tab<3&&<Statistics period={period}/>}
      <small>初始净值为 1。入金按日初、出金按日末处理。两项基准均为价格指数，不含红利再投资，恒指折算成人民币。</small>
      <small>XIRR 为实际间隔天数折算的年化收益率，不足 60 个交易日暂不展示。资金流无有效解、检测到多解或关键金额缺失时留空。</small>
      <details><summary>每日估值和资金进出 · {period.points.length} 日</summary>
        <div className="pf-scroll"><table><thead><tr>{['日期','总资产','流入','流出','净值','累计收益','沪深300','恒生指数','汇率日'].map(x=><th key={x}>{x}</th>)}</tr></thead>
          <tbody>{period.points.map(r=><tr key={r.day}><td>{r.day}</td><td>{fmt(r.total)}</td><td>{fmt(r.incoming)}</td><td>{fmt(r.outgoing)}</td>
            <td>{fmt(r.nav,6)}</td><td>{pct(r.twr)}</td><td>{pct(r.sh000300)}</td><td>{pct(r.hkHSI)}</td><td>{r.fx_date??'—'}</td></tr>)}</tbody>
        </table></div>
      </details>
    </>}
  </section>
}
