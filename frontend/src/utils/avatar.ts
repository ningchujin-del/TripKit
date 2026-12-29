export interface AvatarUser { username?:string|null; avatar?:string|null }

/** The same local, generated avatar is used for every account role and surface. */
export function defaultAvatar(username?:string|null):string {
  const initial=(Array.from(username?.trim()||'旅')[0]||'旅').toUpperCase()
  const escaped=initial.replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&apos;'}[char]!))
  const svg=`<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 96 96"><rect width="96" height="96" rx="48" fill="#e9e3f6"/><text x="48" y="49" dy=".35em" text-anchor="middle" font-family="Arial,Microsoft YaHei,sans-serif" font-size="38" fill="#8f71b5">${escaped}</text></svg>`
  return 'data:image/svg+xml;charset=UTF-8,'+encodeURIComponent(svg)
}

export function avatarSource(user?:AvatarUser|null, failed=false):string {
  return !failed&&user?.avatar?.trim()||defaultAvatar(user?.username)
}
