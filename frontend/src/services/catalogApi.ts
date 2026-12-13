import { call } from 'frappe-ui'

export type CatalogItemFields = {
  item_name?: string
  sku?: string
  meta_retailer_id?: string
  description?: string
  price?: string | number
  currency?: string
  availability?: string
  condition?: string
  brand?: string
  product_url?: string
  image?: string
  image_url?: string
  status?: string
}

export async function listCatalogs(account?: string) {
  return call<any[]>('nudg.desk_api.list_catalogs', { account })
}

/** Pass status '' to list active and inactive products. */
export async function listCatalogItems(catalog?: string, status = 'Active', account?: string) {
  return call<any[]>('nudg.desk_api.list_catalog_items', { catalog, status, account })
}

/** Push local changes to Meta, then pull Meta's products back. */
export async function syncCatalog(catalog: string) {
  return call<any>('nudg.desk_api.sync_catalog', { catalog })
}

/** Import catalogs connected on Meta for the account, or every account this manager can use. */
export async function pullCatalogsFromMeta(account?: string) {
  return call<any>('nudg.desk_api.pull_catalogs_from_meta', { account })
}

type CatalogFields = {
  description?: string
  status?: string
  meta_catalog_id?: string
  is_catalog_visible?: 0 | 1
  is_cart_enabled?: 0 | 1
}

export async function createCatalog(payload: CatalogFields & { catalog_name: string; whatsapp_account: string }) {
  return call<any>('nudg.desk_api.create_catalog', payload)
}

export async function updateCatalog(payload: CatalogFields & { name: string; catalog_name?: string }) {
  return call<any>('nudg.desk_api.update_catalog', payload)
}

export async function createCatalogItem(payload: CatalogItemFields & { catalog: string; item_name: string }) {
  return call<any>('nudg.desk_api.create_catalog_item', payload)
}

export async function updateCatalogItem(payload: CatalogItemFields & { name: string }) {
  return call<any>('nudg.desk_api.update_catalog_item', payload)
}

export async function deleteCatalog(name: string) {
  return call<any>('nudg.desk_api.delete_catalog', { name })
}

export async function deleteCatalogItem(name: string) {
  return call<any>('nudg.desk_api.delete_catalog_item', { name })
}

export async function sendCatalogProduct(payload: {
  profile: string
  item: string
  body_text?: string
  footer_text?: string
}) {
  return call<any>('nudg.desk_api.send_catalog_product', payload)
}

export async function listQuickReplies(account?: string) {
  return call<any[]>('nudg.desk_api.list_quick_replies', { account })
}

export async function useQuickReply(name: string) {
  return call<{ body: string; title: string; name: string }>('nudg.desk_api.use_quick_reply', { name })
}

export async function listAssignableUsers(txt = '', account?: string) {
  return call<Array<{ value: string; label: string; description?: string }>>(
    'nudg.desk_api.list_assignable_users',
    { txt, account },
  )
}

export async function assignConversation(profile: string, user: string) {
  return call<any>('nudg.desk_api.assign_conversation', { profile, user })
}

export async function unassignConversation(profile: string, user?: string) {
  return call<any>('nudg.desk_api.unassign_conversation', user ? { profile, user } : { profile })
}

export async function listUtmCampaigns(account?: string) {
  return call<any[]>('nudg.desk_api.list_utm_campaigns', { account })
}

export async function getUtmCampaign(name: string) {
  return call<any>('nudg.desk_api.get_utm_campaign', { name })
}

export async function createUtmCampaign(payload: {
  name: string
  campaign_description?: string
  whatsapp_account?: string
  schedules?: Array<{ whatsapp_template: string; send_after_days?: number }>
}) {
  return call<any>('nudg.desk_api.create_utm_campaign', payload)
}

export async function updateUtmCampaign(payload: {
  name: string
  campaign_name?: string
  campaign_description?: string
  whatsapp_account?: string
  schedules?: Array<{ whatsapp_template: string; send_after_days?: number }>
}) {
  return call<any>('nudg.desk_api.update_utm_campaign', payload)
}

export async function deleteUtmCampaign(name: string) {
  return call<any>('nudg.desk_api.delete_utm_campaign', { name })
}

export async function createWhatsappSchedule(payload: {
  campaign?: string
  recipient_type?: string
  recipient?: string
  start_date?: string
  trigger_time?: string
  stop_on_reply?: number
  schedule_for?: string
  whatsapp_template?: string
  whatsapp_account?: string
}) {
  return call<any>('nudg.desk_api.create_whatsapp_schedule', payload)
}

export async function updateWhatsappSchedule(payload: {
  name: string
  campaign?: string
  recipient_type?: string
  recipient?: string
  start_date?: string
  trigger_time?: string
  stop_on_reply?: number
  schedule_for?: string
  whatsapp_template?: string
  whatsapp_account?: string
}) {
  return call<any>('nudg.desk_api.update_whatsapp_schedule', payload)
}

export async function listBulkResults(account?: string) {
  return call<any[]>('nudg.desk_api.list_bulk_results', { account })
}

export async function listCampaigns(account?: string) {
  return call<any[]>('nudg.desk_api.list_campaigns', { account })
}

