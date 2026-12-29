<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute,useRouter } from 'vue-router'
import DeleteAction from '@/components/DeleteAction.vue'
import GuidePhoto from '@/components/GuidePhoto.vue'
import GuideRouteMap from '@/components/GuideRouteMap.vue'
import GuideFood from '@/components/GuideFood.vue'
import GuideArticle from '@/components/GuideArticle.vue'
import {publicTicket,publicTravelText,publicTravelError} from '@/utils/travelPresentation'
import GuideCover from '@/components/GuideCover.vue'
import GuideEditor from '@/components/GuideEditor.vue'
import TouristPhotoGallery from '@/components/TouristPhotoGallery.vue'
import http from '@/api/http'
import { apiError } from '@/stores/access'
import {createUUID} from '@/utils/uuid'
const router=useRouter()
const route=useRoute(),doc=ref<any>(null),error=ref(''),busy=ref(false),editing=ref(false)
async function fetchPlan(){try{doc.value=(await http.get('/api/plans/'+encodeURIComponent(String(route.params.id)))).data}catch(e){error.value=apiError(e)}}
async function submit(){busy.value=true;try{doc.value=(await http.post('/api/plans/'+doc.value.id+'/submit')).data}catch(e){error.value=apiError(e)}finally{busy.value=false}}
async function retryDegraded(){
  const runId=doc.value?.payload?.agentRunId
  if(!runId||busy.value)return
  busy.value=true;error.value=''
  try{
    const {data}=await http.post(`/api/agent-runs/${runId}/revise`,{
      requirements:doc.value.payload.requirements,request_id:createUUID(),
      conversation_id:doc.value.payload.conversationId||undefined,
      require_confirmation:false,agent_options:{}})
    await router.push({path:'/travel/create',query:{run:String(data.id)}})
  }catch(e){error.value=apiError(e)}finally{busy.value=false}
}
onMounted(fetchPlan)
</script>

<template>
  <div class="detail-wrap"><router-link to="/travel/create">← 返回旅行规划</router-link><p v-if="error" role="alert">{{publicTravelError(error)}}</p><template v-if="doc"><div class="detail-top"><span>{{doc.region}}</span><h1>{{doc.title}}</h1><p>状态：{{({draft:'草稿',pending:'待审核',published:'已公开',rejected:'已退回'} as Record<string,string>)[doc.status]}}</p><p v-if="doc.review_note">审核意见：{{doc.review_note}}</p><p v-if="doc.payload.quality==='degraded'" class="degraded-retry-note">此攻略包含暂缺数据或未完全通过审核，可重新生成一版。</p><div><button type="button" @click="editing=true">编辑攻略</button><button v-if="doc.payload.quality==='degraded'&&doc.payload.agentRunId" type="button" :disabled="busy" @click="retryDegraded">{{busy?'正在重新生成…':'重试生成'}}</button><router-link v-if="doc.status==='published'" :to="'/guides/'+doc.id">查看公开详情与评论</router-link><button v-if="['draft','rejected'].includes(doc.status)" :disabled="busy" @click="submit">提交公开审核</button><DeleteAction kind="guides" :id="doc.id" :title="doc.title" personal @completed="router.push('/my-guides')"/></div></div><div class="detail-cover"><GuideCover :cover="doc.cover" :alt="doc.title+'实景封面'"/></div><GuideArticle :plan="doc.payload"/><GuideRouteMap :plan="doc.payload"/><article v-if="!doc.payload.articleGenerated" v-for="(day,index) in (doc.payload.format==='article'?[]:doc.payload.days)" :key="index"><h2>DAY {{Number(index)+1}} · {{day.title}}</h2><div v-for="stop in day.stops||[]" :key="stop.id" class="detail-stop"><GuidePhoto :stop="stop"/><div><small>{{stop.time}} · {{stop.duration}} 分钟</small><h3>{{stop.name}}</h3><p>{{stop.description}}</p><p v-if="stop.notes">{{publicTravelText(stop.notes)}}</p><TouristPhotoGallery v-if="typeof stop.attractionId==='number'" :attraction-id="stop.attractionId" :name="stop.name"/></div><b>{{publicTicket(stop)}}</b></div><p v-if="day.notes" class="day-note">{{publicTravelText(day.notes)}}</p></article><GuideFood :guide-id="Number(doc.id)" :plan="doc.payload"/><GuideEditor v-if="editing" :id="Number(doc.id)" @close="editing=false" @saved="fetchPlan"/></template><p v-else-if="!error">正在加载个人攻略…</p></div>
</template>

<style scoped>
.detail-wrap {
  max-width: 1000px;
  margin: 24px auto;
}
.detail-wrap{padding:20px;color:#5c6962}.detail-wrap>a{color:#71a47b;font-size:15px}.detail-top{padding:30px 0;line-height:2}.detail-top>span{font-size:14px;color:#a5b0a8}.detail-top h1{font-size:28px;font-weight:500}.detail-top>p{font-size:15px;color:#9aa79c}.detail-top>div{display:flex;gap:15px;margin-top:20px}.detail-top a,.detail-top button{background:#eff8ee;border:1px solid #d4e6d4;padding:9px 15px;border-radius:6px;font-size:15px;color:#76a177}article{background:white;border:1px solid #e7ede7;border-radius:12px;padding:25px;margin:15px 0}article h2{font-size:20px;font-weight:500}.detail-stop{display:flex;gap:16px;border-top:1px solid #eef1ed;padding-top:20px;margin-top:20px;align-items:center}.detail-stop img{width:70px;height:70px;object-fit:cover;border-radius:8px}.detail-stop>div{flex:1}.detail-stop h3{font-size:18px;margin:8px 0}.detail-stop small,.detail-stop p{font-size:16px;line-height:1.8;color:#9ca79c}.detail-stop>b{font-weight:500;font-size:17px;color:#91aa91}.detail-wrap>article .day-note{font-size:18px}

.detail-card h2 {
  font-size: 21px;
  margin-bottom: 12px;
}

.tip {
  font-size: 16px;
  color: var(--muted);
  line-height: 1.8;
}
@media(max-width:600px){.detail-stop{flex-wrap:wrap;align-items:flex-start}.detail-top>div{flex-wrap:wrap}}
</style>

<style scoped>.detail-cover{height:130px;border-radius:10px;overflow:hidden;margin-bottom:20px}.degraded-retry-note{padding:8px 12px;border-radius:8px;background:#fff8e8;color:#98723c!important}</style>
