<script setup lang="ts">
withDefaults(defineProps<{name?:string;size?:number}>(),{name:'book',size:20})
const paths:Record<string,string>={book:'M4 4h6a3 3 0 0 1 3 3v14a4 4 0 0 0-4-2H4z M20 4h-4a3 3 0 0 0-3 3v14a4 4 0 0 1 4-2h3z',chat:'M21 11.5a8.5 8.5 0 0 1-8.5 8.5H5l-3 2 1.8-5.2A8.5 8.5 0 1 1 21 11.5Z M7 10h9 M7 14h6',box:'m3 7 9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10 M7 4.8l9 5',plus:'M12 5v14 M5 12h14',search:'M20 20l-5-5 M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0',arrow:'M5 12h14 M13 6l6 6-6 6',upload:'M12 16V3 M7 8l5-5 5 5 M4 14v6h16v-6',file:'M14 2H5v20h14V7z M14 2v6h5 M8 12h8 M8 16h6',check:'m5 12 4 4L19 6',clock:'M12 8v5l3 2 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',settings:'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M9 3l-1 3-3 1-2 3 2 2-1 4 3 2 3-1 3 3 3-2v-3l4-2-1-4-3-1-1-4z',chevron:'m9 5 7 7-7 7',down:'m6 9 6 6 6-6',close:'M6 6l12 12 M6 18 18 6',layers:'m12 3 10 5-10 5L2 8z M2 12l10 5 10-5 M2 17l10 5 10-5',spark:'m12 2 2.8 7.2L22 12l-7.2 2.8L12 22l-2.8-7.2L2 12l7.2-2.8z',send:'m3 3 18 9-18 9 4-9z M7 12h14',stop:'M6 6h12v12H6z',link:'m10 13 4-4 M8 15l-2 2a3 3 0 0 1-4-4l5-5a3 3 0 0 1 4 0 M13 9l2-2a3 3 0 0 1 4 4l-5 5a3 3 0 0 1-4 0',grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',list:'M8 6h13 M8 12h13 M8 18h13 M3 6h.01 M3 12h.01 M3 18h.01',warning:'m12 3 10 18H2z M12 9v5 M12 17h.01',refresh:'M20 7v5h-5 M20 12a8 8 0 1 0-2 5',folder:'M3 5h6l2 3h10v12H3z',database:'M20 6c0 2-4 3-8 3S4 8 4 6s4-3 8-3 8 1 8 3Z M4 6v12c0 2 4 3 8 3s8-1 8-3V6 M4 12c0 2 4 3 8 3s8-1 8-3',external:'M14 3h7v7 M21 3 10 14 M10 3H3v18h18v-7',edit:'m15 4 5 5-11 11H4v-5z M13 6l5 5'}
Object.assign(paths, {
  trend: 'M3 19h18M4 15l6-6 4 4 7-8m-6 0h6v6',
  compare: 'M3 7h17l-4-4m5 14H4l4 4M20 7l-4 4M4 17l4-4',
  review: 'M9 4H5v17h14V4h-4M9 3h6v4H9zM8 14l3 3 5-6',
  lock: 'M5 10h14v11H5z M8 10V7a4 4 0 1 1 8 0v3 M12 14v3',
  menu: 'M3 6h18 M3 12h18 M3 18h18',
  accounts: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M13 3a4 4 0 0 1 0 8 M22 21v-2a4 4 0 0 0-3-3.87 M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
  key: 'M9 15a6 6 0 1 1 6-6 M13 11l8 8-2 2-2-2-2 2-3-3 M7 7h.01',
  logout: 'M9 3H4v18h5 M9 12h12 M17 8l4 4-4 4',
})
</script>
<template><svg :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="paths[name]||paths.book"/></svg></template>
