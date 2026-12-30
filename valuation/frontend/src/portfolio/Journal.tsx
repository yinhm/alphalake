import { useState, type FormEvent } from 'react'
import { ArrowRight, BookOpen, Undo2 } from 'lucide-react'
import { unit, channels, regions, route, fmt, symbol, type Activity, type Api, type Detail, type LedgerBalance, type Projection, type Run } from './types'

const actions:Record<string,string> = {buy:'买入',sell:'卖出',dividend:'现金分红',deposit:'入金',withdraw:'出金',
  transfer:'证券转仓',cash_transfer:'现金划转',fx:'换汇',adjust:'核定股数',opening:'期初',balance:'收盘余额'}
const currency=(e:Activity)=>e.currency??(e.symbol?.startsWith('HK')?'HKD':'CNY')
const opposite=(c:string)=>c==='HKD'?'CNY':'HKD'
type Props = {pid:string;day:string;detail:Detail;api:Api;run:Run;discard:()=>boolean;
  changed:(value:boolean)=>void;refresh:(msg:string,id?:string)=>Promise<void>;overview:()=>Promise<void>;selected?:string}

function Balances({data}:{data:LedgerBalance|null}){
  if (!data) return <span>未启用</span>
  return <div>
    <b>{Object.entries(data.cash).map(([k,v])=>k+' '+fmt(v)).join(' · ')}</b>
    {data.positions.map(x=><small key={x.symbol}>{x.symbol} · {x.channel?(channels[x.channel]??x.channel):'渠道待核'} · {fmt(x.shares,0)} {unit(x.symbol)} · {!x.cost?'成本待核':
      (x.cost.basis==='remaining'?'每':'摊薄每')+unit(x.symbol)+' '+x.cost.unit_amount+' '+x.cost.currency+' · 合计 '+fmt(x.cost.amount)}</small>)}
  </div>
}

function Reconcile({book}:{book:LedgerBalance}){
  const rec=book.reconciliation
  if (!rec) return <small>尚无独立对账快照</small>
  return <div className={rec.differences.length?'pf-alert':'pf-note'}>
    对账日 {rec.day} · {!rec.complete?'范围未核全':rec.differences.length?'数量或现金存在差异':'数量与现金一致'}
    {rec.differences.map(x=><div key={x.key}>{x.key} · 账面 {x.expected} / 实际 {x.actual}</div>)}
  </div>
}

