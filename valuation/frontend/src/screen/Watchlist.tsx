import { Fragment, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import './watch.css';

type Item = { ticker:string; groups:number[]; added_at:string; note:string };
type List = { items:Item[]; groups:{id:number;name:string}[] };
type Info = { name?:string; stock?:boolean; industry?:string; price?:number|string; currency?:string;
  compared_on?:string; change?:number; date?:string; period?:string; report?:string; grade?:string; cap?:number; value?:number;
  pe?:number; pb?:number; margin?:string; revenue?:string; profit?:string; difference?:number };
type Facts = { rows:Record<string,Info>; warnings:string[] };
const root = '/api/watchlist';
class Locked extends Error {}
async function request<T>(path='', body?:unknown, secret?:string):Promise<T> {
  const headers = new Headers({'Content-Type':'application/json'});
  if (secret) headers.set('Authorization','Bearer '+secret);
  const response = await fetch(root+path, {headers, method:body===undefined?'GET':'POST', body:JSON.stringify(body),
    cache:'no-store', credentials:'same-origin', redirect:'error'});
  const data = await response.json().catch(()=>null);
  if (response.status===401) throw new Locked('请验证访问密钥');
  if (!response.ok || !data) throw Error(typeof data?.detail==='string'?data.detail:'请检查证券代码或输入内容');
  return data;
}

export function WatchButton({ticker}:{ticker:string}) {
  const [state,set] = useState('');
  if (state==='login') return <Link className="watch-add" to={'/screen?watch&add='+ticker}>解锁自选</Link>;
  return <button className="watch-add" disabled={!!state} onClick={async()=>{
    try {set('加入中…');await request('/add',{tickers:[ticker]});set('已加入自选')}
    catch(e){set(e instanceof Locked?'login':'');if(!(e instanceof Locked)) window.alert(String(e))}
  }}>{state||'＋ 自选'}</button>;
}

const columns = {price:'收盘价',change:'日涨幅',cap:'市值（亿）',pe:'PE',pb:'PB',revenue:'营收同比',profit:'归母同比',
  margin:'毛利率',value:'条件价值',difference:'价差'} as const;
type Metric = keyof typeof columns;
const keys = Object.keys(columns) as Metric[];
const percent = new Set(['change','revenue','profit','margin']);
function fmt(row:Info,key:Metric) {
  const n=row[key];
  if(n==null)return '—';
  if(percent.has(key))return (Number(n)*100).toFixed(2)+'%';
  if(key==='difference')return Number(n).toFixed(2)+'%';
  return Number(n).toFixed(key==='price' && Number(n)<10?3:2);
}

export function Watchlist(){
  const [list,setList]=useState<List>();
  const [facts,setFacts]=useState<Facts>({rows:{},warnings:[]});
  const [locked,setLocked]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [group,setGroup]=useState(0);
  const [search,setSearch]=useState('');
  const [codes,setCodes]=useState(()=>new URLSearchParams(location.search).get('add')??'');
  const [expanded,setExpanded]=useState('');
  const [page,setPage]=useState(0);
  const [sort,setSort]=useState<Metric>();
  const [desc,setDesc]=useState(true);
  const [positive,setPositive]=useState(false);
  const [hidden,setHidden]=useState<Metric[]>([]);
  const [loading,setLoading]=useState(false);
  function failure(e:unknown){
    if(e instanceof Locked){setList(undefined);setFacts({rows:{},warnings:[]});setLocked(true)}
    setError(e instanceof Error?e.message:'自选暂不可用');
  }
  async function update(path?:string,body?:unknown,secret?:string){
    setBusy(true);setError('');
    try{
      if(path)await request(path,body,secret);
      if(path==='/logout'){location.replace('/screen?watch');return}
      const data=await request<List>();
      setLocked(false);setList(data);
      if(path==='/add')setCodes('');
      if(path==='/groups/'+group+'/delete')setGroup(0);
      if(path==='/add'||path==='/groups/'+group+'/delete')setPage(0);
    }catch(e){failure(e)}finally{setBusy(false)}
  }
  useEffect(()=>{
    const hide=()=>{setLocked(true);setList(undefined);setFacts({rows:{},warnings:[]})};
    const restore=(e:PageTransitionEvent)=>{if(e.persisted)void update()};
    window.addEventListener('pagehide',hide);window.addEventListener('pageshow',restore);
    void update();
    return ()=>{window.removeEventListener('pagehide',hide);window.removeEventListener('pageshow',restore)};
  },[]);
  const symbols = list?.items.map(i=>i.ticker).join(',')??'';
  useEffect(()=>{
    let stale=false;
    if(!symbols){setLoading(false);return}
    setLoading(true);
    const load=async()=>{
      const tickers=symbols.split(',');
      const result:Facts={rows:{},warnings:[]};
      for(let i=0;i<tickers.length;i+=2000){
        const part=await request<Facts>('/facts',{tickers:tickers.slice(i,i+2000)});
        if(stale)return;
        Object.assign(result.rows,part.rows);result.warnings.push(...part.warnings);
      }
      setFacts(result);
    };
    void load().catch(e=>{if(!stale)failure(e)}).finally(()=>{if(!stale)setLoading(false)});
    return ()=>{stale=true};
  },[symbols]);
  const message=error&&<p role="alert">{error}</p>;
  if(!list)return <section className="watch"><h1>我的自选</h1>
    {locked?<form onSubmit={e=>{e.preventDefault();const input=e.currentTarget.elements.namedItem('key') as HTMLInputElement;
      void update('/session',{},input.value.trim());input.value=''}}>
      <input type="password" name="key" placeholder="访问密钥" aria-label="访问密钥" autoComplete="current-password" required/>
      <button disabled={busy}>解锁自选</button></form>:busy?'正在读取自选…':<button onClick={()=>update()}>重试</button>}{message}</section>;
  const active=list.groups.find(g=>g.id===group);
  const info=(item:Item)=>facts.rows[item.ticker]??{};
  const query=search.trim().toLowerCase();
  const rows=list.items.filter(i=>{
    const f=info(i);
    return (!group||i.groups.includes(group))&&(!positive||Number(f.profit)>0)
      &&[i.ticker,i.note,f.name,f.industry].join(' ').toLowerCase().includes(query);
  });
  if(sort)rows.sort((a,b)=>{
    const x=info(a)[sort],y=info(b)[sort];
    return x==null?Number(y!=null):y==null?-1:(Number(x)-Number(y))*(desc?-1:1);
  });
  const visible=keys.filter(k=>!hidden.includes(k));
  const last=Math.max(0,Math.ceil(rows.length/50)-1),current=Math.min(page,last);
  function editGroup(rename=false){
    const name=prompt('分组名称',rename?active?.name:'')?.trim();
    if(name)void update(rename?'/groups/'+group+'/rename':'/groups',{name});
  }
  return <section className="watch">
    <div className="watch-bar"><h1>我的自选 <small>{rows.length} / {list.items.length}</small></h1>
      <input type="search" aria-label="搜索自选" placeholder="代码、名称、行业或备注" value={search} onChange={e=>{setSearch(e.target.value);setPage(0)}}/>
      <select aria-label="自选分组" value={group} onChange={e=>{setGroup(Number(e.target.value));setPage(0)}}>
        <option value="0">全部自选</option>{list.groups.map(g=><option value={g.id} key={g.id}>{g.name}</option>)}</select>
      <button onClick={()=>editGroup()}>新建分组</button>
      {active&&<><button onClick={()=>editGroup(true)}>改名</button><button onClick={()=>{if(confirm('删除该分组？证券仍保留在全部自选。'))void update('/groups/'+group+'/delete',{})}}>删除组</button></>}
      <button onClick={()=>update('/logout',{})}>锁定</button></div>
    <div className="watch-bar"><form onSubmit={e=>{e.preventDefault();const tickers=codes.trim().toUpperCase().split(/[，,;；\s]+/).filter(Boolean);
      if(!tickers.length||tickers.some(t=>!/^([0-9]{6}\.(SH|SZ)|[0-9]{5}\.HK)$/.test(t)))return setError('请输入完整代码，如 300866.SZ、00700.HK');
      void update('/add',{tickers,group:group||null})}}>
      <input aria-label="证券代码" placeholder="300866.SZ, 00700.HK" value={codes} onChange={e=>setCodes(e.target.value)} required/>
      <button className="watch-primary" disabled={busy}>{active?'加入本组':'加入自选'}</button></form>
      <label><input type="checkbox" checked={positive} onChange={e=>{setPositive(e.target.checked);setPage(0)}}/> 单季归母同比为正</label>
      <details><summary>显示列</summary><div>{keys.map(k=><label key={k}><input type="checkbox" checked={!hidden.includes(k)} onChange={e=>setHidden(e.target.checked?hidden.filter(x=>x!==k):[...hidden,k])}/> {columns[k]}</label>)}</div></details>
      <small>{loading?'正在读取行情…':'收盘价按原币 · 同比按单季 · 毛利率及 PE 按 TTM'}</small></div>
    {message}{[...new Set(facts.warnings)].map(x=><p key={x}>{x}</p>)}
    <table><thead><tr><th>证券</th>{visible.map(k=><th key={k} className={'w-'+k}>
      <button onClick={()=>{setSort(k);setDesc(sort!==k||!desc);setPage(0)}}>{columns[k]}{sort===k?(desc?' ↓':' ↑'):''}</button></th>)}
      <th className="w-note">备注</th><th>操作</th></tr></thead>
      <tbody>{rows.slice(current*50,current*50+50).map(i=>{
        const r=info(i),t=i.ticker,open=expanded===t;
        return <Fragment key={t}><tr><td><button aria-label={'展开 '+t} aria-expanded={open} onClick={()=>setExpanded(open?'':t)}>{open?'−':'+'}</button>
          {r.stock?<Link to={'/stock/'+t}>{r.name}</Link>:r.name} <small>{t}</small></td>
          {visible.map(k=><td key={k} className={'w-'+k} title={k==='price'?r.date:k==='value'?r.grade:undefined}>{fmt(r,k)}</td>)}
          <td className="w-note" title={i.note}>{i.note||'—'}</td>
          <td><button disabled={busy} onClick={()=>{if(group||confirm('从全部自选和分组移除 '+t+'？'))void update('/remove',{tickers:[t],group:group||null})}}>{group?'移出组':'移除'}</button></td></tr>
          {open&&<tr><td colSpan={visible.length+3}><div className="watch-detail">
            <strong>{r.name} {t}</strong><span>{r.industry} · {r.currency} {r.date||'暂无报价'} · 报告期 {r.period||'—'} · 加入 {i.added_at.slice(0,10)}</span>
            {keys.map(k=><span key={k}>{columns[k]} {fmt(r,k)}</span>)}
            {r.grade&&<span>研究等级 {r.grade} · 估值基准日 {r.compared_on}</span>}
            {r.report&&<Link to={'/research/'+r.report}>研究报告</Link>}
            <form onSubmit={e=>{e.preventDefault();void update('/note',{ticker:t,note:new FormData(e.currentTarget).get('note')})}}>
              <input aria-label="备注" name="note" defaultValue={i.note} maxLength={300}/><button disabled={busy}>保存备注</button></form>
            {list.groups.map(g=><label key={g.id}><input type="checkbox" disabled={busy} checked={i.groups.includes(g.id)} onChange={e=>update(e.target.checked?'/add':'/remove',{tickers:[t],group:g.id})}/> {g.name}</label>)}
          </div></td></tr>}
        </Fragment>
      })}</tbody></table>
    {!rows.length&&<p>{list.items.length?'没有匹配的证券':'输入证券代码添加自选，多只用逗号或空格分隔。'}</p>}
    <div className="watch-bar"><button disabled={!current} onClick={()=>setPage(current-1)}>上一页</button>{current+1} / {last+1}<button disabled={current===last} onClick={()=>setPage(current+1)}>下一页</button></div>
  </section>;
}
