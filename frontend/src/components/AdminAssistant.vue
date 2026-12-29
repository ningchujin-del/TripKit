<script setup lang="ts">
import { ref } from 'vue'
import AppIcon from '@/components/AppIcon.vue'
import AdminAgentChat from './AdminAgentChat.vue'

const dialog = ref<HTMLDialogElement>()
const active = ref(false)

function open() {
  dialog.value?.showModal()
  active.value = Boolean(dialog.value?.open)
}
</script>

<template>
  <button class="admin-assistant-launcher" type="button" @click="open">
    <AppIcon name="spark" :size="18"/><span>管理助手</span>
  </button>
  <Teleport to="body">
    <dialog ref="dialog" class="admin-assistant-dialog" aria-labelledby="admin-assistant-title" @close="active=false">
      <header>
        <div><small>GLOBAL ADMIN AGENT</small><h2 id="admin-assistant-title"><AppIcon name="spark" :size="22"/>管理助手</h2></div>
        <button type="button" aria-label="关闭管理助手" @click="dialog?.close()">×</button>
      </header>
      <AdminAgentChat :active="active"/>
    </dialog>
  </Teleport>
</template>

<style scoped>
.admin-assistant-launcher{position:fixed;right:25px;bottom:24px;z-index:35;display:flex;gap:8px;align-items:center;border:1px solid #d7cced;background:linear-gradient(120deg,#8c76c2,#a48bce);color:white;padding:13px 19px;border-radius:24px;font-size:13px;box-shadow:0 6px 25px #5b3b7930}
.admin-assistant-dialog{position:fixed;inset:0 0 0 auto;margin:0 0 0 auto;width:min(460px,100vw);max-width:100vw;height:100dvh;max-height:100dvh;border:0;border-left:1px solid #e6deee;padding:27px;overflow:hidden;color:#897393;background:#fdfbff;box-shadow:-10px 0 55px #39224924}
.admin-assistant-dialog::backdrop{background:#24173135}
.admin-assistant-dialog header{display:flex;flex-shrink:0;align-items:center;justify-content:space-between;padding-bottom:20px;border-bottom:1px solid #eee6f5}
.admin-assistant-dialog header small{font-size:9px;letter-spacing:2px;color:#b6a5c6}
.admin-assistant-dialog h2{display:flex;align-items:center;gap:9px;font-size:23px;font-weight:500;margin-top:9px;color:#8c6baa}
.admin-assistant-dialog header button{background:none;font-size:28px;color:#bdaec9}
.admin-assistant-dialog[open]{display:flex;flex-direction:column}
</style>
