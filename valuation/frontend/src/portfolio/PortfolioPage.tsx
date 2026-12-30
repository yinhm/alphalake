import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { ChevronDown, ChevronRight, LockKeyhole, Lock, Plus, RefreshCw, Settings2, ShieldCheck, History } from 'lucide-react'
import type { Catalog, Detail, View } from './types'
import { stamp } from './types'
import Accounts from './Accounts'
import Dashboard from './Dashboard'
import Journal from './Journal'
import Performance from './Performance'
import './portfolio.css'

const root = '/api/portfolios'
const canUnlock = location.protocol==='https:' || ['127.0.0.1','localhost','[::1]'].includes(location.hostname)
const example = [
  ['中国移动',20.81,26.53,0,47.34],['腾讯控股',0,23.57,0,23.57],
  ['安克创新',19.59,0,0,19.59],['两币现金',0,0,9.51,9.51],
] as const

function Example(){
  return <section className="pf-example">
    <div className="pf-row"><h2>合并持仓示例</h2><time>2026-12-28</time></div>
    <div className="pf-legend"><span>沪深</span><span>香港</span><span>现金</span></div>
    <div className="pf-demo-chart">
      {example.map(([name,cn,hk,cash,total])=><div key={name}>
        <span>{name}</span>
        <div className="pf-track">
          <i style={{width:cn*2+'%'}}/><i style={{width:hk*2+'%'}}/><i style={{width:cash*2+'%'}}/>
        </div>
        <b>{total}%</b>
      </div>)}
      <div aria-hidden="true"><span/><div className="pf-axis"><span>0</span><span>20%</span><span>40%</span></div></div>
    </div>
    <p>中国移动 A 股占 20.81%，H 股占 26.53%。合并后超过 40% 的观察线 <b>7.34 个百分点</b>。</p>
    <small>使用示例持仓和历史收盘价，不计入你的组合。</small>
  </section>
}

function Welcome({unlock,error}:{unlock:(key:string)=>void;error:string}) {
  return <div className="pf-welcome">
    <section className="pf-access">
      <LockKeyhole size={25} />
      <h1>投资组合</h1>
      <p>合并沪深和香港账户，按人民币查看持仓、现金与风险。</p>
      {canUnlock ? <form onSubmit={e=>{
        e.preventDefault()
        unlock(String(new FormData(e.currentTarget).get('key')).trim())
        e.currentTarget.reset()
      }}>
        <label>组合访问密钥<input name="key" type="password" autoComplete="off" placeholder="输入组合专用密钥" required /></label>
        {error&&<div role="alert" className="pf-alert">{error}</div>}
        <button className="pf-primary">解锁组合 <ChevronRight size={16}/></button>
        <small><ShieldCheck size={15}/> 本浏览器记住登录 30 天，可随时锁定。</small>
      </form> : <p className="pf-alert">远程访问请使用 HTTPS 地址。当前连接无法提交密钥。</p>}
      <details><summary>如何获取密钥？</summary>
        <p>请向组合所有者获取密钥。所有者可在服务端 <code>config/portfolio.token</code> 查看。持有密钥的人可以查看和修改所有组合。</p>
      </details>
    </section>
    <Example/>
  </div>
}

