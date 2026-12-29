<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { avatarSource, type AvatarUser } from '@/utils/avatar'
const props=withDefaults(defineProps<{user?:AvatarUser|null;alt?:string}>(),{alt:'用户头像'})
const failed=ref(false)
watch(()=>props.user?.avatar,()=>{failed.value=false})
const source=computed(()=>avatarSource(props.user,failed.value))
</script>
<template><img class="user-avatar" :src="source" :alt="alt" referrerpolicy="no-referrer" @error="failed=true"/></template>
<style scoped>.user-avatar{display:inline-block;width:37px;height:37px;border-radius:50%;object-fit:cover;flex-shrink:0;vertical-align:middle}</style>
