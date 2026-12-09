<script setup lang="ts">
defineProps<{side:'left'|'right',buttons?:boolean[],bitOf:(side:string,glyph:string)=>number,bitLabel:(side:string,bit:number)=>string,highlight?:number[],highlightGlyphs?:string[],dim?:boolean,annotated?:boolean,bitHint?:(side:string,bit:number)=>string,available?:number[],active?:number[]}>()
const KEYS=[{x:100,y:86,g:'上',k:87,kk:95,fn:69,r:15},{x:100,y:158,g:'下',k:159,kk:167,fn:184,r:15},{x:60,y:122,g:'左',k:123,kk:131,fn:148,r:15},{x:140,y:122,g:'右',k:123,kk:131,fn:148,r:15},{x:100,y:122,g:'中',k:123,kk:131,fx:150,fn:86,r:14,lead:'M110 113 L138 90'}]
const ANNOTATED_KEYS=[
 {x:160,y:106,g:'上',tx:80,ty:84,anchor:'end',lead:'M145 102 L92 80 H84'},
 {x:160,y:178,g:'下',tx:80,ty:224,anchor:'end',lead:'M145 184 L92 220 H84'},
 {x:120,y:142,g:'左',tx:80,ty:146,anchor:'end',lead:'M104 142 H84'},
 {x:200,y:142,g:'右',tx:240,ty:146,anchor:'start',lead:'M216 142 H236'},
 {x:160,y:142,g:'中',tx:240,ty:86,anchor:'start',lead:'M171 131 L224 82 H236'},
] as const
</script>
<template>
 <div class="grip-card" :class="{dim}">
  <span class="grip-title">{{side==='left'?'左手柄':'右手柄'}}</span>
  <svg v-if="annotated" viewBox="0 20 320 244" class="grip-svg annotated-svg" role="img"
    :aria-label="(side==='left'?'左手柄':'右手柄')+'：'+ANNOTATED_KEYS.map(k=>k.g+'键 '+(bitLabel(side,bitOf(side,k.g))||'未绑定')+' '+(bitHint?.(side,bitOf(side,k.g))||'')).join('；')">
   <rect x="92" y="28" width="136" height="188" rx="20" class="grip-body"/>
   <rect x="124" y="40" width="72" height="22" rx="10" class="grip-slot"/>
   <rect x="130" y="44" width="60" height="14" rx="7" class="grip-wheel"/>
   <path d="M145 46v10M160 46v10M175 46v10" class="grip-knurl"/>
   <text x="160" y="75" class="grip-sub">J7 滚轮 · 手动</text>
   <g v-for="k in ANNOTATED_KEYS" :key="k.g" :data-key="k.g" class="key-annotation"
     :class="{available:!dim&&(available===undefined||available.includes(bitOf(side,k.g))),active:!dim&&(active||[]).includes(bitOf(side,k.g)),recommended:!dim&&(highlight||[]).includes(bitOf(side,k.g))}">
    <circle :cx="k.x" :cy="k.y" r="16" :class="['grip-btn',{lit:!!(buttons||[])[bitOf(side,k.g)],pulse:!dim&&(highlight||[]).includes(bitOf(side,k.g))}]"/>
    <text :x="k.x" :y="k.y+1" :class="['grip-num',{lit:!!(buttons||[])[bitOf(side,k.g)]}]">{{k.g}}</text>
    <text :x="k.x" :y="k.y+11" class="grip-key-bit">键{{bitOf(side,k.g)+1}}</text>
    <template v-if="bitLabel(side,bitOf(side,k.g))">
     <path :d="k.lead" class="grip-lead"/>
     <text :x="k.tx" :y="k.ty" :style="{textAnchor:k.anchor}" class="grip-fn">{{bitLabel(side,bitOf(side,k.g))}}</text>
     <text v-if="bitHint" :x="k.tx" :y="k.ty+15" :text-anchor="k.anchor" class="grip-action-hint">{{bitHint(side,bitOf(side,k.g))}}</text>
    </template>
   </g>
   <rect x="136" y="216" width="48" height="40" rx="16" class="grip-body"/>
   <ellipse cx="160" cy="242" rx="11" ry="6" class="grip-hole"/>
  </svg>
  <svg v-else viewBox="0 0 200 290" class="grip-svg" aria-hidden="true">
   <rect x="32" y="8" width="136" height="188" rx="20" class="grip-body"/>
   <rect x="64" y="20" width="72" height="22" rx="10" class="grip-slot"/>
   <rect x="70" y="24" width="60" height="14" rx="7" class="grip-wheel"/>
   <path d="M85 26v10M100 26v10M115 26v10" class="grip-knurl"/>
   <text x="100" y="55" class="grip-sub">J7 滚轮 · 第七轴（手动）</text>
   <g v-for="k in KEYS" :key="k.g">
    <circle :cx="k.x" :cy="k.y" :r="k.r"
      :class="['grip-btn',{lit:!!(buttons||[])[bitOf(side,k.g)],pulse:!dim&&((highlight||[]).includes(bitOf(side,k.g))||(highlightGlyphs||[]).includes(k.g))}]"/>
    <text :x="k.x" :y="k.k" :class="['grip-num',{lit:!!(buttons||[])[bitOf(side,k.g)]}]">{{k.g}}</text>
    <text :x="k.x" :y="k.kk" :class="['grip-key-bit',{lit:!!(buttons||[])[bitOf(side,k.g)]}]">键{{bitOf(side,k.g)+1}}</text>
    <path v-if="k.lead&&bitLabel(side,bitOf(side,k.g))" :d="k.lead" class="grip-lead"/>
    <text v-if="bitLabel(side,bitOf(side,k.g))" :x="k.fx??k.x" :y="k.fn" class="grip-fn">{{bitLabel(side,bitOf(side,k.g))}}</text>
   </g>
   <rect x="76" y="196" width="48" height="82" rx="16" class="grip-body"/>
   <ellipse cx="100" cy="256" rx="11" ry="6" class="grip-hole"/>
  </svg>
 </div>
