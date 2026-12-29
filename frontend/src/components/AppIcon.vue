<script setup lang="ts">
withDefaults(defineProps<{name: string; size?: number}>(), {size:16})
const paths: Record<string,string> = {
  home:'m3 10 9-7 9 7v11H3V10Z M9 21v-8h6v8',
  shield:'M12 2 3 6v6c0 5 9 10 9 10s9-5 9-10V6l-9-4Z m-4 10 3 3 5-6',
  users:'M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0 M4 22v-4a6 6 0 0 1 12 0v4 M18 4a4 4 0 0 1 0 8 M19 16c3 0 4 2 4 6',
  settings:'M9 3h6l1 4 4 1v7l-4 1-1 5H9l-1-5-5-1V8l5-1 1-4Z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  edit:'m16 3 5 5-12 12-6 1 1-6L16 3Z M13 6l5 5',
  search:'M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0 M16 16l6 6',
  save:'M4 3h13l4 4v14H3V3h1Z M7 3v6h9V3 M7 21v-8h10v8',
  route:'M5 6a3 3 0 1 1 6 0 3 3 0 0 1-6 0 M13 18a3 3 0 1 1 6 0 3 3 0 0 1-6 0 M8 9v6a3 3 0 0 0 3 3h2',
  sun:'M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0 M12 1v2 M12 21v2 M1 12h2 M21 12h2 M4 4l2 2 M18 18l2 2 M4 20l2-2 M18 6l2-2',
  cloud:'M6 18a5 5 0 1 1 1-10 6 6 0 0 1 11 1 4.5 4.5 0 1 1 0 9H6Z',
  plus:'M12 5v14 M5 12h14',minus:'M5 12h14',
  trash:'M3 6h18 M9 6V3h6v3 M5 6l1 15h12l1-15 M10 10v7 M14 10v7',
  download:'M12 3v12 m-5-5 5 5 5-5 M4 16v5h16v-5',
  folder:'M3 6V3h6l3 3h9v15H3V6Z',
  pin:'M20 10c0 6-8 11-8 11S4 16 4 10a8 8 0 1 1 16 0Z M15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  chevron:'m9 5 7 7-7 7',left:'m15 5-7 7 7 7',
  check:'m5 12 4 4L19 6 M22 12a10 10 0 1 1-6-9',
  circle:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0 M8 12h8 M12 8v8',
  heart:'M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1.1-1.1a5.5 5.5 0 0 0-7.8 7.8L12 21l8.8-8.6a5.5 5.5 0 0 0 0-7.8Z',
  spark:'m12 2 2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5Z',
  plane:'m22 2-7 20-4-9-9-4 20-7Z M22 2 11 13',
  calendar:'M5 4h14a2 2 0 0 1 2 2v14H3V6a2 2 0 0 1 2-2Z M7 2v5 M17 2v5 M3 10h18',
  wallet:'M3 6h17v15H3V6Z M3 6V3h14v3 M16 12h5v5h-5Z',
  meal:'M4 3v6a3 3 0 0 0 6 0V3 M7 3v18 M18 3c-3 3-4 7-1 9h3 M20 3v18',
  link:'m10 13 4-4 M8 16l-1 1a4 4 0 0 1-6-6l5-5a4 4 0 0 1 6 0 M16 8l1-1a4 4 0 0 1 6 6l-5 5a4 4 0 0 1-6 0',
  message:'M20 11v6h-6l-3 4v-4H4V4h11 M20 2v5 M17.5 4.5h5',
  close:'m6 6 12 12 M6 18 18 6',trend:'m3 17 6-6 4 4 8-10 M15 5h6v6',
  clock:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0 M12 6v6l4 2',
}
</script>
<template><svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="paths[name] || paths.pin" /></svg></template>
