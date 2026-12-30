import { useState, useId, type InputHTMLAttributes } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { unit, validSymbol, channels, regions, route, symbol, type Api, type Balance, type Region, type Detail, type Member, type Position, type Preview, type Run } from './types'

function blank(a:Member):Balance{
  const s=a.snapshot
  return {id:a.id,positions:s?.positions.map(({symbol,shares,channel,cost})=>({symbol,shares,channel,cost}))??[],
    cash:s?.cash??{},positions_complete:!!s?.positions_complete,cash_complete:!!s?.cash_complete}
}
function change(value:unknown,key:string){
  return Array.isArray(value)?value[0]+' '+unit(key)+(value[2]?' · '+(channels[value[2]]??value[2]):'')+(value[1]?' · 每'+unit(key)+' '+value[1].unit_amount+' '+value[1].currency+' · 合计 '+value[1].amount:''): String(value??'无')
}

function Field({label,error,submitted,...input}:InputHTMLAttributes<HTMLInputElement>&{label:string;error?:string;submitted:boolean}){
  const id=useId()
  const invalid=!!error&&submitted
  return <label>{label}
    <input {...input} aria-label={input['aria-label']??label} aria-invalid={invalid} aria-describedby={invalid?id:undefined}
      data-error={error||undefined}/>
    {invalid&&<span className="pf-field-error" id={id}>{error}</span>}
  </label>
}

function Editor({value,region,set,submitted}:{value:Balance;submitted:boolean;region:Region|null;set:(b:Balance)=>void}){
  const {positions}=value
  const seen=new Map<string,number>()
  function update(i:number,patch:Partial<Position>) {
    set({...value,positions:positions.map((p,k)=>i===k?{...p,...patch}:p)})
  }
  return <>
    {positions.map((p,i)=>{
      const code=symbol(p.symbol)
      const qty='总'+unit(code)+'数'
      const first=seen.get(code)
      if(first===undefined)seen.set(code,i)
      const issue=!code?'请输入证券代码':!validSymbol(code)?'沪深股票或基金用 6 位代码，港股用 0 开头的 5 位代码':
        first!==undefined?'与第 '+(first+1)+' 行重复，请合并数量':undefined
      return <div key={i} className="pf-position">
      <div className="pf-position-title"><b>持仓 {i+1}</b>
        {validSymbol(code)&&<span>{code.startsWith('HK.')?'港股':(code.startsWith('sh')?'沪市':'深市')+(unit(code)==='份'?'场内基金':'股票')} · {code} · {code.startsWith('HK.')?'HKD':'CNY'}</span>}
      </div>
      <div className="pf-inline">
        <Field label="证券代码" submitted={submitted} error={issue} required aria-label={'证券代码 '+(i+1)}
          placeholder="如 161130" value={p.symbol} autoComplete="off" autoFocus={!p.symbol}
          onBlur={()=>update(i,{symbol:code})} onChange={e=>update(i,{symbol:e.target.value})}/>
        <Field label={qty} submitted={submitted} error={/^[1-9]\d{0,11}$/.test(p.shares)?undefined:'请填 1 至 12 位正整数，不填手数'}
          required aria-label={qty+' '+(i+1)} inputMode="numeric" placeholder={'按'+unit(code)+'填写'} value={p.shares} onChange={e=>update(i,{shares:e.target.value})}/>
        <div className="pf-route"><small>持有渠道</small><b>{route(region,p.symbol)}</b></div>
        <button type="button" onClick={()=>update(i,{cost:p.cost?null:{currency:symbol(p.symbol).startsWith('HK')?'HKD':'CNY',unit_amount:'',source:'手工录入',basis:'remaining',fees:true}})}>{p.cost?'移除成本':'记录成本'}</button>
        <button type="button" aria-label={'移除持仓 '+(i+1)} onClick={()=>set({...value,positions:positions.filter((_,k)=>k!==i)})}><Trash2 size={16}/></button>
      </div>
      {p.cost&&<div className="pf-inline">
        <Field label={'单位成本（每'+unit(code)+'）'} submitted={submitted}
          error={/^(0|[1-9]\d{0,13})(\.\d{1,15})?$/.test(p.cost.unit_amount)?undefined:'填非负单价，最多 15 位小数。未知请移除成本'} required inputMode="decimal" placeholder="如 78.125" value={p.cost.unit_amount} onChange={e=>update(i,{cost:{...p.cost!,unit_amount:e.target.value}})}/>
        <label>币种<select value={p.cost.currency} onChange={e=>update(i,{cost:{...p.cost!,currency:e.target.value}})}><option>CNY</option><option>HKD</option></select></label>
        <label>口径<select value={p.cost.basis} onChange={e=>update(i,{cost:{...p.cost!,basis:e.target.value==='remaining'?'remaining':'diluted'}})}>
          <option value="remaining">剩余仓位</option><option value="diluted">券商摊薄</option></select></label>
        <Field label="成本来源" submitted={submitted} error={p.cost.source.trim()?undefined:"请填写成本来源"} required maxLength={40} value={p.cost.source} onChange={e=>update(i,{cost:{...p.cost!,source:e.target.value}})}/>
        <label className="pf-check"><input type="checkbox" checked={p.cost.fees} onChange={e=>update(i,{cost:{...p.cost!,fees:e.target.checked}})}/>包含费用</label>
      </div>}
    </div>})}
    <div className="pf-inline">
      <button type="button" onClick={()=>set({...value,positions:[...positions,{symbol:'',shares:'',channel:null,cost:null}]})}><Plus size={14}/>添加持仓</button>
      <label className="pf-check"><input type="checkbox" checked={value.positions_complete} onChange={e=>set({...value,positions_complete:e.target.checked})}/>已核对全部持仓{!positions.length?'（空仓）':''}</label>
    </div>
    <div className="pf-inline">
      {['CNY','HKD'].map(ccy=><Field key={ccy} label={ccy+' 现金'} submitted={submitted}
        error={value.cash[ccy]&&!/^(0|[1-9]\d{0,13})(\.\d{1,2})?$/.test(value.cash[ccy])?'填非负金额，最多 2 位小数':
          ccy==='CNY'&&value.cash_complete&&!Object.keys(value.cash).length?'已勾选核对现金，请至少填一种币种。零余额填 0':undefined}
        inputMode="decimal" placeholder="未填报" value={value.cash[ccy]??''}
        onChange={e=>{const cash={...value.cash};if(e.target.value)cash[ccy]=e.target.value;else delete cash[ccy];set({...value,cash})}}/>)}
      <label className="pf-check"><input type="checkbox" checked={value.cash_complete} onChange={e=>set({...value,cash_complete:e.target.checked})}/>已核对所有币种</label>
    </div>
  </>
}

