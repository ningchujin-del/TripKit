import axios from 'axios'

// 所有管理与个人数据请求均由后端认证；失败时显示错误。
const http = axios.create({
  // Follow the address used to open the page; LAN devices must never call
  // their own 127.0.0.1. Vite forwards /api to the local backend.
  baseURL: import.meta.env.VITE_API_URL || window.location.origin,
  timeout: 8000,
})

http.interceptors.request.use((config) => {
  const token = sessionStorage.getItem('tripkit.token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

export default http
