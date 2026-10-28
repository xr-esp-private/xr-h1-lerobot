export type Item=Record<string,any>
export function key(){return Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join('')}
export async function api(path:string,method='GET',body?:any){
  const r=await fetch('/api/v1/'+path,{method,headers:{'Content-Type':'application/json','X-Idempotency-Key':key()},body:body===undefined?undefined:JSON.stringify(body)})
  const value=await r.json()
  if(!r.ok)throw Error(typeof value.detail==='string'?value.detail:JSON.stringify(value.detail))
  return value
}
