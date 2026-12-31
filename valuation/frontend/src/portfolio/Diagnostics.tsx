import ReadingTable from '../components/ReadingTable';
import { useRead } from './useRead'
import { useState, useRef, useLayoutEffect } from 'react'
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis, CartesianGrid } from 'recharts'
import type { Props } from './Dashboard'
import { fmt,pct,type Period } from './types'

type RiskRow={key:string;name:string;weight:number;vol:number;risk:number|null;stress:number|null}
type Risk={count:number;window:number;start:string;end:string;effective:number;vol:number;pressure:number;loss:number;
  rolling?:Record<string,number|string|null>[];rows:RiskRow[];pairs:[number,number,number][];full:number[][];calm:number[][];stress:number[][]}
const colors=['#087d83','#4565c4','#ce8627','#b84858','#7757aa']
function heat(x:number|null){
  if(x==null)return {}
  const n=Math.min(1,Math.abs(x))
  return {backgroundColor:'rgba('+(x>=0?'12,107,117':'177,72,39')+','+(.04+n*.89)+')',color:n>.62?'white':'#10283f'}
}
function Meter({value,color}:{value:number|null;color:string}){
  return <td><span className="pf-meter" style={{backgroundImage:'linear-gradient(to right,'+color+'29 '+Math.min(100,Math.abs(value??0))+'%,transparent 0)'}}>{pct(value)}</span></td>
}

function Correlations({data,matrix}:{data:Risk;matrix:'full'|'calm'|'stress'}){
  const ref=useRef<HTMLDivElement>(null)
  const [limit,setLimit]=useState(2)
  const [start,setStart]=useState(0)
  useLayoutEffect(()=>{
    const observer=new ResizeObserver(([entry])=>setLimit(Math.max(1,Math.floor((entry.contentRect.width-126)/68))))
    observer.observe(ref.current!)
    return ()=>observer.disconnect()
  },[])
  const first=Math.min(start, Math.max(0,data.rows.length-limit))
  const end=Math.min(first+limit,data.rows.length)
  return <div className="pf-scroll pf-matrix" ref={ref}>
    {data.rows.length>limit&&<div className="pf-inline">
      <button disabled={!first} onClick={()=>setStart(Math.max(0,first-limit))}>上一组</button>
      <span>第 {first+1}–{end} 列 / {data.rows.length}</span>
      <button disabled={end===data.rows.length} onClick={()=>setStart(end)}>下一组</button>
    </div>}
    <table><thead><tr><th>相关系数</th>{data.rows.slice(first,end).map((r,j)=><th key={r.key} title={r.name}>{first+j+1}</th>)}</tr></thead>
      <tbody>{data.rows.map((r,i)=><tr key={r.key}><th>{i+1} {r.name}</th>
        {data[matrix][i].slice(first,end).map((x,j)=><td key={j} title={r.name+' × '+data.rows[first+j].name+' '+fmt(x,4)} style={heat(x)}>{fmt(x)}</td>)}</tr>)}</tbody>
    </table>
  </div>
}

