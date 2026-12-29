<script setup lang="ts">
import { useRoute } from 'vue-router'
import AppNavigation from '@/components/AppNavigation.vue'
const route = useRoute()
</script>

<template>
  <router-view v-if="['Admin','Login','Register','Forbidden','AdminDashboard'].includes(String(route.name))" :key="route.fullPath" />
  <div v-else class="app-shell" :class="{'planner-shell':route.name==='CreateTrip'}">
    <AppNavigation/>
    <main class="page"><router-view :key="route.fullPath"/></main>
  </div>
</template>

<style scoped>
.app-shell { margin: 0 auto; border: 1px solid #e1e5e8; border-radius: 18px; background: #f6f6f6; box-shadow: 0 18px 55px #263a4220; min-height: 0; }
.page { padding: 8px; min-height: 0; }
/* Only page content owns the planner palette; navigation has its own contract. */
.planner-shell { --primary: #4bb967; --primary-weak: #eef9f0; --muted: #8794a5; background: #fff; color: #30445c; }
.planner-shell > .page { padding: 0; }
</style>
