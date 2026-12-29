export type FieldErrors = Record<string, string>

const fieldNames: Record<string, string> = {
  username:'用户名', email:'邮箱', province:'所在省份', city:'所在城市', avatar:'头像', signature:'个性签名',
  password:'密码', current_password:'当前密码', display_name:'旅行昵称', budget:'预算', pace:'旅行节奏',
  interests:'旅行偏好', region:'管辖城市', role_ids:'角色', name:'名称', plate_prefix:'城市编号',
  title:'标题', description:'描述', destination:'目的地', days:'旅行天数', travelers:'同行人数', start_date:'出发日期',
  destination_id:'所属目的地', address:'景点地址', ticket_price:'参考门票', latitude:'纬度', longitude:'经度',
  opening_hours:'开放时间', contact_phone:'联系电话', cover_image:'封面图片', form:'景点资料',
}

function fieldMessage(field: string, issue: any, values: Record<string, unknown> = {}): string {
  const name = fieldNames[field] || '该字段'
  const type = issue.type || ''
  if (type === 'missing' || (type === 'string_too_short' && Number(issue.ctx?.min_length) === 1)) {
    return ['province','city','region','role_ids'].includes(field) ? `请选择${name}` : `请填写${name}`
  }
  if (type === 'string_too_short') return `${name}至少需要 ${issue.ctx?.min_length} 个字符`
  if (type === 'string_too_long') {
    if (field === 'avatar') return '头像不能超过 5MB'
    if (field === 'cover_image') {
      const value = String(values.cover_image || '')
      if (/^https?:\/\//i.test(value)) return '图片地址过长'
      return '封面图片过大，请选择 5MB 以内的 PNG、JPEG 或 WebP 图片'
    }
    const maxLength = issue.ctx?.max_length
    return typeof maxLength === 'number' ? `${name}不能超过 ${maxLength} 个字符` : `${name}长度超出限制`
  }
  if (type === 'string_pattern_mismatch') {
    if (field === 'email') return '请输入有效的邮箱地址，例如 name@example.com'
    if (field === 'username') return '用户名只能包含文字、数字、下划线、点、@ 和短横线'
    return `${name}格式不正确，请检查输入内容`
  }
  if (type === 'greater_than_equal') return `${name}不能小于 ${issue.ctx?.ge}`
  if (type === 'less_than_equal') return `${name}不能大于 ${issue.ctx?.le}`
  if (type === 'extra_forbidden') return `${name}不支持修改，请刷新页面后重试`
  const message = typeof issue.msg === 'string' ? issue.msg.replace(/^Value error,\s*/, '') : ''
  // Show server validation messages, without reflecting submitted values (passwords or image data).
  if (/[\u4e00-\u9fff]/.test(message)) return message
  return `${name}内容无效，请检查后重试`
}

export function validationFieldErrors(error: any, values: Record<string, unknown> = {}): FieldErrors {
  const detail = error?.response?.data?.detail
  if (!Array.isArray(detail)) return {}
  const errors: FieldErrors = {}
  for (const issue of detail) {
    if (!issue || typeof issue !== 'object') continue
    const field = (Array.isArray(issue.loc) ? issue.loc.find((part: unknown) => typeof part === 'string' && !['body','query','path'].includes(part)) : undefined) || 'form'
    if (typeof field === 'string' && !errors[field]) {
      const value = String(values[field] || '')
      const message = String(issue.msg || '')
      if (field === 'cover_image' && value.startsWith('data:') && /规定大小|不超过|过大/.test(message)) {
        errors[field] = '封面图片过大，请选择 5MB 以内的 PNG、JPEG 或 WebP 图片'
      } else {
        errors[field] = fieldMessage(field, issue, values)
      }
    }
  }
  return errors
}

export function validationSummary(error: any, values: Record<string, unknown> = {}): string {
  const errors = validationFieldErrors(error, values)
  return Object.entries(errors).map(([field,message]) => `${fieldNames[field] || '表单字段'}：${message}`).join('；') || '提交内容无效，请检查表单后重试'
}

export function validateAccount(values: Record<string, any>): FieldErrors {
  const errors: FieldErrors = {}
  const username = String(values.username || '').trim(), email = String(values.email || '').trim()
  if (!username) errors.username = '请填写用户名'
  else if (Array.from(username).length < 2 || Array.from(username).length > 50) errors.username = '用户名需为 2～50 个字符'
  else if (!/^[\p{L}\p{N}_.@-]+$/u.test(username)) errors.username = '用户名只能包含文字、数字、下划线、点、@ 和短横线'
  if (!email) errors.email = '请填写邮箱'
  else if (email.length > 120 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) errors.email = '请输入有效的邮箱地址，例如 name@example.com'
  if (!String(values.province || '').trim()) errors.province = '请选择所在省份'
  if (!String(values.city || '').trim()) errors.city = '请选择所在城市'
  if (Array.from(String(values.signature || '')).length > 200) errors.signature = '个性签名不能超过 200 个字符'
  return errors
}
