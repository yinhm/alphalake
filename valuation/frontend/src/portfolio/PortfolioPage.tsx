import { useNavigate, useLocation } from 'react-router-dom'
import Simulator from './Simulator'
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, LockKeyhole, Lock, Plus, RefreshCw, Settings2, ShieldCheck } from 'lucide-react'
import type { Catalog, Detail, View } from './types'
import Accounts from './Accounts'
import Dashboard from './Dashboard'
import Journal from './Journal'
import Performance from './Performance'
import './portfolio.css'

const routes={
  overview:'组合总览',holdings:'持仓总览',performance:'收益分析',risk:'风险与试算',income:'股息与事件',
  fundamentals:'基本面与估值',review:'研究复核',simulator:'组合模拟',decisions:'目标与调仓',transactions:'交易流水',accounts:'账户管理'
}
type Page=keyof typeof routes
function route():Page{
  const key=location.pathname.split('/')[2]
  return Object.hasOwn(routes,key)?key as Page:'overview'
}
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
  const navigate=useNavigate()
  const {pathname}=useLocation()
  const loadedPath=useRef(pathname)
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
  const [page,setPage]=useState<Page>(route)
  const [editing,setEditing]=useState(false)
  const [creating,setCreating]=useState(false)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [message,setMessage]=useState('')
  const [editKey,setEditKey]=useState(0)
  function lock() {
    dirty.current=false
    generation.current++
    setCatalog(undefined);setDetail(undefined);setView(undefined);setPid('');setDay('')
    setSelectedBook(undefined);setPage('overview');setEditing(false);setCreating(false);setMessage('');setError('')
  }
  const restore = useEffectEvent(async()=>{
    if(!canUnlock) return
    const current=generation.current
    try {await open('','',false,route())}
    catch(e) {
      if(current===generation.current) setError(e instanceof Error?e.message:'无法恢复登录')
    } finally {
      if(current===generation.current) setChecking(false)
    }
  })
  const back=useEffectEvent(()=>{
    // BrowserRouter may still be committing our own navigation when a fast read finishes.
    if(!catalog||busy||pathname!==window.location.pathname||pathname===loadedPath.current)return
    if(!discard()){navigate(loadedPath.current,{replace:true});return}
    const previous=loadedPath.current
    run(async()=>{
      try {await open(pid,day,false,route())}
      catch (error) {
        if(loadedPath.current===previous) navigate(previous,{replace:true})
        throw error
      }
    })
  })
  useEffect(()=>{back()},[pathname,busy])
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
    const value=await r.json().catch(()=>null)
    if(current!==generation.current) throw Error('已锁定')
    if(!r.ok) {
      if(r.status===401||r.status===403) {
        lock();setChecking(false)
        if(r.status===403 && checking) setError(value?.detail??'访问被拒绝')
      }
      if(r.status>=500&&!value?.detail) throw Error('组合服务暂不可用，请稍后刷新')
      if(Array.isArray(value?.detail)){
        const loc=value.detail[0]?.loc??[]
        const parts=loc.map((k:string|number,i:number)=>{
          if(typeof k==='number')return loc[i-1]==='accounts'?'第 '+(k+1)+' 个提交账户':'第 '+(k+1)+' 行'
          return ({symbol:'证券代码（沪深 6 位或港股 5 位）',shares:'数量（正整数）',price:'成交单价',unit_amount:'券商摊薄单价',
            amount:'金额',tax:'税额',fee:'费用',cash:'现金',alias:'账户名称',source:'来源',day:'业务日期',positions:'持仓（最多 600 行）'} as Record<string,string>)[k]
        }).filter(Boolean)
        throw Error((parts.join(' · ')||'输入内容')+'有误，请修正后重试')
      }
      throw Error(typeof value?.detail==='string'?value.detail:'请求未完成，请检查输入后重试')
    }
    if(!value) throw Error('未收到有效数据，请刷新')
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
  function path(key:Page){return key==='overview'?'/portfolio':'/portfolio/'+key}
  function visit(key:Page,ticker=''){
    if(discard())run(()=>open(pid,day,false,key,ticker))
  }
  async function open(id=pid,date=day,showEditor=false,section:Page='overview',ticker=section==='holdings'?location.pathname.split('/')[3]??'':''){
    const cat=await api<Catalog>('')
    const next=id||cat.portfolios[0]?.id||''
    const when=date||cat.today
    if(showEditor)section='accounts'
    const edit=section==='accounts'
    const ledger=edit||['transactions','performance','income','holdings'].includes(section)
    const data=next&&ledger?await api<Detail>('/'+next+'?day='+when):undefined
    dirty.current=false
    const url=path(section)+(ticker?'/'+ticker:'')
    loadedPath.current=url
    if(url!==location.pathname)navigate(url)
    setView(undefined)
    setCatalog(cat);setPid(next);setDay(when);setDetail(data)
    if(next!==pid)setSelectedBook(undefined)
    setPage(section);setCreating(!next);setEditing(edit);setEditKey(k=>k+1)
    if(next&&!edit&&section!=='transactions'&&section!=='simulator'){
      setView(await api<View>('/'+next+'/view?day='+when))
    }
  }
  function changeDay(when:string){
    if(when&&discard())run(()=>open(pid,when,editing,page))
  }
  function stepDay(offset:number){
    const d=new Date(day+'T00:00:00Z')
    d.setUTCDate(d.getUTCDate()+offset)
    changeDay(d.toISOString().slice(0,10))
  }
  return <div className="pf" data-knowledge-ignore>
    {catalog&&<header className="pf-row pf-heading">
      <div className="pf-inline">
        <h1>投资组合</h1>
        {pid&&<>
          <select aria-label="组合" disabled={busy} value={pid} onChange={e=>{if(discard())run(()=>open(e.target.value,day,false,page))}}>
            {catalog.portfolios.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <button className="pf-quiet" aria-expanded={creating} disabled={busy} onClick={()=>setCreating(!creating)}><Plus size={15}/>新组合</button>
        </>}
      </div>
      <div className="pf-inline">
        {pid&&<button disabled={busy} onClick={()=>{if(discard())run(()=>open(pid,day,!editing))}}>
          <Settings2 size={15}/>{editing?'返回总览':'账户与持仓'}
        </button>}
        <button className="pf-quiet" disabled={busy} onClick={()=>{if(discard())run(logout)}}><Lock size={14}/>锁定</button>
      </div>
    </header>}
    {catalog&&error&&<div role="alert" className="pf-alert" ref={el=>{el?.scrollIntoView({block:"nearest"})}}>{error}</div>}
    {(checking||busy||message)&&<p role="status" className={busy||checking?'pf-progress':'pf-note'}>{checking||busy?'正在核对，请稍候…':message}</p>}
    <fieldset disabled={busy}>
    {checking?null:!catalog?<Welcome error={error} unlock={secret=>run(async()=>{await api('/session',{},secret);await open(pid,day,false,route())})}/>:<>
      {creating&&<div className={pid?'pf-panel':'pf-welcome'}>
        <section className={pid?'':'pf-access'}>
          {!pid&&<><h2>创建第一个组合</h2><p>先为组合命名，再添加账户。你可以把多个账户放在一起，统一核对持仓和现金。</p></>}
          <form className={pid?'pf-inline':''} onSubmit={e=>{e.preventDefault();const name=String(new FormData(e.currentTarget).get('name'))
            if(discard())run(async()=>{const p=await api<{id:string}>('',{name});await open(p.id,day,true)})}}>
            <label>组合名称<input name="name" maxLength={40} required placeholder="例如 长期投资"/></label>
            <button className="pf-primary"><Plus size={15}/>创建组合</button>
            {pid&&<button type="button" onClick={()=>setCreating(false)}>取消</button>}
          </form>
        </section>
        {!pid&&<Example/>}
      </div>}
      <div className={pid?"pf-work":""}>
      {pid&&<nav className="pf-nav pf-business" aria-label="组合业务">
        {Object.entries(routes).map(([key,title])=>
          <button key={key} aria-pressed={page===key} onClick={()=>visit(key as Page)}>{title}</button>)}
      </nav>}
      <div style={{minWidth:0}}>
      {pid&&<div className="pf-toolbar">
        <div className="pf-date">
          <button aria-label="前一天" onClick={()=>stepDay(-1)} disabled={day==='0001-01-01'}><ChevronLeft size={15}/></button>
          <input aria-label="业务日期" type="date" min="0001-01-01" max={catalog.today} value={day} onChange={e=>{if(e.target.validity.valid)changeDay(e.target.value)}}/>
          <button aria-label="后一天" onClick={()=>stepDay(1)} disabled={day>=catalog.today}><ChevronRight size={15}/></button>
        </div>
        <button className="pf-quiet" disabled={day===catalog.today} onClick={()=>{if(discard())run(()=>open(pid,'',editing,page))}}>今天</button>
        <small>{editing?'持仓日期':page==='transactions'?'截至所选日的流水':page==='performance'?'收益区间终点':day===catalog.today?'当前持仓 · 人民币':'历史持仓 · 人民币'}</small>
        {!editing&&page==='overview'&&<button className="pf-quiet pf-refresh" aria-label="刷新持仓" onClick={()=>run(()=>open())}><RefreshCw size={14}/>刷新</button>}
      </div>}
      {page==='simulator'&&<Simulator key={editKey} {...{day,api,run}}/>}
      {detail&&page==='transactions'&&<Journal key={editKey} selected={selectedBook} {...{pid,day,detail,api,run,discard}}
        changed={v=>{dirty.current=v}} refresh={async (msg,id)=>{
          dirty.current=false
          await open(pid,day,false,'transactions')
          setSelectedBook(id);setMessage(msg)
        }} overview={()=>open()}/>}

      {detail&&editing&&<Accounts key={editKey} {...{pid,day,detail,api,run,discard}} changed={()=>{dirty.current=true}} refresh={async(msg,done)=>{
        if(done){dirty.current=false;setMessage(msg)}
        await open(pid,day,!done);setMessage(msg)
      }}/>}
      {pid&&!editing&&page!=='transactions'&&page!=='simulator'&&<>
        {view||detail?<>{view&&!['performance','holdings'].includes(page)&&<Dashboard key={editKey} {...{view,api,pid,run,page,visit}} refresh={()=>open(pid,day,false,page)}/>}
          {detail&&<Performance key={editKey} {...{pid,day,detail,api,run,view,page}} ticker={pathname.split('/')[3]}/>}</>:
          !busy&&!checking&&<section className="pf-panel">
            <p>可切换日期、刷新持仓，或进入账户管理核对记录。</p>
            <button onClick={()=>run(()=>open(pid,day,true))}>管理账户</button>
          </section>}
      </>}
      </div></div>
    </>}
    </fieldset>
  </div>
}
