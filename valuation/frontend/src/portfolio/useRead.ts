import { useEffect, useEffectEvent, useState } from 'react'

export function useRead<T>(key:string,load:()=>Promise<T>){
  const query=useEffectEvent(load)
  const [attempt,retry]=useState(0)
  const id=key+'#'+attempt
  const [result,set]=useState<{id:string;data?:T;error?:string}>()
  useEffect(()=>{
    if(!key)return
    let current=true
    query().then(data=>{if(current)set({id,data})},e=>{if(current)set({id,error:e.message})})
    return ()=>{current=false}
  },[id,key])
  return {...(id===result?.id?result:{}),reload:()=>retry(x=>x+1)}
}
