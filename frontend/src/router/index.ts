import { createRouter, createWebHistory } from 'vue-router'
import { refreshAuth, auth, can, adminSections, adminHome } from '@/stores/access'

const router = createRouter({
  history: createWebHistory(),
  scrollBehavior(to) { return to.hash ? {el:to.hash,behavior:'smooth'} : {top:0} },
  routes: [
    {path:'/dashboard',redirect:'/'},
    {path:'/admin/dashboard',name:'AdminDashboard',component:()=>import('@/views/Dashboard/index.vue'),meta:{requiresAuth:true,permission:'stats.read'}},
    {path:'/destinations/hot',redirect:'/'},
    {path:'/guides/hot',name:'HotGuides',component:()=>import('@/views/Guides/index.vue')},
    {path:'/guides/upload',name:'UploadGuide',component:()=>import('@/views/Guides/Upload.vue'),meta:{requiresAuth:true,permission:'community.upload'}},
    {path:'/guides',name:'Guides',component:()=>import('@/views/Guides/index.vue')},
    {path:'/guides/:id',name:'PublicGuide',component:()=>import('@/views/Guides/Detail.vue')},
    {path:'/my-guides',name:'MyGuides',component:()=>import('@/views/Guides/Mine.vue'),meta:{requiresAuth:true,permission:'plan.own'}},
    {path:'/destinations',name:'Destinations',component:()=>import('@/views/Destinations/index.vue')},
    {path:'/destinations/:city',name:'CityDestination',component:()=>import('@/views/Destinations/CityDetail.vue')},
    {path:'/favorites',name:'Favorites',component:()=>import('@/views/Favorites/index.vue'),meta:{requiresAuth:true,permission:'personal.manage'}},
    { path:'/login', name:'Login', component:()=>import('@/views/Auth/Login.vue') },
    { path:'/register', name:'Register', component:()=>import('@/views/Auth/Register.vue') },
    { path:'/profile', name:'Profile', component:()=>import('@/views/Auth/Profile.vue'),meta:{requiresAuth:true} },
    { path:'/admin', redirect:()=>adminHome() },
    { path:'/admin/:section', name:'Admin', component:()=>import('@/views/Admin/index.vue'), meta:{requiresAuth:true} },
    { path:'/forbidden', name:'Forbidden', component:()=>import('@/views/Auth/Forbidden.vue') },
    { path: '/', name: 'Home', component: () => import('@/views/Home/index.vue') },
    {
      path: '/travel/create',
      name: 'CreateTrip',
      meta: { requiresAuth: true, permission:'plan.generate' },
      component: () => import('@/views/Travel/CreateTrip.vue'),
    },
    {
      path: '/travel/plans/:id',
      name: 'PlanDetail',
      meta: { requiresAuth: true, permission:'plan.own' },
      component: () => import('@/views/Travel/PlanDetail.vue'),
    },
  ],
})

router.beforeEach(async to=>{
  try {await refreshAuth()} catch {if(to.meta.requiresAuth) return {path:'/login',query:{redirect:to.fullPath,offline:'1'}}}
  if(to.meta.requiresAuth && !auth.user) return {path:'/login',query:{redirect:to.fullPath}}
  if(typeof to.meta.permission==='string' && !can(to.meta.permission)) return '/forbidden'
  if(to.name==='AdminDashboard'&&!auth.user?.roles.some(r=>['super_admin','tourism_admin'].includes(r.code))) return '/forbidden'
  if(to.name==='Admin') {
    if((to.params.section==='knowledge'||to.params.section==='attractions'&&to.query.view==='knowledge') && can('attraction.manage')) return {path:'/admin/attractions',query:{...to.query,view:undefined}}
    if(to.params.section==='destinations' && can('attraction.manage')) return {path:'/admin/attractions',query:to.query}
    const section=adminSections.find(s=>s.id===to.params.section)
    if(!section || !can(section.permission)) return '/forbidden'
  }
})

export default router
