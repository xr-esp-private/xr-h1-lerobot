import type {Item} from './platform-api'
// Display aliases only: saved endpoint IDs, directions and calibration are unchanged.
export function jointDisplay(index:number,semantic:Item):Item {
 if(index!==4)return semantic
 return {...semantic,name:'肘部前后曲',endpoint_a:{...semantic.endpoint_a,label:'后曲'},endpoint_b:{...semantic.endpoint_b,label:'前曲'},note:'以伸直为零位；向前弯曲为前曲，反方向为后曲。J4弯曲肘部，J6弯曲腕部。'}
}
export function directionMessage(message:string|undefined,index:number){return index===4?(message||'').replaceAll('正曲','前曲').replaceAll('反曲','后曲'):message}
