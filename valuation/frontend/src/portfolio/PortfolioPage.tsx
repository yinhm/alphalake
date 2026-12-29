import { useEffect, useRef, useState } from 'react'
import { ChevronRight, LockKeyhole, LogOut, Plus, RefreshCw, Wallet } from 'lucide-react'
import type { Api, Catalog, Detail, View } from './types'
import { stamp } from './types'
import Accounts from './Accounts'
import Dashboard from './Dashboard'
import './portfolio.css'

const root = '/api/portfolios'
const local = ['127.0.0.1','localhost','[::1]'].includes(location.hostname)
const example = [['中国移动 · A + H',47.34],['腾讯控股',23.57],['安克创新',19.59],['两币现金',9.51]] as const

function Welcome({unlock}:{unlock:(key:string)=>void}) {
  return <div className="pf-welcome">
    <section className="pf-panel">
      <LockKeyhole size={27} />
      <h2>打开我的组合</h2>
      <p>统一查看沪深、香港账户与现金。按发行人合并两地持股，核对报价、风险和研究进展。</p>
      {local ? <form onSubmit={e=>{e.preventDefault(); unlock(String(new FormData(e.currentTarget).get('key')).trim())}}>
        <label>本机访问密钥<input name="key" type="password" autoComplete="off" placeholder="粘贴组合专用密钥" required /></label>
        <button className="pf-primary">解锁组合 <ChevronRight size={16}/></button>
        <small>从服务所在项目的 <code>config/portfolio.token</code> 读取。密钥仅保存在当前页面内存中。</small>
      </form> : <p className="pf-note">仅可在本机打开。请直接访问服务端的 localhost，或使用 SSH 本地端口转发，再通过 localhost 访问。</p>}
      <small>使用账户别名、总持有股数和已结算现金。请勿输入真实账号或券商密码。</small>
    </section>
    <section className="pf-example">
      <div className="pf-row"><span>示例组合 · 人民币</span><span>2026-12-28</span></div>
      <strong>¥255,284.62</strong>
      <div className="pf-stack">{example.map(([name,value])=><i key={name} style={{width:value+'%'}}/>)}</div>
      {example.map(([name,value])=><div className="pf-row" key={name}><span>{name}</span><b>{value}%</b></div>)}
      <p>两个账户分别持有中国移动 A 股和港股。按发行人合并后，持仓超过 40% 示例观察线 7.34 个百分点。</p>
      <small>演示股数及现金，按历史行情计算。不会写入你的账户。</small>
    </section>
  </div>
}

