import {
    createRouter,
    createWebHistory,
  } from 'vue-router'
  
  import { useAuthStore } from '../stores/auth'

  function safeRedirect(value: unknown) {
    return typeof value === 'string' &&
      value.startsWith('/') &&
      !value.startsWith('//')
      ? value
      : '/studio'
  }
  
  const router = createRouter({
    history: createWebHistory(),
  
    routes: [
      {
        path: '/login',
        component: () =>
          import('../views/LoginView.vue'),
      },
  
      {
        path: '/',
        component: () =>
          import('../layouts/AdminLayout.vue'),
  
        redirect: '/studio',
  
        children: [
          {
            path: 'studio',
        
            component: () =>
              import('../views/TraceStudio.vue'),
          },

          {
            path: 'studio/quote-analysis',
            component: () => import('../views/QuoteAnalysis.vue'),
          },
          {
            path: 'studio/web/:fileId/:version',
            component: () => import('../views/GeneratedWebPreview.vue'),
          },
          {
            path: 'studio/source/:fileId/:version',
            component: () => import('../views/CodingSourceDownload.vue'),
          },
          {
            path: 'studio/apps/:runId',
            component: () => import('../views/CodingAppPreview.vue'),
          },
          {
            path: 'files',
            component: () =>
              import('../views/FileCenter.vue'),
          },

          {
            path: 'knowledge',
            component: () =>
              import('../views/KnowledgeCenter.vue'),
          },

          {
            path: 'costs',
            component: () => import('../views/CostObservability.vue'),
            meta: { requiresIam: true },
          },
          {
            path: 'quotas',
            component: () => import('../views/QuotaCenter.vue'),
            meta: { requiresIam: true },
          },
          {
            path: 'sandboxes',
            component: () => import('../views/SandboxCenter.vue'),
            meta: { requiresSandbox: true },
          },
          {
            path: 'sandboxes/:id',
            component: () => import('../views/SandboxDetail.vue'),
            meta: { requiresSandbox: true },
          },

          { path: 'iam', redirect: '/catalog/users' },
          { path: 'agents', redirect: '/catalog/agents' },
          { path: 'catalog', redirect: '/catalog/agents' },
          {
            path: 'catalog/agents',
            component: () => import('../views/AgentCenter.vue'),
            meta: { requiresIam: true },
          },
          {
            path: 'catalog/mcp',
            component: () => import('../views/McpCatalog.vue'),
            meta: { requiresIam: true },
          },
          {
            path: 'catalog/skills',
            component: () => import('../views/SkillCatalog.vue'),
            meta: { requiresIam: true },
          },
          {
            path: 'catalog/menus',
            component: () => import('../views/MenuCenter.vue'),
            meta: { requiresIam: true },
          },
          ...(['users', 'roles', 'permissions', 'audits'] as const).map(section => ({
            path: 'catalog/' + section,
            component: () => import('../views/IamCenter.vue'),
            props: { section },
            meta: { requiresIam: true },
          })),

          {
            path: 'reviews',
            component: () =>
              import('../views/ReviewCenter.vue'),
            meta: {
              requiresReview: true,
            },
          },
        ],
      },
  
      {
        path: '/:pathMatch(.*)*',
        redirect: '/studio',
      },
    ],
  })
  
  router.beforeEach(async (to) => {
    const auth = useAuthStore()

    await auth.restoreSession()
  
    if (to.path === '/login') {
      return auth.isLoggedIn
        ? safeRedirect(to.query.redirect)
        : true
    }
  
    if (!auth.isLoggedIn) {
      return {
        path: '/login',
        query: { redirect: to.fullPath },
      }
    }
  
    if (
      to.meta.requiresReview &&
      !auth.canReview
    ) {
      return '/studio'
    }

    if (
      to.meta.requiresIam &&
      !auth.canManageIam
    ) {
      return '/studio'
    }

    if (
      to.meta.requiresSandbox &&
      !auth.canSandbox
    ) {
      return '/studio'
    }
  
    return true
  })
  
  export default router
