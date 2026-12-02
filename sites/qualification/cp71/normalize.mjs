import {createInterface} from 'node:readline';
for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})){
 let v=JSON.parse(line),original=v;
 for(let i=0;i<5;i++) {let j=JSON.parse(v);if(j.result?.content) j.result.content=j.result.content.map(c=>{try{return {...c,text:JSON.stringify(JSON.parse(c.text))}}catch{return c}});v=JSON.stringify(j)}
 let j=JSON.parse(v),s=j.result?.structuredContent;
 let next=null;if(s?.kind==='integer')next=(BigInt(s.result)+1n).toString();
 console.log(JSON.stringify({wire:v,exact_next:next}));
}