</template>
<style scoped>
.grip-card{background:#f4f7f2;border:1px solid #dae5d3;border-radius:7px;padding:6px 4px;text-align:center}
.grip-card.dim{background:#f3f4f2;border-color:#dcded9}
.grip-card.dim .grip-svg{opacity:.45;filter:grayscale(.75)}
.grip-title{font-size:11px;color:#53695e}
.grip-svg{width:100%;max-width:170px;height:auto}
.grip-body{fill:#e7eee4;stroke:#a5bca0;stroke-width:2}
.grip-btn{fill:#fff;stroke:#8aa693;stroke-width:2}
.grip-btn.lit{fill:#8fd18f;stroke:#2f7a3d}
.grip-btn.pulse{stroke:#e09b2d;stroke-width:3.5;animation:grip-pulse 1.3s ease-in-out infinite}
.grip-btn.pulse.lit{fill:#a7de9a}
@keyframes grip-pulse{0%,100%{stroke:#e09b2d;stroke-width:3.5}50%{stroke:#f2b95c;stroke-width:5.5}}
.grip-num{font-size:12px;fill:#36543f;text-anchor:middle;font-weight:600}
.grip-fn{font-size:9.5px;fill:#1f6e3a;text-anchor:middle;font-weight:700}
.grip-hole{fill:#fff;stroke:#a5bca0;stroke-width:2}
.grip-slot{fill:#2f3540}
.grip-wheel{fill:#98a3b3;stroke:#5a6474;stroke-width:1.5}
.grip-knurl{stroke:#5a6474;stroke-width:1.5;fill:none}
.grip-hub{fill:#e6ecf3;stroke:#b9c4d0;stroke-width:1.5}
.grip-lead{stroke:#7fae8f;stroke-width:1;fill:none}
.grip-key-bit{font-size:6.5px;fill:#6b7686;text-anchor:middle}
.grip-key-bit.lit{fill:#0c3a17}
.grip-num.lit{fill:#fff}
.grip-sub{font-size:8.5px;fill:#77877d;text-anchor:middle}
.annotated-svg{max-width:360px}
.annotated-svg .grip-fn{font-size:13px;fill:#87928b;font-weight:600}
.grip-action-hint{font-size:10px;fill:#87928b}
.key-annotation.available .grip-fn{fill:#24623c}
.key-annotation.available .grip-action-hint{fill:#52735f}
.key-annotation.available .grip-btn{stroke:#57936b}
.key-annotation.recommended .grip-fn,.key-annotation.recommended .grip-action-hint{fill:#986310}
.key-annotation.active .grip-btn{fill:#8fd18f;stroke:#226b36;stroke-width:3}
.key-annotation.active .grip-fn,.key-annotation.active .grip-action-hint{fill:#1c7138;font-weight:700}
@media(prefers-reduced-motion:reduce){.grip-btn.pulse{animation:none}}
</style>
