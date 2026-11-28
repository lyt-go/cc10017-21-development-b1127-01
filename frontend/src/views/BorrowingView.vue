<template>
  <section class="page" data-module="borrowing">
    <header class="page-head">
      <div>
        <h2>报告借阅（按用途授权）</h2>
        <p class="page-desc">
          借阅用途凭证区分「章节查阅」与「原件外借」。唯一盖章原件同一时刻只能对一份申请交接；
          只准看承载力章的凭证不能领走原件、也不能取水文章。所有命令幂等，中断重送接回已办范围。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" @click="reload">刷新台账</button>
      </div>
    </header>

    <div v-if="message" class="borrow-notice" :class="noticeKind" data-testid="notice">
      {{ message }}
    </div>

    <div class="borrow-grid">
      <!-- 凭证签发 -->
      <article class="borrow-card">
        <h3>① 签发借阅用途凭证</h3>
        <form class="borrow-form" @submit.prevent="submitVoucher">
          <label><span>报告编号</span><input v-model="voucherForm.报告编号" required /></label>
          <label><span>持有人</span><input v-model="voucherForm.持有人" required /></label>
          <label>
            <span>借阅用途</span>
            <select v-model="voucherForm.借阅用途">
              <option value="章节查阅">章节查阅（只看指定章节）</option>
              <option value="原件外借">原件外借（领走盖章原件）</option>
            </select>
          </label>
          <label v-if="voucherForm.借阅用途 === '章节查阅'">
            <span>授权章节（逗号分隔）</span>
            <input v-model="voucherForm.scopeText" placeholder="第6章 承载力评价" required />
          </label>
          <label v-else>
            <span>原件外借额度</span>
            <input v-model.number="voucherForm.原件外借额度" type="number" min="1" required />
          </label>
          <button class="btn primary" type="submit">签发凭证</button>
        </form>
      </article>

      <!-- 原件台账 -->
      <article class="borrow-card">
        <h3>② 报告原件台账（盖章原件唯一）</h3>
        <form class="borrow-form" @submit.prevent="submitOriginal">
          <label><span>报告编号</span><input v-model="originalForm.报告编号" required /></label>
          <label><span>原件编号</span><input v-model="originalForm.原件编号" required /></label>
          <label><span>已认证副本（逗号分隔）</span><input v-model="originalForm.certifiedText" /></label>
          <label><span>未认证副本（逗号分隔）</span><input v-model="originalForm.uncertifiedText" /></label>
          <button class="btn primary" type="submit">建立台账</button>
        </form>
        <table class="data-table">
          <thead>
            <tr><th>报告</th><th>原件编号</th><th>原件状态</th><th>持有申请</th><th>副本</th></tr>
          </thead>
          <tbody>
            <tr v-for="row in originals" :key="row.id">
              <td>{{ row.报告编号 }}</td>
              <td>{{ row.原件编号 }}</td>
              <td>{{ row.原件状态 }}</td>
              <td>{{ row.持有申请 ?? '—' }}</td>
              <td>
                已认证：{{ row.已认证副本.join('、') || '—' }}<br />
                未认证：{{ row.未认证副本.join('、') || '—' }}
              </td>
            </tr>
          </tbody>
        </table>
      </article>
    </div>

    <!-- 申请登记 -->
    <article class="borrow-card">
      <h3>③ 窗口登记借阅申请</h3>
      <form class="borrow-form inline" @submit.prevent="submitRequest">
        <label><span>报告编号</span><input v-model="requestForm.报告编号" required /></label>
        <label><span>凭证id</span><input v-model.number="requestForm.凭证id" type="number" required /></label>
        <label><span>受理窗口</span><input v-model="requestForm.受理窗口" placeholder="1号窗口" required /></label>
        <label><span>申请人</span><input v-model="requestForm.申请人" required /></label>
        <label><span>申请章节（章节查阅时填写，逗号分隔）</span><input v-model="requestForm.chapterText" /></label>
        <button class="btn primary" type="submit">登记申请</button>
      </form>
    </article>

    <!-- 凭证列表 -->
    <article class="borrow-card">
      <h3>用途凭证与核销台账</h3>
      <table class="data-table">
        <thead>
          <tr>
            <th>id</th><th>凭证编号</th><th>报告</th><th>用途</th><th>持有人</th>
            <th>授权章节/额度</th><th>状态</th><th>核销情况</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in vouchers" :key="row.id" :data-testid="`voucher-${row.id}`">
            <td>{{ row.id }}</td>
            <td>{{ row.凭证编号 }}</td>
            <td>{{ row.报告编号 }}</td>
            <td>{{ row.借阅用途 }}</td>
            <td>{{ row.持有人 }}</td>
            <td>
              <template v-if="row.借阅用途 === '章节查阅'">{{ row.授权章节.join('、') }}</template>
              <template v-else>外借额度 {{ row.原件外借额度 }}</template>
            </td>
            <td>{{ row.状态 }}{{ row.报告发布已消费 ? '（发布已消费）' : '' }}</td>
            <td>
              章节：{{ JSON.stringify(row.章节核销台账) }}；
              原件交接 {{ row.原件已交接次数 }} 次
            </td>
          </tr>
        </tbody>
      </table>
    </article>

    <!-- 申请与受理 -->
    <article class="borrow-card">
      <h3>④ 双窗口受理与办理</h3>
      <table class="data-table">
        <thead>
          <tr>
            <th>id</th><th>申请编号</th><th>窗口</th><th>申请人</th><th>用途</th>
            <th>状态</th><th>实际交付证据</th><th>等待回执</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in requests" :key="row.id" :data-testid="`request-${row.id}`">
            <td>{{ row.id }}</td>
            <td>{{ row.申请编号 }}</td>
            <td>{{ row.受理窗口 }}</td>
            <td>{{ row.申请人 }}</td>
            <td>{{ row.借阅用途 }}</td>
            <td>{{ row.状态 }}</td>
            <td>
              <template v-if="row.原件编号">原件：{{ row.原件编号 }}</template>
              <template v-for="d in row.章节交付" :key="d.章节">
                {{ d.章节 }}（副本 {{ d.副本编号 }}）<br />
              </template>
              <template v-if="row.核验凭据编号">核验凭据：{{ row.核验凭据编号 }}</template>
            </td>
            <td>
              <template v-if="row.等待环节">
                等到「{{ row.等待环节 }}」<br />
                <small>{{ row.等待原因 }}</small>
              </template>
              <template v-else>—</template>
            </td>
            <td class="row-actions">
              <button class="link" type="button" @click="doAccept(row.id)">窗口受理</button>
              <button
                v-if="row.借阅用途 === '章节查阅'"
                class="link" type="button" @click="doDeliver(row.id)"
              >交付章节</button>
              <button
                v-if="row.借阅用途 === '章节查阅'"
                class="link" type="button" @click="doVerify(row.id)"
              >完成核验</button>
              <button
                v-if="row.借阅用途 === '原件外借'"
                class="link" type="button" @click="doReturn(row.id)"
              >原件归还</button>
              <button class="link" type="button" @click="doArchive(row.id)">归档核销</button>
              <button class="link" type="button" @click="doResume(row.id)">重试接回</button>
            </td>
          </tr>
        </tbody>
      </table>
    </article>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { borrowingApi, type BorrowRequestRow, type OriginalRow, type Receipt, type Voucher } from '@/api/borrowing'

