/** 报告借阅域接口封装：用途凭证、原件台账、双窗口受理与核销。 */
import { request } from './client'

type Envelope<T> = { ok: boolean; data?: T; message?: string }

async function post<T>(path: string, body: Record<string, unknown> = {}): Promise<Envelope<T>> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as Envelope<T>
}

async function get<T>(path: string): Promise<Envelope<T>> {
  const response = await request(path)
  return (await response.json()) as Envelope<T>
}

export type Voucher = {
  id: number
  凭证编号: string
  报告编号: string
  借阅用途: string
  持有人: string
  授权章节: string[]
  原件外借额度: number
  状态: string
  报告发布已消费: boolean
  章节核销台账: Record<string, number>
  原件已交接次数: number
}

export type BorrowRequestRow = {
  id: number
  申请编号: string
  报告编号: string
  凭证id: number
  受理窗口: string
  申请人: string
  借阅用途: string
  申请章节: string[]
  状态: string
  原件编号: string
  原件交接事件: string
  章节交付: { 章节: string; 副本编号: string; 凭证id: number }[]
  核验凭据编号: string
  已执行命令: Record<string, string>
  等待环节: string
  等待原因: string
}

export type OriginalRow = {
  id: number
  报告编号: string
  原件编号: string
  原件状态: string
  持有申请: number | null
  已认证副本: string[]
  未认证副本: string[]
}

export type Receipt = {
  ok: boolean
  事件编号: string
  申请编号: string
  受理窗口: string
  借阅用途: string
  申请状态: string
  幂等重放: boolean
  取得原件交接资格: boolean
  等待环节?: string
  回执说明?: string
}

export type ResumeInfo = {
  申请编号: string
  状态: string
  借阅用途: string
  已交付章节: { 章节: string; 副本编号: string; 凭证id: number }[]
  已交接原件编号: string
  可继续动作: string[]
  已执行命令: Record<string, string>
}

export const borrowingApi = {
  listVouchers: () => get<{ items: Voucher[] }>('/api/borrowing/vouchers'),
  listRequests: () => get<{ items: BorrowRequestRow[] }>('/api/borrowing/requests'),
  listOriginals: () => get<{ items: OriginalRow[] }>('/api/borrowing/originals'),
  issueVoucher: (values: Record<string, unknown>) => post<Voucher>('/api/borrowing/vouchers', values),
  registerOriginal: (values: Record<string, unknown>) => post<OriginalRow>('/api/borrowing/originals', values),
  createRequest: (values: Record<string, unknown>) => post<BorrowRequestRow>('/api/borrowing/requests', values),
  accept: (id: number) => post<Receipt>(`/api/borrowing/requests/${id}/accept`),
  deliverChapter: (id: number, 章节: string, 副本编号: string) =>
    post<Receipt>(`/api/borrowing/requests/${id}/chapters`, { 章节, 副本编号 }),
  verify: (id: number, 核验凭据编号: string) =>
    post<Receipt>(`/api/borrowing/requests/${id}/verification`, { 核验凭据编号 }),
  returnOriginal: (id: number) => post<Receipt>(`/api/borrowing/requests/${id}/return`),
  archive: (id: number) => post<Receipt>(`/api/borrowing/requests/${id}/archive`),
  resume: (id: number) => get<ResumeInfo>(`/api/borrowing/requests/${id}/resume`),
}
