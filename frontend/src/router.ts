import { createRouter, createWebHistory } from 'vue-router'
import { isManager } from '@/stores/desk'
import { canOpenContacts } from '@/utils/directoryAccess'
import AnalyticsView from '@/pages/Analytics.vue'
import AutomationView from '@/pages/Automation.vue'
import CatalogsView from '@/pages/Catalogs.vue'
import ContactsView from '@/pages/Contacts.vue'
import GetStartedView from '@/pages/GetStarted.vue'
import InboxView from '@/pages/Inbox.vue'
import IntegrationsView from '@/pages/Integrations.vue'
import LogsView from '@/pages/Logs.vue'
import MarketingView from '@/pages/Marketing.vue'
import OverviewView from '@/pages/Overview.vue'
import ProfileView from '@/pages/Profile.vue'
import SettingsView from '@/pages/Settings.vue'
import TemplatesView from '@/pages/Templates.vue'

export interface NavItem {
  to: string
  label: string
  icon: string
  group: 'Workspace' | 'Tools' | 'Insights' | 'Administration'
  managerOnly?: boolean
  whatsappOnly?: boolean
  channelTool?: 'templates' | 'campaigns' | 'catalogs'
  requiresDirectory?: boolean
}

export const navGroups = ['Workspace', 'Tools', 'Insights', 'Administration'] as const
export const shellNav: NavItem[] = [
  { to: '/', label: 'Overview', icon: 'lucide-layout-dashboard', group: 'Workspace' },
  { to: '/conversations', label: 'Inbox', icon: 'lucide-inbox', group: 'Workspace' },
  { to: '/contacts', label: 'Contacts', icon: 'lucide-users', group: 'Workspace', requiresDirectory: true, whatsappOnly: true },
  { to: '/template-studio', label: 'Templates', icon: 'lucide-layout-template', group: 'Tools', channelTool: 'templates' },
  { to: '/marketing', label: 'Campaigns', icon: 'lucide-megaphone', group: 'Tools', managerOnly: true, channelTool: 'campaigns' },
  { to: '/catalogs', label: 'Catalogs', icon: 'lucide-shopping-bag', group: 'Tools', managerOnly: true, channelTool: 'catalogs' },
  { to: '/automation', label: 'Automation', icon: 'lucide-bot', group: 'Tools', managerOnly: true, whatsappOnly: true },
  { to: '/analytics', label: 'Reports', icon: 'lucide-chart-column', group: 'Insights', whatsappOnly: true },
  { to: '/logs', label: 'Delivery Logs', icon: 'lucide-scroll-text', group: 'Insights', managerOnly: true, whatsappOnly: true },
  { to: '/integrations', label: 'Channels', icon: 'lucide-plug', group: 'Administration', managerOnly: true },
  { to: '/settings', label: 'Workspace Settings', icon: 'lucide-settings', group: 'Administration', whatsappOnly: true },
]

declare module 'vue-router' {
  interface RouteMeta {
    title?: string
    desk?: boolean
    manager?: boolean
    whatsappOnly?: boolean
    channelTool?: NavItem['channelTool']
    parent?: { label: string; to: string }
  }
}

export const router = createRouter({
  history: createWebHistory(import.meta.env.VITE_ROUTER_BASE || '/'),
  routes: [
    { path: '/', component: OverviewView, meta: { title: 'Overview' } },
    { path: '/get-started', component: GetStartedView, meta: { title: 'Get Started', manager: true } },
    { path: '/conversations', component: InboxView, meta: { title: 'Inbox' } },
    { path: '/contacts', component: ContactsView, meta: { title: 'Contacts', desk: true, whatsappOnly: true } },
    { path: '/marketing', component: MarketingView, meta: { title: 'Campaigns', desk: true, manager: true, channelTool: 'campaigns' } },
    { path: '/catalogs', component: CatalogsView, meta: { title: 'Catalogs', desk: true, manager: true, channelTool: 'catalogs' } },
    { path: '/template-studio', component: TemplatesView, meta: { title: 'Templates', desk: true, channelTool: 'templates' } },
    { path: '/automation', component: AutomationView, meta: { title: 'Automation', desk: true, manager: true, whatsappOnly: true } },
    { path: '/analytics', component: AnalyticsView, meta: { title: 'Reports', desk: true, whatsappOnly: true } },
    { path: '/integrations', component: IntegrationsView, meta: { title: 'Channels', manager: true } },
    { path: '/external-sites', redirect: (to) => ({ path: '/integrations', query: { ...to.query, tab: to.query.authorized ? 'legacy' : 'addons' } }) },
    { path: '/integrations/erpnext', redirect: { path: '/integrations', query: { tab: 'addons' } } },
    { path: '/integrations/catalogs', redirect: '/catalogs' },
    {
      path: '/logs',
      component: LogsView,
      meta: {
        title: 'Delivery Logs',
        whatsappOnly: true,
        desk: true,
        manager: true,
      },
    },
    { path: '/integrations/logs', redirect: '/logs' },
    { path: '/profile', component: ProfileView, meta: { title: 'Profile' } },
    {
      path: '/settings',
      component: SettingsView,
      props: (route) => ({ tab: route.query.tab }),
      meta: { title: 'Workspace Settings', desk: true, whatsappOnly: true },
    },
    { path: '/templates', redirect: '/template-studio' },
    { path: '/accounts', redirect: '/integrations' },
  ],
})

router.beforeEach((to) => {
  if (to.path === '/contacts' && !canOpenContacts()) return { path: '/conversations' }
  if (!to.matched.some((record) => record.meta.manager)) return true
  if (isManager.value) return true
  return { path: '/conversations' }
})