export default function PortfolioPage() {
  const generation = useRef(0)
  const channel = useRef<BroadcastChannel|null>(null)
  const [checking,setChecking]=useState(canUnlock)
  const dirty = useRef(false)
  const discard=()=>!dirty.current||window.confirm('有未确认的更改。放弃这些更改并继续？')
  const [catalog,setCatalog]=useState<Catalog>()
  const [pid,setPid]=useState('')
  const [day,setDay]=useState('')
  const [detail,setDetail]=useState<Detail>()
  const [view,setView]=useState<View>()
  const [selectedBook,setSelectedBook]=useState<string>()
  const [page,setPage]=useState<'overview'|'journal'|'performance'>('overview')
  const [editing,setEditing]=useState(false)
  const [creating,setCreating]=useState(false)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [message,setMessage]=useState('')
  const [mode,setMode]=useState('confirmed')
  const [pricing,setPricing]=useState(false)
  const [editKey,setEditKey]=useState(0)
  function lock() {
    dirty.current=false
    generation.current++
    setCatalog(undefined);setDetail(undefined);setView(undefined);setPid('');setDay('')
    setSelectedBook(undefined);setPage('overview');setEditing(false);setCreating(false);setMode('confirmed');setPricing(false);setMessage('');setError('')
  }
  const restore = useEffectEvent(async()=>{
    if(!canUnlock) return
    const current=generation.current
    try {await open('','')}
    catch(e) {
      if(current===generation.current) setError(e instanceof Error?e.message:'无法恢复登录')
    } finally {
      if(current===generation.current) setChecking(false)
    }
  })
  useEffect(()=>{
    const invalidate=()=>{generation.current++}
    const events = 'BroadcastChannel' in window ? new BroadcastChannel('portfolio') : null
    channel.current=events
    if(events) events.onmessage=()=>{lock();setChecking(false)}
    const hide=()=>{lock();setChecking(canUnlock)}
    const show=(e:PageTransitionEvent)=>{if(e.persisted) void restore()}
    void restore()
    const leave=(e:BeforeUnloadEvent)=>{if(dirty.current){e.preventDefault();e.returnValue=true}}
    const navigate=(e:MouseEvent)=>{
      if(e.target instanceof Element && e.target.closest('a[href]') && !discard()) {
        e.preventDefault(); e.stopPropagation()
      }
    }
    window.addEventListener('beforeunload',leave)
    document.addEventListener('click',navigate,true)
    window.addEventListener('pagehide',hide)
    window.addEventListener('pageshow',show)
    return ()=>{
      invalidate()
      events?.close()
      window.removeEventListener('pagehide',hide)
      window.removeEventListener('pageshow',show)
      window.removeEventListener('beforeunload',leave)
      document.removeEventListener('click',navigate,true)
    }
  },[])
  async function api<T>(path:string,body?:unknown,secret?:string):Promise<T>{
    const current=generation.current
    const headers=new Headers({'Content-Type':'application/json'})
    if(secret) headers.set('Authorization','Bearer '+secret)
    const r=await fetch(root+path,{method:body===undefined?'GET':'POST',cache:'no-store',credentials:'same-origin',
      redirect:'error',headers,body:JSON.stringify(body)})
    const value=await r.json()
    if(current!==generation.current) throw Error('已锁定')
    if(!r.ok) {
      if(r.status===401||r.status===403) {
        lock();setChecking(false)
        if(r.status===403 && checking) setError(value.detail)
      }
      throw Error(typeof value.detail==='string'?value.detail:'请核对代码、股数、金额及所有必填项')
    }
    return value
  }
  async function logout(){
    lock()
    try{await api('/logout',{});channel.current?.postMessage('locked')}
    catch{throw Error('已隐藏组合，未确认会话已撤销。请清除此站点的 Cookie 后离开。')}
  }
  async function run(task:()=>Promise<void>){
    if(busy) return
    setBusy(true);setMessage('');setError('')
    try{await task()}catch(e){setError(e instanceof Error?e.message:'加载失败')}
    finally{setBusy(false)}
  }
  async function open(id=pid,date=day,showEditor=false,selected?:View,section:typeof page='overview'){
    const cat=await api<Catalog>('')
    const next=id||cat.portfolios[0]?.id||''
    const when=date||cat.today
    const data=next?await api<Detail>('/'+next+'?day='+when):undefined
    const latest=data?.history.find(h=>h.pricing_date===when)??data?.history[0]
    const saved=selected??(latest?await api<View>('/'+next+'/views/'+latest.version):undefined)
    dirty.current=false
    setCatalog(cat);setPid(next);setDay(when);setDetail(data);setView(saved)
    if(next!==pid) setSelectedBook(undefined)
    setPage(section)
    setMode(data?.accounts.length && data.accounts.every(a=>data.ledger?.balances[a.id])?'ledger':'confirmed')
    setCreating(!next);setEditing(section==='overview'&&(showEditor||!saved));setEditKey(k=>k+1)
  }
  const reprice=async (which=mode,date=day)=>{
    const result=await api<View>('/'+pid+'/views',{day:date,mode:which})
    await open(pid,date,false,result)
    setPricing(false)
  }
  return <div className="pf" data-knowledge-ignore>
    {catalog&&<header className="pf-row pf-heading">
      <div className="pf-inline">
        <h1>投资组合</h1>
        {pid&&<>
          <select aria-label="组合" disabled={busy} value={pid} onChange={e=>{if(discard())run(()=>open(e.target.value))}}>
            {catalog.portfolios.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <button className="pf-quiet" aria-expanded={creating} disabled={busy} onClick={()=>setCreating(!creating)}><Plus size={15}/>新组合</button>
        </>}
      </div>
      <div className="pf-inline">
        {pid&&<button disabled={busy} onClick={()=>{if(discard()){dirty.current=false;setPage('overview');setEditing(!editing)}}}>
          <Settings2 size={15}/>{editing?'返回总览':'账户与持仓'}
        </button>}
        <button className="pf-quiet" disabled={busy} onClick={()=>{if(discard())run(logout)}}><Lock size={14}/>锁定</button>
      </div>
    </header>}
    {catalog&&error&&<div role="alert" className="pf-alert">{error}</div>}
    {(checking||busy||message)&&<p role="status" className={busy||checking?'pf-progress':'pf-note'}>{checking||busy?'正在核对，请稍候…':message}</p>}
    <fieldset disabled={busy}>
    {checking?null:!catalog?<Welcome error={error} unlock={secret=>run(async()=>{await api('/session',{},secret);await open()})}/>:<>
      {creating&&<div className={pid?'pf-panel':'pf-welcome'}>
        <section className={pid?'':'pf-access'}>
          {!pid&&<><h2>创建第一个组合</h2><p>先为组合命名，再添加账户。你可以把多个账户放在一起，统一核对持仓和现金。</p></>}
          <form className={pid?'pf-inline':''} onSubmit={e=>{e.preventDefault();const name=String(new FormData(e.currentTarget).get('name'))
            if(discard())run(async()=>{const p=await api<{id:string}>('',{name});await open(p.id)})}}>
            <label>组合名称<input name="name" maxLength={40} required placeholder="例如 长期投资"/></label>
            <button className="pf-primary"><Plus size={15}/>创建组合</button>
            {pid&&<button type="button" onClick={()=>setCreating(false)}>取消</button>}
          </form>
        </section>
        {!pid&&<Example/>}
      </div>}
      {pid&&<nav className="pf-nav pf-business" aria-label="组合业务">
        {([['overview','资产与风险'],['journal','交易流水'],['performance','收益分析']] as const).map(([key,title])=>
          <button key={key} aria-pressed={!editing&&page===key} onClick={()=>{
            if(page===key&&!editing)return
            if(discard()){dirty.current=false;setPage(key);setEditing(false);setError('');setMessage('')}
          }}>{title}</button>)}
      </nav>}
      {pid&&<div className="pf-toolbar">
        {page==='overview'&&!editing&&view&&<button className="pf-toggle" aria-expanded={pricing} aria-controls="pf-pricing" onClick={()=>setPricing(!pricing)}>
          计价<ChevronDown size={14}/>
        </button>}
        <div id="pf-pricing">
        <label>业务日期<input type="date" max={catalog.today} value={day} onChange={e=>{if(e.target.value&&discard())run(()=>open(pid,e.target.value,editing,undefined,page))}}/></label>
        {page==='overview'?<><label>计价依据<select value={mode} onChange={e=>setMode(e.target.value)}>
          <option value="ledger">按交易流水</option><option value="confirmed">仅当日确认</option><option value="estimate">沿用上次余额试算</option></select></label>
        <button className="pf-primary" disabled={!detail?.accounts.length} onClick={()=>{if(discard())run(()=>reprice())}}><RefreshCw size={15}/>计价并保存</button>
        {mode==='estimate'&&<p className="pf-note">试算沿用上次确认的股数和现金。发生拆股、并股等变动后，请重新确认。</p>}</>:<small>{page==='journal'?'显示截至业务日期的账簿':'业务日期为收益区间终点'} · 人民币计价</small>}
        </div>
        {page==='overview'&&!editing&&view&&detail&&<label className="pf-version"><History size={15}/><span>已保存版本</span>
          <select aria-label="已保存版本" value={view.version} onChange={e=>run(async()=>setView(await api<View>('/'+pid+'/views/'+e.target.value)))}>
            {detail.history.map(v=><option key={v.version} value={v.version}>{stamp(v)}</option>)}
          </select>
        </label>}
      </div>}
      {detail&&page==='journal'&&<Journal key={editKey} selected={selectedBook} {...{pid,day,detail,api,run,discard}}
        changed={v=>{dirty.current=v}} refresh={async (msg,id)=>{
          dirty.current=false
          await open(pid,day,false,undefined,'journal')
          setSelectedBook(id);setMessage(msg)
        }} price={()=>reprice('ledger')}/>}
      {detail&&page==='performance'&&<Performance key={editKey} {...{pid,day,detail,api,run}}/>}
      {detail&&editing&&<Accounts key={editKey} {...{pid,day,detail,api,run,discard}} changed={()=>{dirty.current=true}} refresh={async(msg)=>{
        await open(pid,day,true);setMessage(msg)
      }}/>}
      {detail&&!editing&&page==='overview'&&<>
        {view?<>
        {((mode==='ledger'&&view.mode!=='ledger') || view.pricing_date!==day || view.accounts.length!==detail.accounts.length || detail.accounts.some(a=>!view.accounts.some(source=>
          source.id===a.id&&source.alias===a.alias&&source.region===a.region&&(view.mode==='ledger'?source.sha256===detail.ledger.balances[a.id]?.sha256:
            source.date===(a.snapshot?.as_of??null)&&source.revision===(a.snapshot?.revision??null)))))&&
          <p className="pf-alert">当前展示已保存的历史结果。日期、账户或持仓已有差异，点击“计价并保存”按业务日期更新。</p>}
        <Dashboard key={pid+view.version} {...{view,api,pid,run}} refresh={()=>reprice(view.mode,view.pricing_date)}/>
        </>:<section className="pf-panel"><h2>尚无计价版本</h2><p>确认持仓或启用交易流水后，选择业务日期，点击“计价并保存”。</p><button onClick={()=>setEditing(true)}>管理账户</button></section>}
      </>}
    </>}
    </fieldset>
  </div>
}
