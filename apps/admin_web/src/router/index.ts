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
      : '/agents'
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
  
        redirect: '/agents',
  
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
            path: 'iam',
            component: () =>
              import('../views/IamCenter.vue'),
            meta: {
              requiresIam: true,
            },
          },
        
          {
            path: 'agents',
            component: () =>
              import('../views/AgentCenter.vue'),
          },
        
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
        redirect: '/agents',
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
      return '/agents'
    }

    if (
      to.meta.requiresIam &&
      !auth.canManageIam
    ) {
      return '/agents'
    }
  
    return true
  })
  
  export default router