const vouchers = ref<Voucher[]>([])
const requests = ref<BorrowRequestRow[]>([])
const originals = ref<OriginalRow[]>([])
const message = ref('')
const noticeKind = ref('ok')

const voucherForm = reactive({
  报告编号: 'BG-DEMO',
  持有人: '',
  借阅用途: '章节查阅',
  scopeText: '第6章 承载力评价',
  原件外借额度: 1,
})
const originalForm = reactive({
  报告编号: 'BG-DEMO',
  原件编号: 'YJ-0001',
  certifiedText: 'FB-01',
  uncertifiedText: 'FB-02',
})
const requestForm = reactive({
  报告编号: 'BG-DEMO',
  凭证id: 1,
  受理窗口: '1号窗口',
  申请人: '',
  chapterText: '第6章 承载力评价',
})

function splitList(text: string): string[] {
  return text.split(/[，,、]/).map((s) => s.trim()).filter(Boolean)
}

function notify(text: string, ok = true) {
  message.value = text
  noticeKind.value = ok ? 'ok' : 'err'
}

async function reload() {
  const [v, r, o] = await Promise.all([
    borrowingApi.listVouchers(),
    borrowingApi.listRequests(),
    borrowingApi.listOriginals(),
  ])
  vouchers.value = v.data?.items ?? []
  requests.value = r.data?.items ?? []
  originals.value = o.data?.items ?? []
}

