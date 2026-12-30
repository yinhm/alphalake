import { useState, useId, type InputHTMLAttributes } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { unit, validSymbol, regions, route, symbol, type Api, type Balance, type Region, type Detail, type Member, type Position, type Run } from './types'

function blank(a:Member):Balance{
  const s=a.snapshot
  return {id:a.id,positions:s?.positions.map(({symbol,shares,channel,cost})=>({symbol,shares,channel,cost}))??[],
    cash:s?.cash??{}}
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
        <button type="button" onClick={()=>update(i,{cost:p.cost?null:{currency:symbol(p.symbol).startsWith('HK')?'HKD':'CNY',unit_amount:''}})}>{p.cost?'移除成本':'记录成本'}</button>
        <button type="button" aria-label={'移除持仓 '+(i+1)} onClick={()=>set({...value,positions:positions.filter((_,k)=>k!==i)})}><Trash2 size={16}/></button>
      </div>
      {p.cost&&<div className="pf-inline">
        <Field label={'券商摊薄单价（每'+unit(code)+'）'} submitted={submitted}
          error={/^-?(0|[1-9]\d{0,13})(\.\d{1,15})?$/.test(p.cost.unit_amount)?undefined:'填写券商单价，可为负数，最多 15 位小数。未知请移除成本'} required inputMode="decimal" placeholder="如 78.125" value={p.cost.unit_amount} onChange={e=>update(i,{cost:{...p.cost!,unit_amount:e.target.value}})}/>
        <label>币种<select value={p.cost.currency} onChange={e=>update(i,{cost:{...p.cost!,currency:e.target.value}})}><option>CNY</option><option>HKD</option></select></label>
      </div>}
    </div>})}
    <div className="pf-inline">
      <button type="button" onClick={()=>set({...value,positions:[...positions,{symbol:'',shares:'',channel:null,cost:null}]})}><Plus size={14}/>添加持仓</button>
    </div>
    <div className="pf-inline">
      {['CNY','HKD'].map(ccy=><Field key={ccy} label={ccy+' 现金'} submitted={submitted}
        error={value.cash[ccy]&&!/^(0|[1-9]\d{0,13})(\.\d{1,2})?$/.test(value.cash[ccy])?'填非负金额，最多 2 位小数':undefined}
        inputMode="decimal" placeholder="未填报" value={value.cash[ccy]??''}
        onChange={e=>{const cash={...value.cash};if(e.target.value)cash[ccy]=e.target.value;else delete cash[ccy];set({...value,cash})}}/>)}
    </div>
  </>
}

type Props={pid:string;day:string;detail:Detail;api:Api;run:Run;discard:()=>boolean;changed:()=>void;refresh:(message:string,done?:boolean)=>Promise<void>}
export default function Accounts({pid,day,detail,api,run,discard,changed,refresh}:Props){
  const [submitted,setSubmitted]=useState(false)
  const [initial]=useState(()=>detail.accounts.map(blank))
  const [draft,setDraft]=useState(initial)
  const [editing,setEditing]=useState<Member>()
  const [region,setRegion]=useState<Region|''>('')
  const accounts=draft.flatMap((a,i)=>a===initial[i]?[]:[{...a,previous_id:detail.accounts[i].snapshot?.id??null,positions:a.positions.map(p=>({
    symbol:symbol(p.symbol),shares:p.shares,cost:p.cost&&{unit_amount:p.cost.unit_amount,currency:p.cost.currency}
  }))}])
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
        <button className="pf-primary">{!editing&&<Plus size={14}/>}{editing?'保存账户':'新增账户'}</button>
        {editing&&<button type="button" onClick={()=>{setEditing(undefined);setRegion('')}}>取消</button>}
      </form>
    </section>
    {!!detail.accounts.length&&<form noValidate onSubmit={e=>{
      e.preventDefault()
      const form=e.currentTarget
      setSubmitted(true)
      const field=form.querySelector<HTMLInputElement>('.pf-accounts input[data-error]')
      if(field){field.focus();field.scrollIntoView({block:'center'});return}
      run(async()=>{
        const result=await api<{saved:number;warnings:string[]}>('/'+pid+'/snapshots',{day,accounts})
        await refresh([result.saved?'持仓与现金已保存。':'余额未变化。',...result.warnings].join(' '),true)
      })}}>
      <p>沪深股票和场内基金填 6 位代码，港股填 5 位。仅保存编辑过的账户，未填写的现金不计入资产。</p>
      <fieldset>
      <div className="pf-accounts">
      {detail.accounts.map((a,i)=><section className="pf-panel" key={a.id}>
        <div className="pf-row"><b>{a.alias}</b>
          <small>{a.region?regions[a.region]+'账户':'开户地区待确认'} · {a.start_date} 起 · {a.snapshot?a.snapshot.as_of+' 已保存':'未录入'}</small>
          <button type="button" onClick={()=>{setEditing(a);setRegion(a.region??'');window.scrollTo(0,0)}}>修改账户</button>
          {a.start_date<day&&!a.end_date&&<button type="button" className="pf-quiet" onClick={()=>{
            if(window.confirm('从 '+day+' 起停用该账户？此账户将不再计入组合，历史持仓和流水保留。'))saveAccount('/'+a.id+'/close',{day},'账户已停用')
          }}>停用账户</button>}</div>
        {!a.region&&<p className="pf-alert">请先修改账户并选择开户地区，系统将按证券市场匹配持有渠道。</p>}
        <p className="pf-note">{detail.ledger.balances[a.id]?.traded?'此处只核对余额，买卖请到交易流水登记。':'保存后按当日收盘余额入账，次日起可登记交易。'}</p>
        <Editor submitted={submitted} value={draft[i]} region={a.region} set={b=>{changed();setDraft(draft.map((d,j)=>j===i?b:d))}}/>
      </section>)}
      </div>
      <div className="pf-inline pf-submit">
        <button className="pf-primary" disabled={!accounts.length}>保存持仓</button>
      </div>
      </fieldset>
    </form>}
  </div>
}