export default function Journal({pid,day,detail,api,run,changed,discard,refresh,overview,selected}:Props){
  const {accounts,ledger:{balances,entries}}=detail
  const [account,setAccount]=useState(accounts.find(a=>a.id===selected)?.id??accounts.find(a=>!balances[a.id])?.id??accounts[0]?.id)
  const [kind,setKind]=useState('buy')
  const [code,setCode]=useState('')
  const [ccy,setCcy]=useState('CNY')
  const [query,setQuery]=useState('')
  const [cancel,setCancel]=useState<Activity>()
  const [pending,setPending]=useState<{body:object;result:Projection}>()
  const member=accounts.find(a=>a.id===account)
  if (!member) return <section className="pf-panel">先在“账户与持仓”添加账户。可从零余额开始，也可使用已确认的期初持仓。</section>
  const book=balances[account], snap=member.snapshot
  const name=(id:string)=>accounts.find(a=>a.id===id)?.alias??'原账户'
  const earliest=book?.snapshot_id?new Date(Date.parse(book.opening)+86400000).toISOString().slice(0,10):book?.opening
  const tooEarly=!!earliest&&day<earliest
  const targets=accounts.filter(a=>a.id!==account&&balances[a.id])
  const trade=['buy','sell'].includes(kind)
  const stock=trade||['transfer','dividend','adjust'].includes(kind)
  const dividend=kind==='dividend'
  const cash=!stock||dividend
  const transfer=['transfer','cash_transfer'].includes(kind)
  const validOpening=!snap||!!(snap.positions_complete&&snap.cash_complete)
  const filtered=entries.filter(e=>[name(e.account_id),e.target_id&&name(e.target_id),actions[e.kind],e.name,e.symbol,e.note,e.source,e.external_id,e.day]
    .join(' ').toLowerCase().includes(query.trim().toLowerCase()))
  const path='/'+pid+'/entries'
  function preview(body:object){
    changed(true)
    run(async()=>setPending({body,result:await api<Projection>(path,body)}))
  }
  function submit(ev:FormEvent<HTMLFormElement>){
    ev.preventDefault()
    const data=Object.fromEntries(new FormData(ev.currentTarget))
    if(cancel) return preview({void_id:cancel.id,reason:data.reason})
    const item={...data,kind:book?kind:'opening',account_id:account,external_id:crypto.randomUUID(),
      day:book?String(data.day):snap?.as_of??day,
      snapshot_id:book?undefined:snap?.id,shares:data.shares?Number(data.shares):undefined,
      symbol:data.symbol?symbol(String(data.symbol)):undefined}
    preview({entries:[item]})
  }
  return <div className="pf-journal">
    <div className="pf-book">
    <section className="pf-panel">
      <div className="pf-row"><h2><BookOpen size={16}/> {cancel?'撤销流水':book?'新增流水':'启用账户流水'}</h2>
        <small>仅记账，不向券商下单</small></div>
      <form key={account+(cancel?.id??'')} onSubmit={submit} onChange={()=>{changed(true);setPending(undefined)}}>
        {cancel?<><p>{cancel.day} · {name(cancel.account_id)} · {actions[cancel.kind]} {cancel.symbol} {cancel.amount||cancel.shares}</p>
          <label>撤销原因<input name="reason" required maxLength={200} pattern=".*\S.*"/></label></>:<>
        <div className="pf-inline">
          <label>记账账户<select aria-label="记账账户" value={account} onChange={e=>{
            e.stopPropagation()
            if(discard()){setAccount(e.target.value);setCode('');setPending(undefined);changed(false)}
          }}>{accounts.map(a=><option key={a.id} value={a.id}>{a.alias} · {a.region?regions[a.region]:'地区待确认'}{balances[a.id]?'':' · 未启用'}</option>)}</select></label>
          {book&&<label>业务类型<select aria-label="业务类型" value={kind} onChange={e=>{setKind(e.target.value);setCode('')}}>
            {Object.entries(actions).filter(([k])=>k!=='opening'&&k!=='balance').map(([k,v])=><option key={k} value={k}>{v}</option>)}
          </select></label>}
        </div>
        {!book?<div className="pf-note">{snap?
          validOpening?'从 '+snap.as_of+' 已确认持仓开始，次日起记账。':'请先在“账户与持仓”完整确认期初持仓及现金。':
          '从 '+day+' 零余额开始，当天即可入金。已有持仓请先在“账户与持仓”确认期初快照。'}</div>:<>
        <div className="pf-inline" key={kind}>
          <label>发生日期<input type="date" name="day" defaultValue={day} min={earliest} max={day} required/></label>
          {stock&&<label>证券代码<input name="symbol" required value={code} onChange={e=>setCode(e.target.value)} autoComplete="off" placeholder="600941 / 00700" list="pf-symbols"/></label>}
          {stock&&kind!=='dividend'&&<label>{(kind==='adjust'?'核定后总':'')+unit(code)+'数'}<input inputMode="numeric" name="shares" required pattern="[1-9][0-9]{0,11}"/></label>}
          {trade&&<label>成交单价（原币）<input name="price" required inputMode="decimal" placeholder={'每'+unit(code)} /></label>}
          {cash&&<label>{kind==='fx'?'付出币种':'币种'}<select name="currency" value={ccy} onChange={e=>setCcy(e.target.value)}><option>CNY</option><option>HKD</option></select></label>}
          {cash&&<label>{kind==='fx'?'付出本金':kind==='dividend'?'税前总金额':'金额'}<input name="amount" required inputMode="decimal"/></label>}
          {kind==='fx'&&<label>实际收到 {opposite(ccy)}<input name="received" required inputMode="decimal"/></label>}
          {dividend&&<label>实扣税额<input name="tax" required inputMode="decimal" placeholder="未扣税填 0"/></label>}
          {(trade||kind==='fx'||dividend)&&<label>{dividend?'其他费用':kind==='fx'?'费用 '+ccy:'税费（原币）'}<input name="fee" required defaultValue="0" inputMode="decimal"/></label>}
          {transfer&&<label>转入账户<select name="target_id" defaultValue="" required><option value="" disabled>请选择</option>
            {targets.map(a=><option key={a.id} value={a.id}>{a.alias}</option>)}</select></label>}
          <label>{kind==='adjust'?'核对依据':'备注'}<input name="note" required={kind==='adjust'} maxLength={200}/></label>
        </div>
        <datalist id="pf-symbols">{book.positions.map(x=><option key={x.symbol} value={x.symbol}/>)}</datalist>
        {!cancel&&tooEarly&&<p className="pf-alert">已登记所选日收盘余额，请切换至 {earliest} 或之后登记流水。</p>}
        {transfer&&!targets.length&&<p className="pf-alert">请先在本组合启用另一个账户。</p>}
        {stock&&<div className="pf-note">持有渠道 · <b>{route(member.region,code)}</b>
          {dividend&&' · 请按该渠道的实收记录填写税费，开户地区不能单独确定税率。'}</div>}
        <p>{kind==='adjust'?'仅用于拆并股、送转或核实股数，保持总成本不变。':trade?'沪深以人民币、港股以港元记账。按实际成交数量填写，基金用份。':kind==='dividend'?'按实收日登记，公告分派不会自动入账。':'同日按录入顺序记账。'}</p>
        </>}
        </>}
        <div className="pf-inline">
          <button className="pf-primary" disabled={!!pending||(!cancel&&(!book?!validOpening:tooEarly||transfer&&!targets.length))}>{cancel?'预览撤销':book?'预览入账':'预览期初'}<ArrowRight size={15}/></button>
          {cancel&&<button type="button" onClick={()=>{setCancel(undefined);setPending(undefined);changed(false)}}>取消撤销</button>}
        </div>
      </form>
      {pending&&<div className="pf-projection" aria-live="polite">
        {pending.result.entries.map(e=><p key={e.id}><b>{e.day} · {actions[e.kind]} {e.name}</b> {e.channel&&channels[e.channel]} {e.target_channel&&' → '+channels[e.target_channel]} {e.tax&&' · 税前 '+e.amount+' · 实扣税 '+e.tax+' · 费用 '+e.fee+' · 净额 '}{e.cash_delta&&currency(e)+' '+fmt(e.cash_delta)}
          {e.received&&' → '+opposite(currency(e))+' '+fmt(e.received)}
          {e.kind==='sell'&&' · 已实现盈亏 '+fmt(e.realized)}</p>)}
        <small>全部已录流水重算后的余额，含后续已登记交易</small>
        {pending.result.changes.map(c=><div key={c.id}><h3>{name(c.id)}</h3><Balances data={c.after}/></div>)}
        <div className="pf-inline">
        <button className="pf-primary" onClick={()=>run(async()=>{
          await api(path,{...pending.body,digest:pending.result.digest})
          changed(false)
          await refresh(cancel?'流水已撤销，后续余额已重算。':'已入账，持仓和现金已更新。',book?account:undefined)
        })}>{cancel?'确认撤销':'确认入账'}</button>
        <button onClick={()=>setPending(undefined)}>返回修改</button></div>
      </div>}
    </section>
    <section className="pf-panel">
      <div className="pf-row"><h2>账面持仓与对账</h2><button onClick={()=>{if(discard())run(overview)}}>查看持仓</button></div>
      {book?<><p>{member.alias} · {book.opening} 起</p><Balances data={book}/>
        <div className="pf-results">{Object.entries(book.results).map(([unit,result])=>
          <div key={unit}><small>{unit} · 期初以来</small>已实现 {result.realized==null?'待核':fmt(result.realized)} · 净分红 {fmt(result.dividends)}</div>)}</div>
        <Reconcile book={book}/>
        <small>期初按券商摊薄单价登记，买入加成本，卖出减净回款，分红另列。卖出含期初的仓位，已实现盈亏待核。新建仓按移动加权成本核算。</small>
      </>:<p>请核对期初。本账户属于当前组合，后续对账快照不会覆盖流水。</p>}
    </section>
    </div>
    <section className="pf-panel">
      <div className="pf-row"><h2>全部流水 · {filtered.length}</h2><input aria-label="筛选流水" value={query} onChange={e=>setQuery(e.target.value)} placeholder="账户、代码、日期或备注"/></div>
      <div className="pf-scroll"><table>
        <thead><tr>{['日期','账户','类别','证券 / 对方','数量','单价','税费','现金变动','已实现盈亏','来源 / 备注','操作'].map(x=><th key={x}>{x}</th>)}</tr></thead>
        <tbody>{filtered.map(e=><tr key={e.id} className={e.voided_at?'pf-void':''}>
          <td>{e.day}</td><td>{name(e.account_id)}</td><td>{actions[e.kind]}</td>
          <td>{e.name||e.symbol}{e.target_id&&' → '+name(e.target_id)}{e.snapshot_id&&'确认余额'}<small>{e.name&&e.symbol} {e.channel&&channels[e.channel]}{e.target_channel&&' → '+channels[e.target_channel]}</small></td>
          <td>{fmt(e.shares,0)}</td><td>{e.price??'—'}</td><td>{e.tax!=null?<>{'税 '+fmt(e.tax)}<small>费 {fmt(e.fee)}</small></>:Number(e.fee)?fmt(e.fee):'—'}</td>
          <td>{e.voided_at?(e.amount??'—'):e.cash_delta?currency(e)+' '+fmt(e.cash_delta):'—'}
            {e.received&&<small>+ {opposite(currency(e))} {fmt(e.received)}</small>}</td>
          <td>{e.kind==='sell'&&!e.voided_at&&e.realized==null?'待核':fmt(e.realized)}</td>
          <td title={e.source+' / '+e.external_id}>{e.source==='manual'?'手工':e.source}<small>{e.note}</small></td>
          <td>{e.kind==='balance'?'在持仓中更正':e.voided_at?'已撤销 · '+e.void_reason:<button onClick={()=>{
            if(discard()){changed(false);setPending(undefined);setAccount(accounts.some(a=>a.id===e.account_id)?e.account_id:account);setCancel(e);window.scrollTo(0,0)}
          }}><Undo2 size={13}/>撤销</button>}</td>
        </tr>)}</tbody>
      </table></div>
      {!filtered.length&&<p>没有符合条件的流水。</p>}
    </section>
  </div>
}