function showReceipt(receipt: Receipt | undefined, fallback: string) {
  if (!receipt) {
    notify(fallback)
    return
  }
  if (receipt.取得原件交接资格) {
    notify(`${receipt.申请编号}（${receipt.受理窗口}）取得原件交接资格，事件 ${receipt.事件编号}${receipt.幂等重放 ? '（幂等重放）' : ''}`)
  } else {
    notify(`${receipt.申请编号} 未取得原件：${receipt.回执说明 ?? receipt.等待环节 ?? ''}`, false)
  }
}

async function submitVoucher() {
  const payload: Record<string, unknown> = {
    报告编号: voucherForm.报告编号,
    借阅用途: voucherForm.借阅用途,
    持有人: voucherForm.持有人,
  }
  if (voucherForm.借阅用途 === '章节查阅') {
    payload.授权章节 = splitList(voucherForm.scopeText)
  } else {
    payload.原件外借额度 = voucherForm.原件外借额度
  }
  const res = await borrowingApi.issueVoucher(payload)
  notify(res.ok ? `凭证已签发：${res.data?.凭证编号 ?? ''}` : (res.message ?? '签发失败'), res.ok)
  await reload()
}

async function submitOriginal() {
  const res = await borrowingApi.registerOriginal({
    报告编号: originalForm.报告编号,
    原件编号: originalForm.原件编号,
    已认证副本: splitList(originalForm.certifiedText),
    未认证副本: splitList(originalForm.uncertifiedText),
  })
  notify(res.ok ? '原件台账已建立' : (res.message ?? '登记失败'), res.ok)
  await reload()
}

async function submitRequest() {
  const res = await borrowingApi.createRequest({
    报告编号: requestForm.报告编号,
    凭证id: requestForm.凭证id,
    受理窗口: requestForm.受理窗口,
    申请人: requestForm.申请人,
    申请章节: splitList(requestForm.chapterText),
  })
  notify(res.ok ? `申请已登记：${res.data?.申请编号 ?? ''}` : (res.message ?? '登记失败'), res.ok)
  await reload()
}

async function doAccept(id: number) {
  const res = await borrowingApi.accept(id)
  showReceipt(res.data, res.message ?? '受理失败')
  await reload()
}

async function doDeliver(id: number) {
  const row = requests.value.find((item) => item.id === id)
  const chapter = row?.申请章节[0] ?? ''
  const copyNo = originals.value.find((o) => o.报告编号 === row?.报告编号)?.已认证副本[0] ?? ''
  const res = await borrowingApi.deliverChapter(id, chapter, copyNo)
  notify(res.ok ? `章节「${chapter}」已凭认证副本 ${copyNo} 交付` : (res.message ?? '交付被拒'), res.ok)
  await reload()
}

async function doVerify(id: number) {
  const res = await borrowingApi.verify(id, `HY-${Date.now().toString().slice(-6)}`)
  notify(res.ok ? '现场核验凭据已出具，原件回柜' : (res.message ?? '核验失败'), res.ok)
  await reload()
}

async function doReturn(id: number) {
  const res = await borrowingApi.returnOriginal(id)
  notify(res.ok ? '原件已归还回库' : (res.message ?? '归还失败'), res.ok)
  await reload()
}

async function doArchive(id: number) {
  const res = await borrowingApi.archive(id)
  notify(res.ok ? '归档借阅登记已按实际交接/核验耗用核销授权' : (res.message ?? '核销失败'), res.ok)
  await reload()
}

async function doResume(id: number) {
  const res = await borrowingApi.resume(id)
  notify(`可继续动作：${res.data?.可继续动作.join('；') ?? '无'}`)
}

onMounted(reload)
</script>

<style scoped>
.borrow-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
  gap: 16px;
}
.borrow-card {
  background: #fff;
  border: 1px solid #e3e7ee;
  border-radius: 10px;
  padding: 16px;
  margin-bottom: 16px;
}
.borrow-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.borrow-form.inline {
  flex-direction: row;
  flex-wrap: wrap;
  align-items: flex-end;
}
.borrow-form.inline label {
  flex: 1 1 180px;
}
.borrow-form label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 13px;
  color: #4a5568;
}
.borrow-form input,
.borrow-form select {
  padding: 7px 10px;
  border: 1px solid #cbd2dc;
  border-radius: 6px;
}
.borrow-notice {
  border-radius: 8px;
  padding: 10px 14px;
  margin-bottom: 16px;
  font-size: 14px;
}
.borrow-notice.ok {
  background: #ecfdf3;
  border: 1px solid #86efac;
  color: #166534;
}
.borrow-notice.err {
  background: #fef2f2;
  border: 1px solid #fca5a5;
  color: #991b1b;
}
</style>