export function Diagnostics({view:v,pid,api}:Props){
  const [window,setWindow]=useState(60)
  const [mode,setMode]=useState('issuer')
  const [matrix,setMatrix]=useState<'full'|'calm'|'stress'>('full')
  const [sort,order]=useState<'weight'|'risk'|'stress'>('weight')
  const url='/'+pid+'/risk?day='+v.pricing_date+'&window='+window+'&mode='+mode
  const {data,error,reload}=useRead(url,()=>api<Risk>(url))
  return <section className="pf-panel">
    {error?<p role="alert">{error}</p>:!data&&<small>读取中…</small>}
    <div className="pf-row"><h2>风险贡献与相关性</h2>
      <div className="pf-inline">
        <select aria-label="风险分组" value={mode} onChange={e=>{setMode(e.target.value)}}><option value="issuer">按发行人</option><option value="security">按证券</option></select>
        <select aria-label="观察交易日" value={window} onChange={e=>{setWindow(Number(e.target.value))}}>
          {[60,120,250].map(n=><option key={n} value={n}>{n} 日</option>)}</select>
        <button className="pf-primary" onClick={reload}>计算风险</button>
      </div>
    </div>
    <small>按当前仓位回看人民币价格波动，包含港元现金汇率风险。只取同步开市的相邻观测，跳过缺价、分派及待核股数事件。结果为历史情景，不代表实际账户收益。</small>
    {data&&<>
      <div className="pf-metrics">
        <div><small>共同样本 / 目标</small><strong>{data.count} / {data.window}</strong><small>{data.start} — {data.end}</small></div>
        <div><small>有效持仓数（含现金）</small><strong>{fmt(data.effective)}</strong><small>仓位平方和的倒数</small></div>
        <div><small>年化波动</small><strong>{pct(data.vol)}</strong></div>
        <div><small>压力日均跌幅</small><strong>{pct(data.loss)}</strong><small>{data.pressure??0} 个样本</small></div>
      </div>
      {!data.rows.length?<p>有效样本少于 30 日，暂不估计风险贡献。</p>:<>
      <div className="pf-scroll"><ReadingTable>
        <thead><tr><th>持仓</th>{(['weight','risk','stress'] as const).map((key,i)=><th key={key}><button aria-pressed={sort===key} onClick={()=>order(key)}>{['资金权重','波动贡献','压力亏损贡献'][i]} {key===sort?'↓':''}</button></th>)}<th>自身年化波动</th></tr></thead>
        <tbody>{[...data.rows].sort((x,y)=>Number(y[sort])-Number(x[sort])).map(r=><tr key={r.key}><td>{r.name}<small>{r.key.startsWith('company:')?'合并发行人':r.key.replace('single:','')}</small></td>
          <Meter value={r.weight} color={colors[0]}/><Meter value={r.risk} color={colors[1]}/><Meter value={r.stress} color={colors[2]}/><td>{pct(r.vol)}</td></tr>)}</tbody>
      </ReadingTable></div>
      <small>波动贡献按持仓与组合的协方差分配。压力期取组合最差的 20% 观察日中下跌的日期，至少 5 日才分摊亏损。负贡献表示抵消风险。</small>
      <div className="pf-row"><h3>持仓联动</h3><div className="pf-tabs">{(['full','calm','stress'] as const).map((k,i)=>
        <button key={k} aria-pressed={matrix===k} onClick={()=>setMatrix(k)}>{['全样本','非压力期','压力期'][i]}</button>)}</div></div>
      <p>全样本相关性最高 {data.pairs.slice(0,3).map(([x,i,j])=>data.rows[i].name+' × '+data.rows[j].name+' '+fmt(x)).join(' / ')||'—'}</p>
      <Correlations key={mode} data={data} matrix={matrix}/><small>蓝绿表示同向，橙色表示反向。零波动或样本不足留空。</small>
      {data.rolling&&data.rolling.length>1&&data.pairs.length>0&&<>
        <h3>相关性变化 · 滚动 30 个共同观测</h3>
        <div className="pf-inline">{data.pairs.slice(0,3).map(([,i,j],k)=><span key={k} style={{color:colors[k]}}>{data.rows[i].name} × {data.rows[j].name}</span>)}</div>
        <ResponsiveContainer width="100%" height={215} minWidth={0}>
          <LineChart data={data.rolling}><CartesianGrid vertical={false}/><XAxis dataKey="day" minTickGap={42}/><YAxis width={42} domain={[-1,1]}/><Tooltip formatter={v=>fmt(Number(v),3)}/>
            {data.pairs.slice(0,3).map(([,i,j],k)=><Line key={k} dataKey={String(k)} name={data.rows[i].name+' × '+data.rows[j].name} stroke={colors[k]} dot={false} isAnimationActive={false}/>)}
          </LineChart>
        </ResponsiveContainer>
      </>}
      </>}
    </>}
  </section>
}

