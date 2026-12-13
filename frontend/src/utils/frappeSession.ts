/** User, roles, and display names from the Frappe boot payload, then the Nudg page boot. */

export function sessionUser(): string {
  if (typeof window === 'undefined') return ''
  const fromSession = window.frappe?.session?.user
  if (typeof fromSession === 'string' && fromSession && fromSession !== 'Guest') return fromSession
  return window.user && window.user !== 'Guest' ? window.user : ''
}

export function sessionFullName(): string {
  const user = sessionUser()
  return user ? userLabel(user) : ''
}

export function sessionUserImage(): string {
  return userImage(sessionUser())
}

export function sessionRoles(): string[] {
  if (typeof window === 'undefined') return []
  const bootRoles = window.frappe?.boot?.user?.roles
  if (Array.isArray(bootRoles) && bootRoles.length) {
    return bootRoles.filter((role): role is string => typeof role === 'string')
  }
  return Array.isArray(window.roles) ? window.roles : []
}

export function userLabel(user?: string | null): string {
  if (!user) return 'Unassigned'
  if (typeof window !== 'undefined') {
    const info = window.frappe?.boot?.user_info?.[user]
    const full = info?.fullname?.trim() || info?.full_name?.trim()
    if (full) return full
    if (user === sessionUser() && (!window.user || window.user === user)) {
      if (window.user_fullname?.trim()) return window.user_fullname.trim()
    }
  }
  const local = user.split('@')[0] || user
  return local.replace(/[._]/g, ' ')
}

export function userImage(user?: string | null): string {
  if (!user || typeof window === 'undefined') return ''
  const image = window.frappe?.boot?.user_info?.[user]?.image?.trim()
  if (image) return image
  if (user === sessionUser() && (!window.user || window.user === user)) {
    return window.user_image?.trim() || ''
  }
  return ''
}