type Props={pid:string;day:string;detail:Detail;api:Api;run:Run;discard:()=>boolean;changed:()=>void;refresh:(message:string,done?:boolean)=>Promise<void>}
export default function Accounts({pid,day,detail,api,run,discard,changed,refresh}:Props){
  const [submitted,setSubmitted]=useState(false)
  const [selected,setSelected]=useState<string[]>(detail.accounts.map(a=>a.id))
  const [draft,setDraft]=useState(detail.accounts.map(blank))
  const [reason,setReason]=useState('')
  const [needsReason,setNeedsReason]=useState(false)
  const [preview,setPreview]=useState<Preview>()
  const [remove,setRemove]=useState(false)
  const [editing,setEditing]=useState<Member>()
  const [region,setRegion]=useState<Region|''>('')
  const accounts=draft.filter(b=>selected.includes(b.id)).map(a=>({...a,positions:a.positions.map(p=>({
    symbol:symbol(p.symbol),shares:p.shares,cost:p.cost&&{unit_amount:p.cost.unit_amount,currency:p.cost.currency,
      fees:p.cost.fees,basis:p.cost.basis,source:p.cost.source}
  }))}))
  const request={day,accounts,reason}
  const removal=preview?.summary.some(s=>s.changes.some(c=>c.after===null))
  function saveAccount(path:string,data:object,msg:string){
    if(discard())run(async()=>{await api('/'+pid+'/accounts'+path,data);await refresh(msg)})
  }
  return <div className="pf-editor">
    <section className="pf-panel">
      <div><h2>{editing?'修改账户':'账户与持仓'}</h2>
      <p>{editing?'修改名称和开户地区。已登记流水的渠道和税费保留原记录。':'账户仅属于当前组合。请使用别名，勿填写真实账号。'}</p></div>
      <form key={editing?.id??'new'} className="pf-inline pf-add" onSubmit={e=>{
        e.preventDefault()
        const alias=String(new FormData(e.currentTarget).get('alias')).trim()
        if(editing)saveAccount('/'+editing.id,{alias,region,previous_alias:editing.alias,previous_region:editing.region},'账户信息已更新')
        else saveAccount('',{day,alias,region},'账户已创建')
      }}>
        <label>账户名称<input name="alias" required maxLength={40} pattern=".*\S.*" placeholder="例如 长期账户" defaultValue={editing?.alias}/></label>
        <label>开户地区<select aria-label="开户地区" value={region} required onChange={e=>setRegion(e.target.value as Region)}>
          <option value="" disabled>请选择</option>
          {Object.entries(regions).map(([k,v])=><option key={k} value={k}>{v}</option>)}
        </select></label>
        <button className="pf-primary" disabled={!!preview}>{!editing&&<Plus size={14}/>}{editing?'保存账户':'新增账户'}</button>
        {editing&&<button type="button" onClick={()=>{setEditing(undefined);setRegion('')}}>取消</button>}
      </form>
    </section>
    {!!detail.accounts.length&&<form noValidate onSubmit={e=>{
      e.preventDefault()
      const form=e.currentTarget
      setNeedsReason(false)
      setSubmitted(true)
      const field=form.querySelector<HTMLInputElement>('.pf-accounts input[data-error]')
      if(field){field.focus();field.scrollIntoView({block:'center'});return}
      run(async()=>{
        setRemove(false)
        const result=await api<Preview>('/'+pid+'/snapshots',request)
        if(result.summary.some(s=>s.correcting)&&!reason.trim()){
          setNeedsReason(true)
          requestAnimationFrame(()=>form.querySelector<HTMLInputElement>('input[name=reason]')?.focus())
          return
        }
        setPreview(result)
      })}}>
      <p>只勾选本次提交的账户。沪深股票和场内基金填 6 位代码，港股填 5 位。现金未知留空，零余额填 0。</p>
      <fieldset disabled={!!preview} onChange={()=>{changed();setNeedsReason(false)}}>
      <div className="pf-accounts">
      {detail.accounts.map((a,i)=><section className="pf-panel" key={a.id}>
        <div className="pf-row"><label className="pf-check"><input type="checkbox" checked={selected.includes(a.id)}
          onChange={e=>setSelected(e.target.checked?[...selected,a.id]:selected.filter(x=>x!==a.id))}/><b>{a.alias}</b></label>
          <small>{a.region?regions[a.region]+'账户':'开户地区待确认'} · {a.start_date} 起 · {a.snapshot?a.snapshot.as_of+' 已确认':'还未确认'}</small>
          <button type="button" onClick={()=>{setEditing(a);setRegion(a.region??'');window.scrollTo(0,0)}}>修改账户</button>
          {a.start_date<day&&!a.end_date&&<button type="button" className="pf-quiet" onClick={()=>{
            if(window.confirm('从 '+day+' 起停用该账户？此账户将不再计入组合，历史持仓和流水保留。'))saveAccount('/'+a.id+'/close',{day},'账户已停用')
          }}>停用账户</button>}</div>
        {!a.region&&<p className="pf-alert">请先修改账户并选择开户地区，系统将按证券市场匹配持有渠道。</p>}
        {detail.ledger.balances[a.id]&&<p className="pf-note">已启用流水。这里填写独立对账余额，买卖请到交易流水登记。</p>}
        {selected.includes(a.id)&&<Editor submitted={submitted} value={draft[i]} region={a.region} set={b=>{changed();setDraft(draft.map((d,j)=>j===i?b:d))}}/>}
      </section>)}
      </div>
      <div className="pf-inline pf-submit">
        <Field label="说明（同日更正必填）" name="reason" submitted={submitted} value={reason} maxLength={200} placeholder="例如 修正持仓数量"
          error={needsReason&&!reason.trim()?'这一天已确认过余额，请填写更正原因后重新预览':undefined} onChange={e=>setReason(e.target.value)}/>
        {!selected.length&&<small>请先勾选一个账户</small>}<button className="pf-primary" disabled={!selected.length}>预览变更</button>
      </div>
      </fieldset>
      {preview&&<section className="pf-panel">
        <h2>确认前核对 · {day}</h2>
        {preview.summary.map((s,i)=><div className="pf-preview" key={i}>
          <b>{s.alias} · {s.previous?'上次 '+s.previous:'新记录'} {s.correcting?' · 同日修订':''}</b>
          <p>{accounts[i].positions.map(p=>(preview.names[p.symbol]||p.symbol)+' '+p.shares+' '+unit(p.symbol)).join('、')||'无证券行'} {Object.entries(accounts[i].cash).map(([k,v])=>v+' '+k).join('、')||'未填写现金'}</p>
          {s.changes.map(c=><p key={c.key}>{c.key} {change(c.before,c.key)} → {change(c.after,c.key)}</p>)}
          {!s.changes.length&&<p>持仓明细无变化</p>}
          {(!accounts[i].positions_complete||!accounts[i].cash_complete)&&<p className="pf-alert">范围未核全，组合总额将留空。</p>}
          {s.warnings.map(w=><p key={w} className="pf-alert">{w}</p>)}
        </div>)}
        {removal&&<label className="pf-check"><input type="checkbox" checked={remove} onChange={e=>setRemove(e.target.checked)}/>确认移除本次未列出的证券或余额</label>}
        <div className="pf-inline"><button type="button" onClick={()=>setPreview(undefined)}>返回修改</button>
        <button type="button" className="pf-primary" disabled={removal&&!remove} onClick={()=>run(async()=>{
          await api('/'+pid+'/snapshots',{...request,digest:preview.digest,remove})
          await refresh('账户余额已确认。已启用流水的账户按账簿展示，确认余额用于对账。',true)
        })}>确认保存 {selected.length} 个账户</button></div>
      </section>}
    </form>}
  </div>
}