export default function PortfolioPage() {
  const key = useRef('')
  const dirty = useRef(false)
  const discard=()=>!dirty.current||window.confirm('持仓有未确认的更改。放弃这些更改并继续？')
  const [catalog,setCatalog]=useState<Catalog>()
  const [pid,setPid]=useState('')
  const [day,setDay]=useState('')
  const [detail,setDetail]=useState<Detail>()
  const [view,setView]=useState<View>()
  const [editing,setEditing]=useState(false)
  const [creating,setCreating]=useState(false)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [message,setMessage]=useState('')
  const [mode,setMode]=useState('confirmed')
  const [editKey,setEditKey]=useState(0)
  function lock() {
    dirty.current=false
    key.current=''
    setCatalog(undefined);setDetail(undefined);setView(undefined);setPid('');setDay('')
    setEditing(false);setCreating(false);setMode('confirmed');setMessage('');setError('')
  }
  useEffect(()=>{
    const hide=()=>lock()
    const leave=(e:BeforeUnloadEvent)=>{if(dirty.current){e.preventDefault();e.returnValue=true}}
    const navigate=(e:MouseEvent)=>{
      if(e.target instanceof Element && e.target.closest('a[href]') && !discard()) {
        e.preventDefault(); e.stopPropagation()
      }
    }
    window.addEventListener('beforeunload',leave)
    document.addEventListener('click',navigate,true)
    window.addEventListener('pagehide',hide)
    return ()=>{
      key.current=''
      window.removeEventListener('pagehide',hide)
      window.removeEventListener('beforeunload',leave)
      document.removeEventListener('click',navigate,true)
    }
  },[])
  const api:Api = async (path,body)=>{
    const token=key.current
    const r=await fetch(root+path,{method:body===undefined?'GET':'POST',cache:'no-store',credentials:'omit',
      headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify(body)})
    if(!token || key.current!==token) throw Error('已锁定')
    const value=await r.json()
    if(!r.ok) {
      if(r.status===401||r.status===403) lock()
      throw Error(typeof value.detail==='string'?value.detail:'请核对代码、股数、金额及所有必填项')
    }
    return value
  }
  async function run(task:()=>Promise<void>){
    if(busy) return
    setBusy(true);setMessage('');setError('')
    try{await task()}catch(e){setError(e instanceof Error?e.message:'加载失败')}
    finally{setBusy(false)}
  }
  async function open(id=pid,date=day,showEditor=false,selected?:View){
    const cat=await api<Catalog>('')
    const next=id||cat.portfolios[0]?.id||''
    const when=date||cat.today
    const data=next?await api<Detail>('/'+next+'?day='+when):undefined
    const latest=data?.history.find(h=>h.pricing_date===when)??data?.history[0]
    const saved=selected??(latest?await api<View>('/'+next+'/views/'+latest.version):undefined)
    dirty.current=false
    setCatalog(cat);setPid(next);setDay(when);setDetail(data);setView(saved)
    setCreating(!next);setEditing(showEditor||!saved);setEditKey(k=>k+1)
  }
  const reprice=async (which=mode,date=day)=>{
    const result=await api<View>('/'+pid+'/views',{day:date,mode:which})
    await open(pid,date,false,result)
    setMessage('已读取保存版本 v'+result.version+' · '+result.pricing_date)
  }
  return <div className="pf" data-knowledge-ignore>
    <div className="pf-row pf-heading">
      <div><h1><Wallet size={23}/> 投资组合</h1><small>沪深与香港 · 收盘持仓 · 人民币计价</small></div>
      {catalog&&<button disabled={busy} onClick={()=>{if(discard())lock()}}><LogOut size={15}/> 锁定</button>}
    </div>
    {error&&<div role="alert" className="pf-alert">{error}</div>}
    {(busy||message)&&<p role="status">{busy?'正在核对，请稍候…':message}</p>}
    <fieldset disabled={busy}>
    {!catalog?<Welcome unlock={secret=>run(async()=>{key.current=secret;await open()})}/>:<>
      <div className="pf-panel pf-toolbar">
        {pid&&<>
          <label>组合<select value={pid} onChange={e=>{if(discard())run(()=>open(e.target.value))}}>{catalog.portfolios.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          <label>业务日期<input type="date" max={catalog.today} value={day} onChange={e=>{if(e.target.value&&discard())run(()=>open(pid,e.target.value,editing))}}/></label>
          <label>计价依据<select value={mode} onChange={e=>setMode(e.target.value)}>
            <option value="confirmed">仅当日确认</option><option value="estimate">沿用上次余额试算</option></select></label>
          <button className="pf-primary" disabled={!detail?.accounts.length} onClick={()=>{if(discard())run(()=>reprice())}}><RefreshCw size={15}/> 计价并保存</button>
          <button onClick={()=>{if(discard()){dirty.current=false;setEditing(!editing)}}}>{editing?'返回总览':'账户与持仓'}</button>
          <button onClick={()=>setCreating(!creating)}><Plus size={15}/> 新组合</button>
        </>}
        {creating&&<form className="pf-inline" onSubmit={e=>{e.preventDefault();const name=String(new FormData(e.currentTarget).get('name'))
          if(discard())run(async()=>{const p=await api<{id:string}>('',{name});await open(p.id)})}}>
          <label>组合名称<input name="name" maxLength={40} required placeholder="例如 长期投资"/></label><button className="pf-primary">创建组合</button>
        </form>}
      </div>
      {mode==='estimate'&&<p className="pf-note">试算假定各账户最近一次确认后的数量和现金不变。跨拆并股等事件须重新确认。</p>}
      {detail&&editing&&<Accounts key={editKey} {...{pid,catalog,day,detail,api,run,discard}} changed={()=>{dirty.current=true}} refresh={async(msg)=>{
        await open(pid,day,true);setMessage(msg)
      }}/>}
      {detail&&!editing&&<>
        {view?<><div className="pf-row pf-versions">
          <div><b>{view.pricing_date}</b> {view.mode==='estimate'?'按过往余额试算':'同日确认计价'} · v{view.version}</div>
          <label>已保存版本<select value={view.version} onChange={e=>run(async()=>setView(await api<View>('/'+pid+'/views/'+e.target.value)))}>
            {detail.history.map(v=><option key={v.version} value={v.version}>{stamp(v)}</option>)}</select></label>
        </div>
        {(view.pricing_date!==day || (view.accounts.length!==detail.accounts.length || detail.accounts.some(a=>!view.accounts.some(source=>source.id===a.id&&source.date===(a.snapshot?.as_of??null)&&source.revision===(a.snapshot?.revision??null)))))&&
          <p className="pf-alert">当前展示已保存的历史结果。日期、账户或持仓已有差异，按所选业务日期重新计价后查看新结果。</p>}
        <Dashboard key={pid+view.version} {...{view,api,pid,run}} refresh={()=>reprice(view.mode,view.pricing_date)}/>
        </>:<section className="pf-panel"><h2>尚无计价版本</h2><p>加入账户并确认持仓后，选择业务日期，点击“计价并保存”。</p><button onClick={()=>setEditing(true)}>管理账户</button></section>}
      </>}
    </>}
    </fieldset>
  </div>
}