export function Attribution({period}:{period:Period}){
  const [mode,choose]=useState<'ticker'|'issuer'|'market'|'account'|'kind'>('ticker')
  const a=period.attribution
  if(!a)return <p className="pf-note">区间存在行情或流水拆分缺口，无法核对贡献合计。</p>
  const groups=new Map<string,{name:string;points:number;amount:number}>()
  const byKind=new Map<string,number>()
  for(const r of a.rows){
    const key=r[mode]
    const g=groups.get(key)??{name:mode==='issuer'?r.name:mode==='ticker'?r.name+' '+r.ticker:key,points:0,amount:0}
    g.amount+=r.amount;g.points+=r.points;groups.set(key,g)
    byKind.set(r.kind,(byKind.get(r.kind)??0)+r.amount)
  }
  const values=[...groups.values()].sort((x,y)=>y.points-x.points)
  const max=Math.max(.00001,...values.map(r=>Math.abs(r.points)))
  let acc=0
  const waterfall=[...byKind].map(([k,x])=>{const start=acc;acc+=x;return {k,x,start,end:acc}})
  waterfall.push({k:'合计',x:acc,start:0,end:acc})
  const min=Math.min(0,...waterfall.map(r=>r.end)),range=Math.max(0,...waterfall.map(r=>r.end))-min||1
  return <>
    <div className="pf-row"><h3>收益归因</h3><div className="pf-tabs">{(['ticker','issuer','market','account','kind'] as const).map((k,i)=>
      <button key={k} aria-pressed={mode===k} onClick={()=>choose(k)}>{['证券','发行人','市场','账户','来源'][i]}</button>)}</div></div>
    <div className="pf-scroll"><ReadingTable><thead><tr><th>贡献排序</th><th>损益方向</th><th>盈亏（元）</th><th>贡献（百分点）</th></tr></thead>
      <tbody>{values.map((r,i)=><tr key={i}><td>{r.name}</td><td><div className="pf-water"><i style={{left:50+Math.min(0,r.points)/max*50+'%',width:Math.abs(r.points)/max*50+'%',background:r.points<0?colors[3]:colors[0]}}/></div></td><td>{fmt(r.amount)}</td><td>{fmt(r.points,3)}</td></tr>)}
        <tr><th>合计</th><td/><th>{fmt(period.profit)}</th><th>{fmt(period.twr,3)}</th></tr></tbody></ReadingTable></div>
    <div className="pf-grid">
      <div><h3>盈亏构成 · 元</h3>{waterfall.map(r=><div className="pf-cascade" key={r.k}>{r.k}
        <div className="pf-water"><i style={{left:100*(Math.min(r.start,r.end)-min)/range+'%',width:Math.abs(r.x)/range*100+'%',background:r.k==='合计'?colors[1]:r.x<0?colors[3]:colors[0]}}/></div><b>{fmt(r.x)}</b></div>)}</div>
      <div><h3>累计贡献 · 百分点</h3><div className="pf-inline">{[...byKind.keys()].map((k,i)=><b key={k} style={{color:colors[i]}}>{k}</b>)}</div>
        <ResponsiveContainer width="100%" height={230} minWidth={0}><LineChart data={a.curve}><CartesianGrid vertical={false}/><XAxis dataKey="day" minTickGap={32}/><YAxis width={52}/><Tooltip formatter={v=>fmt(Number(v),3)}/>
          {[...byKind.keys()].map((k,i)=><Line key={k} dataKey={k} stroke={colors[i]} isAnimationActive={false} dot={a.curve.length===1}/>)}</LineChart></ResponsiveContainer></div>
    </div>
    <small>价差含实际买卖，转仓按当日收盘对消。汇兑按期初外币敞口计算，换汇单列成交差。分红按实际入账流水拆分税前额和税费。贡献按前日净值链接，合计对应 TWR。</small>
  </>
}

export function Statistics({period}:{period:Period}){
  const s=period.stats
  if(!s)return null
  return <>
    <div className="pf-metrics pf-facts">{s.stages.map(x=><div key={x.label}><small>{x.label}</small><strong>{pct(x.value)}</strong><small>{x.start} 起</small></div>)}</div>
    <small>起点早于本次区间的阶段收益留空。样本共 {s.sessions} 个交易日，年化波动和零收益下行波动至少需 60 日，夏普需 120 日及无风险利率。</small>
    <div className="pf-metrics pf-facts">{[['最大回撤',pct(s.drawdown)],['当前回撤',pct(s.current)],['最长水下期',s.duration+' 天'],['年化波动',pct(s.volatility)],['下行波动',pct(s.downside)],['夏普',fmt(s.sharpe)],['双边折半换手',pct(s.turnover)]].map(([label,x])=><div key={label}><small>{label}</small><strong>{x}</strong></div>)}</div>
    <h3>月度收益 · 首尾月限区间内</h3>
    <div className="pf-months">{Object.entries(s.monthly).map(([k,x])=><div key={k} style={heat(x/10)}>{k}<b>{pct(x)}</b></div>)}</div>
  </>
}