export async function getCampaign(name: string) {
  return call<any>('nudg.desk_api.get_campaign', { name })
}

export async function runCampaign(name: string) {
  return call<any>('nudg.desk_api.run_campaign', { name })
}

export async function listRecipientLists(account?: string) {
  return call<any[]>('nudg.desk_api.list_recipient_lists', { account })
}

export async function listRecipientProfiles(account?: string) {
  return call<any[]>('nudg.desk_api.list_recipient_profiles', { account })
}

export async function createCampaign(payload: {
  name: string
  campaign_description?: string
  whatsapp_account?: string
  recipient_type?: string
  recipient?: string
  start_date?: string
  trigger_time?: string
  stop_on_reply?: number
  schedules?: Array<{ whatsapp_template: string; send_after_days?: number }>
}) {
  return call<any>('nudg.desk_api.create_campaign', payload)
}

export async function updateCampaign(payload: {
  name: string
  campaign_name?: string
  campaign_description?: string
  whatsapp_account?: string
  recipient_type?: string
  recipient?: string
  start_date?: string
  trigger_time?: string
  stop_on_reply?: number
  schedules?: Array<{ whatsapp_template: string; send_after_days?: number }>
}) {
  return call<any>('nudg.desk_api.update_campaign', payload)
}

export async function deleteCampaign(name: string) {
  return call<any>('nudg.desk_api.delete_campaign', { name })
}

export async function getAnalytics(account?: string) {
  return call<{ latest: any; refreshing: any; history: any[]; has_accounts?: boolean }>('nudg.desk_api.get_analytics', {
    account,
  })
}

export async function refreshAnalytics(account?: string) {
  return call<any>('nudg.desk_api.refresh_analytics', { account })
}

export async function updateWhatsappAccount(payload: {
  name: string
  status?: string
  auto_read_receipts?: number
  phone_id?: string
  business_id?: string
  app_id?: string
  access_token?: string
  is_default?: number
}) {
  return call<any>('nudg.desk_api.update_whatsapp_account', payload)
}

export async function deleteQuickReply(name: string) {
  return call<any>('nudg.desk_api.delete_quick_reply', { name })
}

export async function saveQuickReply(payload: {
  title: string
  body: string
  shortcut?: string
  whatsapp_account?: string
  status?: string
  name?: string
}) {
  return call<any>('nudg.desk_api.save_quick_reply', payload)
}

export async function saveWhatsappTemplate(payload: {
  template_label: string
  message: string
  whatsapp_account: string
  template_type?: string
  language?: string
  footer?: string
  header_text?: string
  header_type?: string
  header_media?: string
  buttons?: Array<{ button_type: string; button_text: string; url?: string; phone_number?: string }>
  template_variables?: Array<{ variable_name: string; variable_example?: string; variable_field?: string }>
  name?: string
  /** When false, keep a local draft and skip the Meta create/update call. */
  submit_to_meta?: boolean | 0 | 1
}) {
  return call<any>('nudg.desk_api.save_whatsapp_template', {
    ...payload,
    submit_to_meta: payload.submit_to_meta === false || payload.submit_to_meta === 0 ? 0 : 1,
  })
}

export async function getWhatsappTemplate(name: string) {
  return call<any>('nudg.desk_api.get_whatsapp_template', { name })
}

export async function deleteWhatsappTemplate(name: string) {
  return call<any>('nudg.desk_api.delete_whatsapp_template', { name })
}

export async function syncWhatsappTemplates(account?: string) {
  return call<any>('nudg.desk_api.sync_whatsapp_templates', { account })
}

export async function listWhatsappLanguages() {
  return call<Array<{ value: string; label: string; language_code?: string; language_name?: string }>>(
    'nudg.desk_api.list_whatsapp_languages',
  )
}

export async function getChatbot(account: string) {
  return call<any>('nudg.desk_api.get_chatbot', { account })
}

export async function saveChatbot(account: string, payload: Record<string, unknown>) {
  return call<any>('nudg.desk_api.save_chatbot', { account, payload })
}

export async function listChatbotKeywords(account: string) {
  return call<any[]>('nudg.desk_api.list_chatbot_keywords', { account })
}

export async function saveChatbotKeyword(account: string, payload: Record<string, unknown>) {
  return call<any>('nudg.desk_api.save_chatbot_keyword', { account, payload })
}

export async function deleteChatbotKeyword(account: string, name: string) {
  return call<any>('nudg.desk_api.delete_chatbot_keyword', { account, name })
}

export async function listChatbotHandoffs(account: string) {
  return call<any>('nudg.desk_api.list_chatbot_handoffs', { account })
}

export async function resumeChatbotHandoff(account: string, name: string) {
  return call<any>('nudg.desk_api.resume_chatbot_handoff', { account, name })
}

export async function cancelChatbotSession(account: string, name: string) {
  return call<any>('nudg.desk_api.cancel_chatbot_session', { account, name })
}

export function deskForm(doctype: string, name?: string) {
  const slug = encodeURIComponent(doctype.toLowerCase().replace(/ /g, '-'))
  if (name) return `/app/${slug}/${encodeURIComponent(name)}`
  return `/app/${slug}/new`
}
