<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import http from '@/api/http'
import { auth, can, apiError } from '@/stores/access'
import AppIcon from '@/components/AppIcon.vue'
import CityArtwork from '@/components/CityArtwork.vue'
import { cityRanking } from '@/data/cityRanking'

const route = useRoute()
const router = useRouter()
const rows = ref<any[]>([])
const favorites = ref<string[]>([])
const loading = ref(true)
const error = ref('')
const query = ref('')
const area = ref('全部地区')
const busy = ref(false)
const failedImages = ref(new Set<number>())
const cities = computed(() => cityRanking(rows.value))
const areas = computed(() => ['全部地区', ...['华北', '东北', '华东', '华中', '华南', '西南', '西北', '港澳台', '其他地区'].filter(name => cities.value.some(city => city.area === name))])
const visible = computed(() => {
  const term = query.value.trim().toLocaleLowerCase()
  return cities.value.filter(city => {
    const matches = !term || [city.city, city.name, city.province, city.area, city.description]
      .some(value => String(value || '').toLocaleLowerCase().includes(term))
    return matches && (area.value === '全部地区' || city.area === area.value)
  })
})
let loadVersion = 0

async function load() {
  const version = ++loadVersion
  loading.value = true
  error.value = ''
  area.value = '全部地区'
  query.value = ''
  try {
    const { data } = await http.get('/api/public/destinations')
    if (version !== loadVersion) return
    rows.value = data
    failedImages.value = new Set()
    if (can('personal.manage')) {
      const personal = await http.get('/api/personal')
      if (version === loadVersion) favorites.value = personal.data.favorites
    }
  } catch (reason) {
    if (version === loadVersion) error.value = apiError(reason)
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

function search() { query.value = query.value.trim() }

async function favorite(city: any) {
  if (!auth.user) { void router.push('/login?redirect=' + route.path); return }
  if (!can('personal.manage') || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const key = 'destination:' + city.id
    const { data } = await http.post('/api/personal/actions', { key, action: favorites.value.includes(key) ? 'unfavorite' : 'favorite' })
    favorites.value = data.favorites
  } catch (reason) {
    error.value = apiError(reason)
  } finally {
    busy.value = false
  }
}

function viewCity(city: string) { void router.push(`/destinations/${encodeURIComponent(city)}`) }
onMounted(() => void load())
</script>

<template>
  <div class="destination-page">
    <header class="destination-heading"><h1>全部城市</h1></header>
    <form class="catalog-controls" @submit.prevent="search">
      <label class="catalog-search">
        <AppIcon name="search" :size="19"/>
        <input v-model="query" placeholder="搜索城市、省份或地区" aria-label="搜索城市、省份或地区" maxlength="100"/>
        <button v-if="query" type="button" aria-label="清空搜索" @click="query=''">×</button>
      </label>
      <button class="catalog-soft" :disabled="loading">搜索城市</button>
    </form>
    <nav class="area-filters" aria-label="按地区筛选">
      <button v-for="name in areas" :key="name" :class="{active:area===name}" :aria-pressed="area===name" @click="area=name">{{name}}</button>
    </nav>
    <p v-if="error" class="catalog-error" role="alert">{{error}} <button @click="load">重试</button></p>
    <div v-if="loading" class="catalog-empty">加载中…</div>
    <template v-else>
      <section class="destination-grid" aria-label="城市列表">
        <article v-for="city in visible" :key="city.id" class="destination-card">
          <button class="art-button" :aria-label="'查看'+city.city" @click="viewCity(city.city)">
            <img v-if="city.image_url&&!failedImages.has(city.id)" class="destination-photo" :src="city.image_url" :alt="city.city+'实景照片'" loading="lazy" decoding="async" @error="failedImages.add(city.id)"/>
            <CityArtwork v-else :city="city.city" :area="city.area"/>
          </button>
          <button class="favorite-city" :class="{saved:favorites.includes('destination:'+city.id)}" :aria-label="(favorites.includes('destination:'+city.id)?'取消收藏':'收藏')+city.city" :aria-pressed="favorites.includes('destination:'+city.id)" :disabled="busy||!!auth.user&&!can('personal.manage')" @click.stop="favorite(city)">
            <AppIcon name="heart" :size="17"/>
          </button>
          <div class="destination-body">
            <div><button class="destination-city-title" @click="viewCity(city.city)">{{city.city}}</button><span>{{city.province}} · {{city.area}}</span></div>
            <p>{{city.description}}</p>
            <footer><span><AppIcon name="folder" :size="13"/>{{city.heat}} 篇攻略</span><router-link :to="{path:'/travel/create',query:{destination:city.city}}">规划旅程 ↗</router-link></footer>
          </div>
        </article>
      </section>
      <p v-if="!visible.length" class="catalog-empty">{{query?'暂无匹配城市':'暂无城市'}}</p>
    </template>
  </div>
</template>
<style scoped src="./destinations.css"></style>
<style scoped>
.catalog-controls>.catalog-soft{padding:13px 20px;white-space:nowrap}.catalog-controls{justify-content:flex-start}@media(max-width:700px){.catalog-controls{gap:10px}.catalog-controls>.catalog-soft{padding:13px 10px}}
</style>
