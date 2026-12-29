/** UUID v4 for browsers opened over a LAN HTTP address as well as HTTPS. */
export function createUUID():string {
  if(typeof globalThis.crypto?.randomUUID==='function')return globalThis.crypto.randomUUID()
  // getRandomValues is available on HTTP origins; randomUUID requires HTTPS.
  // Keep the UUID format and entropy required by backend idempotency keys.
  const bytes=globalThis.crypto.getRandomValues(new Uint8Array(16))
  bytes[6]=(bytes[6]&0x0f)|0x40
  bytes[8]=(bytes[8]&0x3f)|0x80
  const hex=Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('')
  return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`
}
