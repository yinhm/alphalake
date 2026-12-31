import ReadingTable from '../components/ReadingTable';
import { useState } from 'react'
import { CartesianGrid,Line,LineChart,ResponsiveContainer,Tooltip,XAxis,YAxis } from 'recharts'
import {fmt,pct,type Api,type Run,type Stats} from './types'

type Result={name:string;gap?:string;twr:string;stats?:Stats;points:{nav:number;day:string}[];components:{symbol:string;initial:number;final:number;contribution:number}[]}
const colors=['#087d83','#4565c4','#b46d1b']

export default function Simulator({day,api,run}:{day:string;api:Api;run:Run}){
  const [count,setCount]=useState(2)
  const [rows,resize]=useState(3)
  const [data,show]=useState<Result[]>()
  const [titles,setTitles]=useState(['方案甲','方案乙','方案丙'])
  const names=titles.slice(0,count)
  const valid=data?.filter(x=>!x.gap)??[]
  const chart=valid[0]?.points.map((p,i)=>({day:p.day,...Object.fromEntries(valid.map((x,k)=>[k,x.points[i].nav]))}))
  return <section className="pf-panel">
    <h2>组合模拟 · 独立配置</h2>
    <p>输入起始权重，余量保留人民币现金。可使用实盘以外已追踪的证券。模拟不改变账户或目标，也不发送订单。</p>
    <form onChange={()=>show(undefined)} onSubmit={e=>{
      e.preventDefault()
      const f=new FormData(e.currentTarget)
      run(async()=>{
        const mixes=names.map((_,i)=>{
          const weights:Record<string,number>={}
          for(let n=0;n<rows;n++){
            const s=String(f.get('s'+n)).trim().toUpperCase()
            const bp=Math.round(Number(f.get(i+'-'+n))*100)
            if(!bp)continue
            if(!/^([0-9]{6}\.(SH|SZ)|[0-9]{5}\.HK)$/.test(s)||s in weights)throw Error('第 '+(n+1)+' 行证券代码错误或重复')
            weights[s]=bp
          }
          return {name:f.get('name'+i),weights}
        })
        show(await api<Result[]>('/simulate',{start:f.get('start'),day,mixes}))
      })
    }}>
      <div className="pf-inline">
        <label>期初收盘日<input name="start" type="date" max={day} required/></label>
        <label>配置数<select value={count} onChange={e=>setCount(Number(e.target.value))}><option>2</option><option>3</option></select></label>
        <button type="button" disabled={rows>=100} onClick={()=>resize(rows+1)}>增加证券</button>
        <button className="pf-primary">对比至 {day}</button>
      </div>
      <div className="pf-scroll"><ReadingTable><thead><tr><th>证券 · 权重 (%)</th>{names.map((x,i)=><th key={i}><input name={'name'+i} aria-label={'方案'+'甲乙丙'[i]+'名称'} value={x} onChange={e=>setTitles(titles.map((name,j)=>j===i?e.target.value:name))} maxLength={40} required/></th>)}</tr></thead>
      <tbody>{Array.from({length:rows},(_,n)=><tr key={n}><td><input aria-label={'证券 '+(n+1)} name={'s'+n} placeholder="00700.HK"/></td>
        {names.map((x,i)=><td key={i}><input aria-label={x+' 权重 '+(n+1)} type="number" name={i+'-'+n} min="0" max="100" step=".01" placeholder="0"/></td>)}</tr>)}</tbody></ReadingTable></div>
    </form>
    <small>期初收盘按比例持有，允许零股。原币税前现金分红按除息日计入并保留，不再投资。忽略费用与税款，不模拟交易可执行性。使用今天选定的证券回看有事后选择偏差。</small>
    {data?.map(x=>x.gap&&<p className="pf-alert" key={x.name}>{x.name} · {x.gap}</p>)}
    {!!valid.length&&<>
      <div className="pf-scroll"><ReadingTable><thead><tr>{['组合','累计收益','最大回撤','年化波动','下行波动','交易日'].map(k=><th key={k}>{k}</th>)}</tr></thead>
        <tbody>{valid.map(x=><tr key={x.name}><td>{x.name}</td><td>{pct(x.twr)}</td><td>{pct(x.stats?.drawdown)}</td><td>{pct(x.stats?.volatility)}</td><td>{pct(x.stats?.downside)}</td><td>{x.stats?.sessions}</td></tr>)}</tbody></ReadingTable></div>
      <small>波动至少需 60 个交易日。单组有效时仅展示该方案，不作优劣比较。</small>
      <ResponsiveContainer width="100%" height={245} minWidth={0}><LineChart data={chart}>
        <CartesianGrid vertical={false}/><XAxis dataKey="day" minTickGap={32}/><YAxis domain={['auto','auto']}/><Tooltip/>
        {valid.map((x,i)=><Line key={x.name} dataKey={String(i)} name={x.name} stroke={colors[i]} isAnimationActive={false} dot={false}/>)}
      </LineChart></ResponsiveContainer>
      {valid.map((x,i)=><div key={x.name}><h3 style={{color:colors[i]}}>{x.name} · 含分派的期末占比与收益贡献</h3>
        {x.components.map(c=><p key={c.symbol}>{c.symbol} · {pct(c.initial)} → {pct(c.final)} · 贡献 {fmt(c.contribution)} pp</p>)}</div>)}
    </>}
  </section>
}
